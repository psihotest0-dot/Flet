"""Reading a folder of code: what is taken, what is left out and what is written over."""

from __future__ import annotations

import ast
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from views import code_folder
from views.code_folder import (
    HIDDEN,
    NO_CODE_TEXT,
    NOT_READ_TEXT,
    TOO_LARGE_TEXT,
    ProjectNotRead,
    folder_stamp,
    hide_secrets,
    read_folder,
)

APP = """\
import os
from views import badge
from .api import count

SECONDS = 60
BIG = {
    "a": 1,
}


class Badge:
    @property
    def shown(self):
        return SECONDS

    if os.name == "nt":

        def refresh(self):
            return count()


async def main():
    def inner():
        pass
"""


def write(root: Path, files: dict[str, str | bytes]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return root


def paths(root: Path) -> list[str]:
    return [f["path"] for f in read_folder(str(root)).files]


@pytest.fixture
def no_git(monkeypatch):
    monkeypatch.setattr(code_folder.shutil, "which", lambda _name: None)


def test_the_functions_the_values_and_the_imports_are_found(tmp_path, no_git):
    root = write(
        tmp_path / "Клиент",
        {
            "app.py": APP.replace("\n", "\r\n"),
            "api.py": "def count(): ...\n",
            "views/badge.py": "import app\nimport badge\n",
        },
    )
    project = read_folder(str(root))
    assert (project.name, project.folder) == ("Клиент", str(root))
    files = {f["path"]: f for f in project.files}
    app = files["app.py"]
    assert app["text"] == APP, "the lines end as the backend counts them"
    assert app["parts"] == [
        {"name": "Badge", "first": 11, "last": 19, "class": True},
        {"name": "Badge.shown", "first": 12, "last": 14},
        {"name": "Badge.refresh", "first": 18, "last": 19},
        {"name": "main", "first": 22, "last": 24},
    ]
    assert app["values"] == [
        {"name": "SECONDS", "first": 5, "last": 5},
        {"name": "BIG", "first": 6, "last": 8},
    ]
    assert app["uses"] == ["api.py", "views/badge.py"]
    assert files["views/badge.py"]["uses"] == ["app.py"], "a file does not use itself"


def test_code_in_a_folder_of_its_own_is_found_by_its_import(tmp_path, no_git):
    root = write(
        tmp_path,
        {
            "src/shop/main.py": "from shop.prices import total\nfrom ..gone import x\n",
            "src/shop/prices.py": "",
        },
    )
    files = {f["path"]: f for f in read_folder(str(root)).files}
    assert files["src/shop/main.py"]["uses"] == ["src/shop/prices.py"]


def test_only_the_code_of_the_program_is_read(tmp_path, no_git):
    root = write(
        tmp_path,
        {
            "app.py": "a = 1\n",
            ".env": "API_KEY=abcd",
            "data.json": "{}",
            ".hidden/x.py": "",
            "node_modules/x.py": "",
            "my_env/pyvenv.cfg": "",
            "my_env/x.py": "",
            "tests/test_app.py": "",
            "test_other.py": "",
            "conftest.py": "",
            "broken.py": "def (",
            "windows.py": "# привет\n".encode("cp1251"),
            "binary.py": b"a\0b",
            "large.py": "#" * (code_folder.MAX_PROJECT_FILE_BYTES + 1),
        },
    )
    project = read_folder(str(root))
    assert [f["path"] for f in project.files] == ["app.py", "broken.py"]
    assert project.files[1] == {"path": "broken.py", "text": "def ("}
    assert project.left_out == 6
    assert "abcd" not in repr(project)


def test_in_a_folder_of_git_what_git_ignores_is_not_read(tmp_path):
    root = write(
        tmp_path,
        {
            ".gitignore": "private.py\nignored/\n",
            "app.py": "",
            "new.py": "",
            "private.py": "",
            "venv/lib/x.py": "",
            "ignored/deep/x.py": "",
        },
    )
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
    assert paths(root) == ["app.py", "new.py"]
    # The person chose a folder git does not look at: it is read by itself.
    assert paths(root / "ignored") == ["deep/x.py"]


def test_a_repository_inside_another_is_read_too(tmp_path):
    root = write(
        tmp_path,
        {
            ".gitignore": "ignored/\n",
            "main.py": "",
            "new/bot/a.py": "",
            "new/bot/.gitignore": "private.py\n",
            "new/bot/private.py": "",
            "new/bot/deeper/b.py": "",
            "added/c.py": "",
            "ignored/d.py": "",
        },
    )

    def git(folder: Path, *args: str) -> None:
        name = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
        subprocess.run(
            ["git", "-C", str(folder), *name, *args], check=True, capture_output=True
        )

    for inner in ("new/bot/deeper", "new/bot", "added", "ignored", "."):
        git(root / inner, "init", "-q")
    git(root / "added", "add", ".")
    git(root / "added", "commit", "-q", "-m", "x")
    # "git add" of a folder with its own .git keeps only its name.
    git(root, "add", "added", "main.py")
    assert paths(root) == [
        "added/c.py",
        "main.py",
        "new/bot/a.py",
        "new/bot/deeper/b.py",
    ]
    # One whose .git is gone is a folder like any other, also when it is the chosen one.
    shutil.rmtree(root / "added" / ".git", onexc=_writable)
    assert "added/c.py" in paths(root)
    assert paths(root / "added") == ["c.py"]


def _writable(remove, path, _error) -> None:
    """git writes its objects read-only, and Windows does not delete such a file."""
    os.chmod(path, stat.S_IWRITE)
    remove(path)


def test_a_git_that_fails_is_done_without(tmp_path, monkeypatch):
    root = write(tmp_path, {".git/config": "", "app.py": ""})

    def failing(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("git", 1)

    monkeypatch.setattr(code_folder.shutil, "which", lambda _name: "git")
    monkeypatch.setattr(code_folder.subprocess, "run", failing)
    assert paths(root) == ["app.py"]


@pytest.mark.parametrize(
    ("line", "kept"),
    [
        ('API_KEY = "hunter2"', f'API_KEY = "{HIDDEN}"'),
        ("bot_token: str = 'a1b2'", f"bot_token: str = '{HIDDEN}'"),
        ('{"password": "дългапарола"}', f'{{"password": "{HIDDEN}"}}'),
        ('login(user, password="x y")', f'login(user, password="{HIDDEN}")'),
        ('x = 1  # парола: hunter2 "ок"', f'x = 1  # парола: {HIDDEN} "ок"'),
        (
            'DSN = "postgres://me:secret1@host/db"',
            f'DSN = "postgres://{HIDDEN}@host/db"',
        ),
        ('go("sk-0123456789abcdef0123")', f'go("{HIDDEN}")'),
        (f'x = "{"a1B2" * 10}"', f'x = "{HIDDEN}"'),
    ],
)
def test_what_looks_like_a_secret_is_written_over(line, kept):
    assert hide_secrets(line) == (kept, 1)


@pytest.mark.parametrize(
    "line",
    [
        'KEY_ENV = "DEEPSEEK_API_KEY"',
        'api_key = os.getenv("DEEPSEEK_API_KEY")',
        'WRONG_PASSWORD = "Паролата не е вярна"',
        'TOKEN_ERROR = "the token is not valid"',
        'token = f"{first}{second}"',
        'password = ""',
        "max_tokens = 1500",
        'SECONDS = "60"',
        f'line = "{"=" * 40}"',
        f'x = "{"1" * 40}"',
        'x = "a_function_with_a_long_name_and_no_digits"',
    ],
)
def test_what_is_no_secret_stays(line):
    assert hide_secrets(line) == (line, 0)


def test_a_private_key_goes_and_the_lines_keep_their_numbers():
    text = 'K = """-----BEGIN RSA PRIVATE KEY-----\nabc\ndef\n-----END RSA PRIVATE KEY-----"""\nx = 1\n'
    hidden, count = hide_secrets(text)
    assert count == 1
    assert "abc" not in hidden
    assert hidden.split("\n").index("x = 1") == text.split("\n").index("x = 1")


def test_the_digest_and_the_stamp_follow_the_code(tmp_path, no_git):
    root = write(tmp_path, {"app.py": "a = 1\n"})
    digest, stamp = read_folder(str(root)).digest, folder_stamp(str(root))
    assert (read_folder(str(root)).digest, folder_stamp(str(root))) == (digest, stamp)
    write(root, {"app.py": "a = 1234\n"})
    assert read_folder(str(root)).digest != digest
    assert folder_stamp(str(root)) != stamp


def test_a_folder_that_cannot_be_asked_about_says_why(tmp_path, no_git, monkeypatch):
    def why(root: Path) -> str:
        with pytest.raises(ProjectNotRead) as told:
            read_folder(str(root))
        return str(told.value)

    assert why(tmp_path / "gone") == NOT_READ_TEXT
    assert why(tmp_path) == NO_CODE_TEXT
    write(tmp_path, {"a.py": "a = 1", "b.py": "b = 1"})
    monkeypatch.setattr(code_folder, "MAX_PROJECT_BYTES", 8)
    assert why(tmp_path) == TOO_LARGE_TEXT
    monkeypatch.setattr(code_folder, "MAX_PROJECT_FILES", 1)
    assert why(tmp_path) == TOO_LARGE_TEXT
    monkeypatch.setattr(code_folder, "MAX_SEEN", 1)
    assert why(tmp_path) == TOO_LARGE_TEXT


def test_a_file_that_goes_away_meanwhile_is_left_out(tmp_path, no_git, monkeypatch):
    root = write(tmp_path, {"a.py": "a = 1", "b.py": "b = 1"})
    read = code_folder._text_of

    def reading(path: Path):
        if path.name == "a.py":
            raise FileNotFoundError(path)
        return read(path)

    monkeypatch.setattr(code_folder, "_text_of", reading)
    project = read_folder(str(root))
    assert ([f["path"] for f in project.files], project.left_out) == (["b.py"], 1)


@pytest.mark.parametrize(
    ("code", "kept"),
    [
        ('d["password"] = "hunter2"', 'd["password"] = "***"'),
        ('os.getenv("DB_PASSWORD", "hunter2")', 'os.getenv("DB_PASSWORD", "***")'),
        ('x = os.getenv("DB_PASS") or "y"', 'x = os.getenv("DB_PASS") or "y"'),
        ('db_pass = env.get("X", "hunter2")', 'db_pass = env.get("X", "***")'),
        (
            'key(token=config("T", default="a1"))',
            'key(token=config("T", default="***"))',
        ),
        ('config("API_KEY", default="hunter2")', 'config("API_KEY", default="***")'),
        ('if password == "hunter2": pass', 'if password == "***": pass'),
        ('ok = "hunter2" != d.get("password")', 'ok = "***" != d.get("password")'),
        (
            'if input("password: ") == "hunter2": 1',
            'if input("password: ") == "***": 1',
        ),
        ('ok = password.strip() in ("hunter2",)', 'ok = password.strip() in ("***",)'),
        ('password = """hunter2"""', 'password = """***"""'),
        ('password = "hun{ter2"', 'password = "***"'),
        ("password = b'hunter2'", "password = b'***'"),
        ('password = "hunter2".encode()', 'password = "***".encode()'),
        ('password = old if old else "hunter2"', 'password = old if old else "***"'),
        ('api_key = SecretStr("hunter2")', 'api_key = SecretStr("***")'),
        ('PASSWORDS = {"me": "hunter2"}', 'PASSWORDS = {"me": "***"}'),
        ('passwords["me"] = "hunter2"', 'passwords["me"] = "***"'),
        ('def f(a, password="hunter2"): ...', 'def f(a, password="***"): ...'),
        ('def f(*, b, password="hunter2"): ...', 'def f(*, b, password="***"): ...'),
        ('(password := "hunter2")', '(password := "***")'),
        ('password: str = ("hunter2")', 'password: str = ("***")'),
        ('ж = "ж"; парола = "тайна"; я = 1', 'ж = "ж"; парола = "***"; я = 1'),
        ("f\"{d.get('password', 'hunter2')}\"", "f\"{d.get('password', '***')}\""),
    ],
)
def test_a_secret_is_found_wherever_the_code_names_it(code, kept):
    assert hide_secrets(code) == (kept, 0 if code == kept else 1)
    compile(kept, "x", "exec", ast.PyCF_ONLY_AST)


def test_two_names_and_two_values():
    assert hide_secrets('(user, token) = ("me", "a1b2")') == (
        '(user, token) = ("me", "***")',
        1,
    )


def test_a_value_on_more_lines_leaves_the_numbers_of_the_lines():
    code = 'password = (\n    "hun"\n    "ter2"\n)\nx = 1\n'
    hidden, count = hide_secrets(code)
    assert count == 1
    assert "hun" not in hidden
    assert "ter2" not in hidden
    assert ast.parse(hidden).body[1].lineno == 5


def test_a_file_of_another_python_is_looked_at_too():
    code = (
        'print "x"\nd["password"] = "hunter2"\nif password == "hunter2": pass\n'
        'p = os.getenv("DB_PASSWORD", "hunter2")\n'
    )
    hidden, count = hide_secrets(code)
    assert (count, "hunter2" in hidden) == (3, False)


def test_code_that_is_nested_too_deep_is_looked_at_by_its_lines(monkeypatch):
    def too_deep(*_args):
        raise RecursionError

    monkeypatch.setattr("views.code_folder._hide_in_code", too_deep)
    assert hide_secrets('d["password"] = "hunter2"') == ('d["password"] = "***"', 1)


@pytest.mark.parametrize(
    "code",
    [
        "pk_constraint_name_list = 1",
        "x = risk.sk_learn_pipeline_steps",
        "sk_test_connection_timeout = 3",
        'if token == "(": pass',
        'if token in ("and", "while"): pass',
        'tokens = {"root": [("keyword1", Name)]}',
        'TOKEN_URL = "https://x/{token}"',
        'p.add_argument("--token", "-t", help="one")',
        'password = ""',
        "def f(password=None, *, token): ...",
    ],
)
def test_a_name_or_a_sign_of_the_program_is_no_secret(code):
    assert hide_secrets(code) == (code, 0)


def test_a_key_of_stripe_is_hidden_in_any_place():
    # Put together here, so that nobody takes this file for one with a key in it.
    key = "sk_" + "live_" + "4a5B" * 6
    assert hide_secrets(f'go("{key}")') == ('go("***")', 1)


# ------------------------------------------------------------- files taken out
def test_a_project_without_a_file_is_the_one_read_without_it(tmp_path, no_git):
    (tmp_path / "app.py").write_text("import keys\nimport other\n", "utf-8")
    (tmp_path / "keys.py").write_text('API_KEY = "hunter2"\n', "utf-8")
    (tmp_path / "other.py").write_text('x = 1\npassword = "hunter2"\n', "utf-8")
    whole = read_folder(str(tmp_path))
    assert whole.files[0]["uses"] == ["keys.py", "other.py"]
    assert whole.hidden == 2

    rest = whole.without({"keys.py", "not there.py"})

    assert rest == read_folder(str(tmp_path), {"keys.py"})
    assert rest.files[0]["uses"] == ["other.py"]
    assert (rest.left_out, rest.hidden) == (1, 1)
    assert rest.masked["other.py"].lines == [(2, f'password = "{HIDDEN}"')]
    assert rest.digest != whole.digest


def test_a_file_that_is_taken_out_is_not_opened(tmp_path, no_git, monkeypatch):
    for name in ("app.py", "keys.py"):
        (tmp_path / name).write_text("x = 1\n", "utf-8")
    opened = []
    text_of = code_folder._text_of
    monkeypatch.setattr(
        code_folder, "_text_of", lambda p: (opened.append(p.name), text_of(p))[1]
    )

    read_folder(str(tmp_path), {"keys.py"})

    assert opened == ["app.py"]


def test_a_project_without_any_file_is_none(tmp_path, no_git):
    (tmp_path / "app.py").write_text("x = 1\n", "utf-8")
    with pytest.raises(ProjectNotRead, match=NO_CODE_TEXT):
        read_folder(str(tmp_path)).without({"app.py"})
