"""Reading a folder with a project of code for "Проект с код" (2026-12-27).

Pure functions, no Flet: which files of the folder are its code, what of them must not
leave the computer, and where their functions are. The backend keeps the result and
answers about it (``PUT /chat/sessions/{id}/project``); parts of it may go to the paid
model after the person's yes, so this is the place where a secret is left out.

* Only ``*.py``: never ``.env``, data, or anything else.
* In a folder of git only what git keeps or would add (``.gitignore`` is respected).
* Not the packages of others, nor the tests: an answer about the program needs neither,
  and the trial of the backend was made without them.
* A value that looks like a key or a password is written over with ``***``; the lines
  keep their numbers.
"""

from __future__ import annotations

import ast
import hashlib
import io
import logging
import os
import re
import shutil
import subprocess
import tokenize
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from api.limits import (
    MAX_PROJECT_BYTES,
    MAX_PROJECT_FILE_BYTES,
    MAX_PROJECT_FILES,
    MAX_PROJECT_NAME_CHARS,
)
from views.ui_utils import error_for_log

logger = logging.getLogger(__name__)

# Folders that hold the packages of others or what a tool has made. One that begins with
# a dot (.git, .venv) is never entered, nor is a virtual environment of any name.
SKIPPED_FOLDERS = frozenset(
    {
        "__pycache__",
        "build",
        "dist",
        "env",
        "node_modules",
        "site-packages",
        "venv",
    }
)
TEST_FOLDERS = frozenset({"test", "tests"})
# How many files and folders are looked at before the choice is taken for a mistake (a
# whole disk, the folder of the user).
MAX_SEEN = 100_000
GIT_TIMEOUT = 20.0
# A name given a value over more lines than this is data, not a setting.
MAX_VALUE_LINES = 40
# Goes into the digest: a new way of reading sends every project again.
READER_VERSION = "2"

# How "git ls-files -s" writes a file it keeps, and the mode of a repository inside.
_KEPT_BY_GIT = re.compile(r"(\d{6}) [0-9a-f]{40,64} \d\t")
_REPOSITORY = "160000"

HIDDEN = "***"

NO_CODE_TEXT = "в папката няма файлове на Python"
TOO_LARGE_TEXT = (
    f"проектът е твърде голям (най-много {MAX_PROJECT_FILES} файла на Python и "
    f"{MAX_PROJECT_BYTES >> 20} MB). Избери само папката на програмата"
)
NOT_READ_TEXT = "папката не може да се прочете"

# What the name of a secret looks like, in the code and in a comment.
_SECRET_NAME = (
    r"[\w.-]*(?:passw(?:or)?d|passphrase|pwd|(?<=_)pass(?![a-z])|secret|token|api[_-]?key|access[_-]?key|"
    r"private[_-]?key|credential|парол)[\w.-]*"
)
_IS_SECRET = re.compile(rf"(?i){_SECRET_NAME}")


def _named_value(closing: str, signs: str) -> re.Pattern:
    """A quoted value behind the name of a secret and one of ``signs``."""
    return re.compile(
        rf"""(?i)(["']?{_SECRET_NAME}["']?{closing}\s*"""
        rf"""(?::\s*[\w.\[\]| ]+?\s*=|{signs})\s*(?:[rbuf]{{1,2}})?)"""
        r"""("""
        r"""(?P<q>["'])(?!(?P=q))(?:\\.|(?!(?P=q)).)+(?P=q))"""
    )


