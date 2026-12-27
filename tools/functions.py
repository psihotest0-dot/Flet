"""Writes ``docs/functions.md``: every function and class, from what the code says of it.

``python tools/functions.py`` after a change of the code; ``tests/test_function_md.py`` fails
while the file is not up to date. What cannot be read from the code - which module does
what, and why it is made so - is written by hand in ``function.md``.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "docs" / "functions.md"
HEAD = """# Функции и класове по файлове

Този файл се прави от кода: `python tools/functions.py`. Не го пиши на ръка — промени
обяснението (docstring) на функцията и го направи наново. Кое къде е и защо е така:
[function.md](../function.md).
"""
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
Function = ast.FunctionDef | ast.AsyncFunctionDef
# These build a whole window: the functions inside them are described as well.
WITH_INNER = {"build_window"}


def sources() -> list[Path]:
    """The modules of the app: ``main.py`` and the three packages."""
    found = [ROOT / "main.py"]
    for folder in ("api", "state", "views"):
        found += sorted((ROOT / folder).glob("*.py"))
    return [path for path in found if path.name != "__init__.py"]


def said(node: ast.AST) -> str:
    """The first paragraph of the docstring, on one line and as Markdown."""
    text = (ast.get_docstring(node) or "").split("\n\n")[0]
    text = re.sub(r":\w+:`~?([^`]+)`", r"`\1`", text.replace("``", "`"))
    return " ".join(text.split())


def _decorated(node: Function) -> set[str]:
    return {ast.unparse(decorator) for decorator in node.decorator_list}


def signature(node: Function) -> str:
    """``async name(what, it, takes)``; a property is only its name."""
    if "property" in _decorated(node):
        return node.name
    given = node.args
    names = [arg.arg for arg in (*given.posonlyargs, *given.args)]
    if given.vararg:
        names.append(f"*{given.vararg.arg}")
    names += [arg.arg for arg in given.kwonlyargs]
    if given.kwarg:
        names.append(f"**{given.kwarg.arg}")
    if names[:1] in (["self"], ["cls"]):
        names = names[1:]
    before = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
    return f"{before}{node.name}({', '.join(names)})"


def members(body: list[ast.stmt]) -> Iterator[Function]:
    """The functions to describe: not the setter of a property, nor what Python calls
    by itself (``__exit__``) when nothing is said of it."""
    for node in body:
        if not isinstance(node, FUNCTIONS):
            continue
        if any(name.endswith(".setter") for name in _decorated(node)):
            continue
        if node.name.startswith("__") and not said(node):
            continue
        yield node


def undescribed(path: Path) -> list[str]:
    """The names of a module that nothing is said of."""
    missing = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ClassDef):
            described = [(node.name, node)]
            described += [(f"{node.name}.{m.name}", m) for m in members(node.body)]
        elif isinstance(node, FUNCTIONS):
            described = [(node.name, node)]
            if node.name in WITH_INNER:
                described += [(f"{node.name}.{m.name}", m) for m in members(node.body)]
        else:
            continue
        missing += [name for name, found in described if not said(found)]
    return missing


def _line(node: Function, indent: str = "") -> str:
    words = said(node)
    return f"{indent}- `{signature(node)}`" + (f" — {words}" if words else "")


def module_text(path: Path) -> str:
    """The part of the file about one module."""
    name = path.relative_to(ROOT).as_posix()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines = [f"## [{name}](../{name})", "", said(tree), ""]
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            lines.append(f"- **`{node.name}`** — {said(node)}")
            lines += [_line(member, "  ") for member in members(node.body)]
        elif isinstance(node, FUNCTIONS):
            lines.append(_line(node))
            if node.name in WITH_INNER:
                lines += [_line(inner, "  ") for inner in members(node.body)]
    return "\n".join(lines).rstrip() + "\n"


def whole_text() -> str:
    """What ``docs/functions.md`` has to be now."""
    return "\n".join([HEAD, *(module_text(path) for path in sources())])


if __name__ == "__main__":
    TARGET.write_text(whole_text(), encoding="utf-8", newline="\n")
    without = [f"{p.name}: {name}" for p in sources() for name in undescribed(p)]
    if without:
        sys.exit("No docstring: " + ", ".join(without))
