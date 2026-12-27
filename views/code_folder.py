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
from collections.abc import Iterable, Iterator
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
READER_VERSION = "1"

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
    r"[\w.-]*(?:passw(?:or)?d|passphrase|secret|token|api[_-]?key|access[_-]?key|"
    r"private[_-]?key|credential|парол)[\w.-]*"
)
# api_key = "…", "password": '…', token: str = "…", password="…"
_NAMED = re.compile(
    rf"""(?i)(["']?{_SECRET_NAME}["']?\s*(?::\s*[\w.\[\]| ]+?\s*=|:|=)\s*(?:[rbuf]{{1,2}})?)"""
    r"""("""
    r"""(?P<q>["'])(?!(?P=q))(?:\\.|(?!(?P=q)).)+(?P=q))"""
)
# "# парола: hunter2" - only behind the "#", where it is no code.
_COMMENTED = re.compile(rf"(?i)({_SECRET_NAME}\s*[:=]\s*)([^\s\"'„“]{{4,}})")
# The name of an environment variable is no secret: KEY_ENV = "DEEPSEEK_API_KEY".
_VARIABLE = re.compile(r"[A-Z]+(?:_[A-Z]+)+")
# What is a secret whatever it is called.
_KNOWN = re.compile(
    r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"  # DeepSeek, OpenAI, Stripe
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


class ProjectNotRead(Exception):
    """The folder is no project that can be asked about; the text says why."""


@dataclass(frozen=True)
class FolderProject:
    """A folder as it is sent to the backend."""

    name: str
    folder: str
    digest: str
    files: list[dict]
    # Files of code that were left out: tests, too large, unreadable.
    left_out: int
    # Values written over because they look like a key or a password.
    hidden: int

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
    return spaces > 1 and not re.search(r"(?i)passw|phrase", name)


def hide_secrets(text: str) -> tuple[str, int]:
    """``text`` with the values that look like secrets written over, and how many."""
    count = 0

    def named(match: re.Match) -> str:
        nonlocal count
        value = match[2][1:-1]
        if (
            value == HIDDEN
            or _VARIABLE.fullmatch(value)
            or "{" in value
            or _is_sentence(value, match[1])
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
    lines = text.split("\n")
    for i, line in enumerate(lines):
        line = _NAMED.sub(named, line)
        code, sign, comment = line.partition("#")
        if sign:
            line = code + sign + _COMMENTED.sub(commented, comment)
        lines[i] = _LONG.sub(unnamed, line)
    return "\n".join(lines), count


def _is_test(path: PurePosixPath) -> bool:
    return (
        any(part.lower() in TEST_FOLDERS for part in path.parts[:-1])
        or path.name.startswith("test_")
        or path.name == "conftest.py"
    )


def _skipped_folder(folder: Path) -> bool:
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
    root = Path(folder)
    if not root.is_dir():
        raise ProjectNotRead(NOT_READ_TEXT)
    return root


def _digest_of(parts: Iterable[str]) -> str:
    digest = hashlib.sha256(READER_VERSION.encode())
    for part in parts:
        digest.update(b"\0" + part.encode("utf-8", "replace"))
    return digest.hexdigest()


def _text_of(path: Path) -> str | None:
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


def read_folder(folder: str) -> FolderProject:
    """Read the code of ``folder``; :class:`ProjectNotRead` when there is nothing to ask about."""
    root = _folder(folder)
    listed, left_out = code_files(root)
    texts: dict[str, str] = {}
    hidden = size = 0
    for name, _state in listed:
        try:
            text = _text_of(root / name)
        except OSError:
            text = None
        if text is None:
            left_out += 1
            continue
        texts[name], found = hide_secrets(text)
        hidden += found
        size += len(texts[name].encode("utf-8"))
        if size > MAX_PROJECT_BYTES:
            raise ProjectNotRead(TOO_LARGE_TEXT)
    if not texts:
        raise ProjectNotRead(NO_CODE_TEXT)
    files, names = [], set(texts)
    for name, text in texts.items():
        file: dict = {"path": name, "text": text}
        try:
            tree = ast.parse(text)
        except SyntaxError, ValueError, RecursionError:
            pass  # Broken or of another Python: it is still searched and shown.
        else:
            file["parts"] = _parts_of(tree)
            file["values"] = _values_of(tree)
            file["uses"] = _uses_of(tree, name, names)
        files.append(file)
    return FolderProject(
        name=(root.name or str(root))[:MAX_PROJECT_NAME_CHARS],
        folder=str(root),
        digest=_digest_of(x for item in texts.items() for x in item),
        files=files,
        left_out=left_out,
        hidden=hidden,
    )