# api_key = "…", "password": '…', token: str = "…", password="…"
_NAMED = _named_value("", ":|=")
# The same in a file ``ast`` cannot read, where nothing else looks: also d["password"] =
# "…", password == "…" and getenv("PASSWORD", "…").
_NAMED_IN_BROKEN = _named_value(r"\]?", r""":|[=!]?=|(?<=["']),""")
# "# парола: hunter2" - only behind the "#", where it is no code.
_COMMENTED = re.compile(rf"(?i)({_SECRET_NAME}\s*[:=]\s*)([^\s\"'„“]{{4,}})")
# The name of an environment variable is no secret: KEY_ENV = "DEEPSEEK_API_KEY".
_VARIABLE = re.compile(r"[A-Z]+(?:_[A-Z]+)+")
# What is a secret whatever it is called.
_KNOWN = re.compile(
    r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}"  # DeepSeek, OpenAI
    # Stripe and the like: with digits, or pk_constraint_name_list would be one.
    r"|\b(?:sk|pk|rk)_(?:live|test)_(?=[A-Za-z]*\d)[A-Za-z0-9]{10,}"
    r"|\b(?:sk|pk|rk)_(?=(?:[A-Za-z_-]*\d){4})[A-Za-z0-9_-]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}"
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}"
    r"|\bAKIA[A-Z0-9]{16}\b|\bAIza[\w-]{30,}"
    r"|\b\d{8,10}:[A-Za-z0-9_-]{35}\b"  # a bot of Telegram
    r"|\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]+"
    r"|(?<=://)[^\s:/@\"'{}]+:[^\s/@\"'{}]+(?=@)"  # user:password@ in an address
)
_PRIVATE_KEY = re.compile(
    r"(-----BEGIN [A-Z ]*PRIVATE KEY-----)(.*?)(-----END [A-Z ]*PRIVATE KEY-----)",
    re.DOTALL,
)
# A long run of letters and digits together: a key nobody has named.
_LONG = re.compile(r"(?<=[\"'])[A-Za-z0-9+/_=-]{32,}(?=[\"'])")
# "…/{token}" is filled in later: what is written there is no secret.
_TEMPLATE = re.compile(r"\{[\w.!:]*\}")
# Calls that only wrap what they are given: api_key = SecretStr("…").
_WRAPPERS = frozenset(
    {"SecretBytes", "SecretStr", "b64decode", "bytes", "fromhex", "str", "unhexlify"}
)
# Calls that read a setting: what follows its name is the value when it is not set.
_READERS = frozenset({"config", "env", "get", "getenv", "pop", "setdefault"})
_DEFAULTS = frozenset({"default", "fallback"})
# In a comparison or a list a shorter text is a sign ("(" of a parser), not a secret.
MIN_LOOSE_CHARS = 4
_QUOTE = re.compile(r"""([A-Za-z]*)('''|\"\"\"|'|")""")


class ProjectNotRead(Exception):
    """The folder is no project that can be asked about; the text says why."""


@dataclass(frozen=True)
class MaskedFile:
    """What was written over in a file: how many values, and the lines as they go out."""

    count: int
    lines: list[tuple[int, str]]


@dataclass(frozen=True)
class FolderProject:
    """A folder as it is sent to the backend."""

    name: str
    folder: str
    digest: str
    files: list[dict]
    # Files of code that were left out: tests, too large, unreadable, taken out.
    left_out: int
    # The files with values written over because they look like a key or a password.
    masked: dict[str, MaskedFile]

    @property
    def hidden(self) -> int:
        """How many values were written over."""
        return sum(masked.count for masked in self.masked.values())

    def without(self, paths: Collection[str]) -> FolderProject:
        """The same reading with these files taken out, as ``read_folder`` gives it."""
        texts = {f["path"]: f["text"] for f in self.files if f["path"] not in paths}
        taken_out = len(self.files) - len(texts)
        return _project_of(self.folder, texts, self.left_out + taken_out, self.masked)

    def payload(self) -> dict:
        """The body of ``PUT /chat/sessions/{id}/project``."""
        return {
            "name": self.name,
            "folder": self.folder,
            "digest": self.digest,
            "left_out": self.left_out,
            "files": self.files,
        }


