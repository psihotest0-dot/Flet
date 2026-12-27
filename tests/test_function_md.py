"""``docs/functions.md`` follows the code, and ``function.md`` names every module.

AGENTS.md rule 8. The list of the functions was written by hand once: names were missing for
days, and what it said of some was not true any more. Now ``tools/functions.py`` makes it
from the docstrings, and by hand stays what the code cannot say.
"""

from __future__ import annotations

import ast
import re

import pytest

from tools import functions

HANDBOOK = functions.ROOT / "function.md"
MODULES = [path.relative_to(functions.ROOT).as_posix() for path in functions.sources()]
# Still without a docstring on 2026-12-27; nothing is added here, only taken out.
NOT_YET = {
    "OracleDecisionPage._no_decisions_is_an_empty_list",
    "OracleDecisionPage._no_next_page_is_zero",
    "OracleView._load_job",
    "OracleView._poll_job",
    "OracleView._progress_row",
    "OracleView._row",
    "OracleView._set_error",
    "OracleView._set_loading",
    "OracleView._show_first_page",
    "OracleView._touch",
    "SystemStatusView.fetch",
    "SystemStatusView.render",
}


def _function(source: str) -> functions.Function:
    return ast.parse(source).body[0]


def test_the_sources_were_found():
    assert {"main.py", "api/client.py", "state/settings.py", "views/chat.py"} <= set(
        MODULES
    )
    assert not [name for name in MODULES if name.endswith("__init__.py")]


def test_the_list_is_what_the_code_says():
    # Not the whole text in the message: a difference is a hundred thousand letters long.
    current = functions.TARGET.read_text(encoding="utf-8") == functions.whole_text()

    assert current, "docs/functions.md is old: run `python tools/functions.py`"


@pytest.mark.parametrize("path", functions.sources(), ids=MODULES)
def test_something_is_said_of_every_name(path):
    missing = [name for name in functions.undescribed(path) if name not in NOT_YET]

    assert not missing, f"write a docstring for {', '.join(missing)} ({path.name})"


def test_the_map_names_every_module_and_no_other():
    text = HANDBOOK.read_text(encoding="utf-8")
    named = re.findall(r"(?m)^\| \[([\w/]+\.py)\]\(\1\) \| \S", text)

    assert sorted(named) == sorted([*MODULES, "tools/functions.py"])


@pytest.mark.parametrize(
    ("source", "shown"),
    [
        ("def f(): pass", "f()"),
        ("async def f(self, a, b=1): pass", "async f(a, b)"),
        ("def f(cls, *names, last, **rest): pass", "f(*names, last, **rest)"),
        ("def f(a, /, *, b): pass", "f(a, b)"),
        ("@property\ndef f(self): pass", "f"),
    ],
)
def test_a_function_is_shown_with_what_it_takes(source, shown):
    assert functions.signature(_function(source)) == shown


def test_only_the_first_paragraph_is_shown_as_markdown():
    source = 'def f():\n    """See ``x`` and\n    :class:`Y`.\n\n    More.\n    """'

    assert functions.said(_function(source)) == "See `x` and `Y`."


def test_a_name_nothing_is_said_of_is_found(tmp_path):
    module = tmp_path / "module.py"
    module.write_text(
        "class A:\n"
        '    """Said."""\n'
        "    def __enter__(self): pass\n"
        "    def silent(self): pass\n"
        "    @property\n"
        '    def value(self):\n        """Said."""\n'
        "    @value.setter\n"
        "    def value(self, new): pass\n"
        "def build_window():\n"
        '    """Said."""\n'
        "    def inner(): pass\n"
        "def other():\n"
        '    """Said."""\n'
        "    def helper(): pass\n",
        encoding="utf-8",
    )

    assert functions.undescribed(module) == ["A.silent", "build_window.inner"]