def _is_sentence(value: str, name: str) -> bool:
    """WRONG_PASSWORD = "Паролата не е вярна" is for the screen; a phrase may be a password."""
    spaces = value.strip().count(" ")
    if not value.isascii():
        return spaces > 0
    return spaces > 1 and not re.search(r"(?i)pass|pwd|phrase", name)


def _is_sign(value: str, name: str) -> bool:
    """Whether a text of a list or a comparison is a word of the program, not a secret.

    ``tokens`` are also the words and the signs of a parser; a key among them has digits.
    """
    if len(value) < MIN_LOOSE_CHARS:
        return True
    others = _IS_SECRET.fullmatch(re.sub(r"(?i)token", "", name))
    return not others and not any(char.isdigit() for char in value)


def _opens(before: str, quote: str) -> bool:
    """Whether ``quote`` after ``before`` begins a text and does not end the one begun.

    In ``input("password: ") == "x"`` the quote after the colon is the end of the text.
    """
    before = before.replace(quote * 3, "")
    return len(re.findall(rf"(?<!\\){quote}(?!(?<=\w.)\w)", before)) % 2 == 0


def _parsed(text: str) -> ast.Module | None:
    """The tree of the code; ``None`` for a file that is broken or of another Python."""
    try:
        return ast.parse(text)
    except SyntaxError, ValueError, RecursionError:
        return None


def _secret_name(node: ast.AST | None) -> str:
    """The name of a secret ``node`` stands for, "" when it is none.

    ``password``, ``self.password``, ``d["password"]``, ``passwords["me"]``,
    ``os.getenv("PASSWORD")``, ``input("password: ")`` and ``password.strip()``.
    """
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name if _IS_SECRET.fullmatch(name) else ""
        case ast.Subscript(slice=ast.Constant(value=str(name))) if _IS_SECRET.fullmatch(
            name
        ):
            return name
        case ast.Subscript(value=inner):
            return _secret_name(inner)
        case ast.Call(func=func, args=args):
            for arg in args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    if _IS_SECRET.search(arg.value):
                        return arg.value
                elif name := _secret_name(arg):
                    return name
            return _secret_name(func.value) if isinstance(func, ast.Attribute) else ""
    return ""


def _texts_in(node: ast.AST | None, loose: bool) -> Iterator[tuple[ast.Constant, bool]]:
    """The texts ``node`` may give as a value; ``True`` with those of a list or a dict.

    Of a list only what stands in it itself: deeper ones are tables and grammars.
    """
    inner: list = []
    match node:
        case ast.Constant(value=str() | bytes()):
            yield node, loose
        case ast.IfExp(body=body, orelse=orelse):
            inner = [body, orelse]
        case ast.BoolOp(values=values):
            inner = values
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            inner = [left, right]
        case (
            ast.List(elts=values)
            | ast.Tuple(elts=values)
            | ast.Set(elts=values)
            | ast.Dict(values=values)
        ):
            inner = [value for value in values if isinstance(value, ast.Constant)]
            loose = True
        case ast.Call(func=ast.Attribute(value=ast.Constant() as value)):
            inner = [value]  # "…".encode()
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name), args=args):
            if name in _WRAPPERS:
                inner = args
            elif name in _READERS:
                inner = [
                    *args[1:],
                    *(k.value for k in node.keywords if k.arg in _DEFAULTS),
                ]
    for part in inner:
        yield from _texts_in(part, loose)


def _named_in(node: ast.AST) -> Iterator[tuple[str, ast.AST | None, bool]]:
    """The secrets ``node`` names: the name, what holds the value, whether it is loose."""
    match node:
        case ast.Assign(targets=targets, value=value):
            for target in targets:
                if (
                    isinstance(target, ast.Tuple | ast.List)
                    and isinstance(value, ast.Tuple | ast.List)
                    and len(target.elts) == len(value.elts)
                ):
                    for one, its in zip(target.elts, value.elts, strict=True):
                        yield _secret_name(one), its, False
                else:
                    yield _secret_name(target), value, False
        case (
            ast.AnnAssign(target=target, value=value)
            | ast.AugAssign(target=target, value=value)
            | ast.NamedExpr(target=target, value=value)
        ):
            yield _secret_name(target), value, False
        case ast.Dict(keys=keys, values=values):
            for key, value in zip(keys, values, strict=True):
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    if _IS_SECRET.fullmatch(key.value):
                        yield key.value, value, False
        case ast.keyword(arg=str(name), value=value) if _IS_SECRET.fullmatch(name):
            yield name, value, False
        case ast.arguments():
            named = [*node.posonlyargs, *node.args]
            pairs = [
                *zip(
                    named[len(named) - len(node.defaults) :],
                    node.defaults,
                    strict=False,
                ),
                *zip(node.kwonlyargs, node.kw_defaults, strict=True),
            ]
            for arg, value in pairs:
                if _IS_SECRET.fullmatch(arg.arg):
                    yield arg.arg, value, False
        case ast.Compare(left=left, ops=[ast.In() | ast.NotIn()], comparators=[right]):
            yield _secret_name(left), right, True
        case ast.Compare(left=left, comparators=others):
            sides = [left, *others]
            for side in sides:
                if name := _secret_name(side):
                    for other in sides:
                        yield name, other, True
        case ast.Call(args=args, keywords=keywords):
            # getenv("PASSWORD", "…"), config("PASSWORD", default="…")
            for position, arg in enumerate(args):
                if (
                    isinstance(arg, ast.Constant)
                    and isinstance(arg.value, str)
                    and _IS_SECRET.fullmatch(arg.value)
                ):
                    for value in args[position + 1 :]:
                        yield arg.value, value, False
                    for keyword in keywords:
                        if keyword.arg in _DEFAULTS:
                            yield arg.value, keyword.value, False
                    break


def _hide_in_code(text: str, tree: ast.Module) -> tuple[str, int]:
    """Write over the values of the secrets the code itself names, and how many."""
    found: dict[tuple[int, int], tuple[int, int]] = {}
    for node in ast.walk(tree):
        for name, holder, loose in _named_in(node):
            if not name:
                continue
            for constant, is_loose in _texts_in(holder, loose):
                value = constant.value
                if isinstance(value, bytes):
                    value = value.decode("latin-1")
                if (
                    not value.strip()
                    or value == HIDDEN
                    or (is_loose and _is_sign(value, name))
                    or value.startswith("-")  # "--token", "-t" of a command line
                    or _VARIABLE.fullmatch(value)
                    or _TEMPLATE.search(value)
                    or _is_sentence(value, name)
                ):
                    continue
                found[constant.lineno, constant.col_offset] = (
                    constant.end_lineno,
                    constant.end_col_offset,
                )
    if not found:
        return text, 0
    # ``ast`` counts the columns in bytes of UTF-8, and only "\n" ends a line here.
    raw = text.encode("utf-8")
    starts = [0]
    for line in raw.split(b"\n"):
        starts.append(starts[-1] + len(line) + 1)
    for (line, column), (end_line, end_column) in sorted(found.items(), reverse=True):
        first, last = starts[line - 1] + column, starts[end_line - 1] + end_column
        written = raw[first:last].decode("utf-8")
        prefix, quote = _QUOTE.match(written).groups()
        if rows := written.count("\n"):
            # The lines keep their numbers.
            quote, filled = '"""', HIDDEN + "\n" * rows
        else:
            filled = HIDDEN
        raw = raw[:first] + f"{prefix}{quote}{filled}{quote}".encode() + raw[last:]
    return raw.decode("utf-8"), len(found)


def hide_secrets(text: str) -> tuple[str, int]:
    """``text`` with the values that look like secrets written over, and how many.

    What the code names as a secret is found by reading it as code, wherever the value
    stands. The patterns after that are for the comments, for what is inside a text and
    for a file that is no Python of today.
    """
    count = 0

    def named(match: re.Match) -> str:
        nonlocal count
        value = match[2][1:-1]
        if (
            value == HIDDEN
            or _VARIABLE.fullmatch(value)
            or "{" in value
            or _is_sentence(value, match[1])
            or not _opens(match.string[: match.start("q")], match["q"])
        ):
            return match[0]
        count += 1
        return f"{match[1]}{match['q']}{HIDDEN}{match['q']}"

    def commented(match: re.Match) -> str:
        nonlocal count
        if HIDDEN in match[2]:
            return match[0]
        count += 1
        return match[1] + HIDDEN

    def private(match: re.Match) -> str:
        nonlocal count
        count += 1
        return match[1] + HIDDEN + "\n" * match[2].count("\n") + match[3]

    def known(_match: re.Match) -> str:
        nonlocal count
        count += 1
        return HIDDEN

    def unnamed(match: re.Match) -> str:
        nonlocal count
        value = match[0]
        digits = sum(c.isdigit() for c in value)
        if digits < 4 or digits == len(value) or not any(c.isalpha() for c in value):
            return value
        count += 1
        return HIDDEN

    text = _PRIVATE_KEY.sub(private, text)
    text = _KNOWN.sub(known, text)
    tree = _parsed(text)
    by_name = _NAMED_IN_BROKEN
    if tree is not None:
        try:
            text, count_in_code = _hide_in_code(text, tree)
        except RecursionError:
            pass  # Nested too deep to be walked: as a file that cannot be read.
        else:
            by_name = _NAMED
            count += count_in_code
    lines = text.split("\n")
    for i, line in enumerate(lines):
        line = by_name.sub(named, line)
        code, sign, comment = line.partition("#")
        if sign:
            line = code + sign + _COMMENTED.sub(commented, comment)
        lines[i] = _LONG.sub(unnamed, line)
    return "\n".join(lines), count


def _is_test(path: PurePosixPath) -> bool:
    """The tests are left out: they repeat the code they test."""
    return (
        any(part.lower() in TEST_FOLDERS for part in path.parts[:-1])
        or path.name.startswith("test_")
        or path.name == "conftest.py"
    )


def _skipped_folder(folder: Path) -> bool:
    """Hidden folders, other people's packages and virtual environments."""
    return (
        folder.name.startswith(".")
        or folder.name.lower() in SKIPPED_FOLDERS
        or (folder / "pyvenv.cfg").is_file()
    )


def _git_files(root: Path) -> list[str] | None:
    """The files of Python git keeps or would add, ``None`` when git cannot say.

    A repository inside this one is only a name to git, so it is asked for itself: a
    program in a folder of its own must not go missing without a word.
    """
    git = shutil.which("git")
    if git is None or not any((p / ".git").exists() for p in (root, *root.parents)):
        return None
    try:
        # No hook of the folder is run for the question (fsmonitor), and no window opens.
        done = subprocess.run(
            [git, "-c", "core.fsmonitor=false", "ls-files", "-z", "-s", "-o"]
            + ["--exclude-standard"],
            cwd=root,
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        listed = done.stdout.decode("utf-8").split("\0")
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError) as ex:
        logger.warning("git did not list a project: %s", error_for_log(ex))
        return None
    names: set[str] = set()
    for line in listed:
        kept = _KEPT_BY_GIT.match(line)
        name = line[kept.end() :] if kept else line
        inner = name.rstrip("/")
        if inner in ("", "."):
            continue
        if (kept and kept[1] == _REPOSITORY) or name.endswith("/"):
            there = root / inner
            # Without a .git of its own git would answer for the outer one again.
            found = _git_files(there) if (there / ".git").exists() else None
            if found is None:
                found = list(_walked_files(there))
            names.update(f"{inner}/{f}" for f in found)
        elif name.lower().endswith(".py"):
            names.add(name)
    # Nothing: the folder itself is one git does not look at. The person chose it.
    return sorted(names) or None


def _walked_files(root: Path) -> Iterator[str]:
    """The ``*.py`` files of a folder without git, at most ``MAX_SEEN`` names seen."""
    seen = 0
    for folder, folders, names in os.walk(root):
        seen += len(folders) + len(names)
        if seen > MAX_SEEN:
            raise ProjectNotRead(TOO_LARGE_TEXT)
        here = Path(folder)
        folders[:] = sorted(f for f in folders if not _skipped_folder(here / f))
        for name in sorted(names):
            if name.lower().endswith(".py"):
                yield (here / name).relative_to(root).as_posix()


def code_files(root: Path) -> tuple[list[tuple[str, os.stat_result]], int]:
    """The files of code of the folder with their state on the disk, and how many were left out."""
    listed = _git_files(root)
    if listed is None:
        names: Iterable[str] = _walked_files(root)
    else:
        # git lists also an environment somebody has put into it.
        skipped: dict[Path, bool] = {}

        def inside(name: str) -> bool:
            for parent in PurePosixPath(name).parents:
                folder = root / parent
                if folder == root:
                    continue
                if folder not in skipped:
                    skipped[folder] = _skipped_folder(folder)
                if skipped[folder]:
                    return False
            return True

        names = filter(inside, listed)
    found, left_out = [], 0
    for name in names:
        path = root / name
        try:
            if path.is_symlink() or not path.is_file():
                continue
            state = path.stat()
        except OSError:
            continue
        if _is_test(PurePosixPath(name)) or state.st_size > MAX_PROJECT_FILE_BYTES:
            left_out += 1
            continue
        found.append((name, state))
        if len(found) > MAX_PROJECT_FILES:
            raise ProjectNotRead(TOO_LARGE_TEXT)
    return found, left_out


def folder_stamp(folder: str) -> str:
    """Whether the folder has changed, without reading its files."""
    files, left_out = code_files(_folder(folder))
    told = [(name, s.st_size, s.st_mtime_ns) for name, s in files]
    return _digest_of([repr((told, left_out))])


def _folder(folder: str) -> Path:
    """The folder as a path; :class:`ProjectNotRead` when it is not there."""
    root = Path(folder)
    if not root.is_dir():
        raise ProjectNotRead(NOT_READ_TEXT)
    return root


def _digest_of(parts: Iterable[str]) -> str:
    """Changes with the files and with the reader (``READER_VERSION``): a new reader
    sends every project again.
    """
    digest = hashlib.sha256(READER_VERSION.encode())
    for part in parts:
        digest.update(b"\0" + part.encode("utf-8", "replace"))
    return digest.hexdigest()


def _text_of(path: Path) -> str | None:
    """The text of a file as Python reads it; ``None`` when it is not a text."""
    raw = path.read_bytes()
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
        text = raw.decode(encoding)
    except SyntaxError, UnicodeDecodeError, LookupError:
        return None
    if "\0" in text:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _parts_of(tree: ast.Module) -> list[dict]:
    """The classes, methods and functions with their first and last line."""
    found: list[dict] = []

    def walk(node: ast.AST, before: str) -> None:
        for n in ast.iter_child_nodes(node):
            if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef):
                first = min([n.lineno, *(d.lineno for d in n.decorator_list)])
                found.append(
                    {"name": before + n.name, "first": first, "last": n.end_lineno}
                )
            elif isinstance(n, ast.ClassDef):
                found.append(
                    {
                        "name": before + n.name,
                        "first": n.lineno,
                        "last": n.end_lineno,
                        "class": True,
                    }
                )
                walk(n, before + n.name + ".")
            elif isinstance(n, ast.stmt | ast.ExceptHandler | ast.match_case):
                walk(n, before)  # "if", "try": what is written in them is the file's

    walk(tree, "")
    return found


def _values_of(tree: ast.Module) -> list[dict]:
    """The names given a value outside every function."""
    found = []
    for n in tree.body:
        targets = (
            n.targets
            if isinstance(n, ast.Assign)
            else [n.target]
            if isinstance(n, ast.AnnAssign)
            else []
        )
        for target in targets:
            if (
                isinstance(target, ast.Name)
                and n.end_lineno - n.lineno < MAX_VALUE_LINES
            ):
                found.append(
                    {"name": target.id, "first": n.lineno, "last": n.end_lineno}
                )
    return found


def _uses_of(tree: ast.Module, name: str, files: set[str]) -> list[str]:
    """The files of the project ``name`` imports."""
    here = PurePosixPath(name).parent

    def file_of(module: PurePosixPath) -> str | None:
        for base in (here, PurePosixPath()):
            path = (base / module).as_posix() + ".py"
            if path in files:
                return path
        # A project whose code is in a folder of its own ("src/app/main.py" for app.main).
        ends = [f for f in files if f.endswith(f"/{module.as_posix()}.py")]
        return ends[0] if len(ends) == 1 else None

    found = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            modules = [PurePosixPath(*a.name.split(".")) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            base = PurePosixPath(*(n.module or "").split("."))
            if n.level:
                up = here
                for _ in range(n.level - 1):
                    up = up.parent
                base = up / base
            modules = [base, *(base / a.name for a in n.names if a.name != "*")]
        else:
            continue
        found |= {file_of(m) for m in modules if m.name}
    return sorted(f for f in found if f and f != name)


def _masked_file(text: str, hidden: str, count: int) -> MaskedFile:
    """The lines of ``hidden`` that differ from ``text``, with their numbers."""
    pairs = zip(text.split("\n"), hidden.split("\n"), strict=True)
    lines = [
        (number, after.strip())
        for number, (before, after) in enumerate(pairs, start=1)
        if after != before and HIDDEN in after
    ]
    return MaskedFile(count, lines)


def read_folder(folder: str, skipped: Collection[str] = ()) -> FolderProject:
    """Read the code of ``folder``; :class:`ProjectNotRead` when there is nothing to ask about.

    ``skipped`` are the files the person has taken out: they are not even opened.
    """
    root = _folder(folder)
    listed, left_out = code_files(root)
    texts: dict[str, str] = {}
    masked: dict[str, MaskedFile] = {}
    size = 0
    for name, _state in listed:
        if name in skipped:
            left_out += 1
            continue
        try:
            text = _text_of(root / name)
        except OSError:
            text = None
        if text is None:
            left_out += 1
            continue
        texts[name], count = hide_secrets(text)
        if count:
            masked[name] = _masked_file(text, texts[name], count)
        size += len(texts[name].encode("utf-8"))
        if size > MAX_PROJECT_BYTES:
            raise ProjectNotRead(TOO_LARGE_TEXT)
    return _project_of(str(root), texts, left_out, masked)


def _project_of(
    folder: str, texts: dict[str, str], left_out: int, masked: dict[str, MaskedFile]
) -> FolderProject:
    """The project of these files: where their functions are and which uses which."""
    if not texts:
        raise ProjectNotRead(NO_CODE_TEXT)
    files, names = [], set(texts)
    for name, text in texts.items():
        file: dict = {"path": name, "text": text}
        # Broken or of another Python: it is still searched and shown.
        if (tree := _parsed(text)) is not None:
            file["parts"] = _parts_of(tree)
            file["values"] = _values_of(tree)
            file["uses"] = _uses_of(tree, name, names)
        files.append(file)
    return FolderProject(
        name=(Path(folder).name or folder)[:MAX_PROJECT_NAME_CHARS],
        folder=folder,
        digest=_digest_of(x for item in texts.items() for x in item),
        files=files,
        left_out=left_out,
        masked={name: its for name, its in masked.items() if name in texts},
    )
