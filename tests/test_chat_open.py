"""After a wait the chat asks whether the same conversation is still open (views.chat_open).

The person may open another chat while the backend answers. What came for the first one
must not land in the second: that was the cause of several bugs, each of them one forgotten
comparison. So the code itself is read here: ``session_id`` is compared in one place only,
and in a method that waits nothing of the open chat is touched before it asked again.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from views.chat_open import ChatOpenMixin

VIEWS = Path(__file__).resolve().parent.parent / "views"
PARTS = [path for path in sorted(VIEWS.glob("chat*.py")) if path.name != "chat_open.py"]

GUARDS = {"_is_open", "_is_free"}
# Waits, and answers yes only after it asked: nothing is waited for between the two.
ASKS_ITSELF = {"_failed_turn_is_stored"}
# What belongs to the open conversation: what is kept for it ...
KEPT = {
    "attachments",
    "code_project",
    "pinned_book",
    "_history_truncated",
    "_last_assistant_msg",
    "_last_assistant_row",
    "_older_row",
    "_oldest_id",
    "_tail_id",
    "_unseen_turns",
}
# ... and what writes on its screen without asking by itself.
WRITERS = {
    "add_message",
    "_append_new",
    "_forget_project",
    "_forget_tail",
    "_note_history",
    "_render_attachments",
    "_render_book",
    "_render_project",
    "_restore_previous_answer",
    "_set_input",
    "_show_history_retry",
    "_show_task",
}
# What is right although nothing was asked, and why.
MEANT = {
    ("on_session_change", "session_id"): "the chat that stays open, whichever it is",
    ("load_paired_sessions", "session_id"): "the chat that stays open, whichever it is",
    ("open_book_picker", "session_id"): "the chat that is open when the list is shown",
    ("on_delete_chat_click", "session_id"): "the chat that was opened meanwhile",
    ("on_remove_chat_click", "session_id"): "the chat that was opened meanwhile",
    ("_learn_tail", "_unseen_turns"): "_draw_again says no without having waited",
}


def _own(node: ast.AST, name: str | None = None) -> bool:
    """Whether ``node`` is ``self.name``."""
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        and name in (None, node.attr)
    )


class Waits:
    """Follows one method: ``sure`` is whether the open chat is known to be the same.

    ``unasked`` collects what is touched while it is not known. A name that holds the
    answer (``still_open``) counts as the answer until the next wait.
    """

    def __init__(self, method: ast.AsyncFunctionDef):
        self.unasked: list[tuple[int, str]] = []
        self.answers: set[str] = set()
        self.block(method.body, True)

    def block(self, body: list[ast.stmt], sure: bool) -> bool | None:
        """``None``: what follows the block is never reached."""
        now: bool | None = sure
        for statement in body:
            if now is None:
                return None
            now = self.statement(statement, now)
        return now

    def statement(self, node: ast.stmt, sure: bool) -> bool | None:
        match node:
            case ast.If():
                yes, no = self.ask(node.test, sure)
                return both(self.block(node.body, yes), self.block(node.orelse, no))
            case ast.While():
                yes, no = self.ask(node.test, sure)
                end = self.block(node.body, yes)
                if end is False:
                    self.block(node.body, self.ask(node.test, False)[0])
                return no and end is not False
            case ast.For() | ast.AsyncFor():
                sure = self.look(node.iter, sure) and isinstance(node, ast.For)
                end = self.block(node.body, sure)
                if end is False and sure:
                    self.block(node.body, False)
                return both(self.block(node.orelse, sure), end)
            case ast.Try():
                end = self.block(node.body, sure)
                waits = any(
                    isinstance(n, ast.Await) for s in node.body for n in walk(s)
                )
                ends = [self.block(h.body, sure and not waits) for h in node.handlers]
                if end is not None:
                    end = self.block(node.orelse, end)
                for other in ends:
                    end = both(end, other)
                last = self.block(node.finalbody, bool(end) and not (waits and not end))
                return None if end is None or last is None else last
            case ast.With() | ast.AsyncWith():
                for item in node.items:
                    sure = self.look(item.context_expr, sure)
                return self.block(node.body, sure and isinstance(node, ast.With))
            case ast.Return() | ast.Raise() | ast.Continue() | ast.Break():
                self.look(node, sure)
                return None
            case ast.Assign(targets=[ast.Name(id=name)], value=value) if self.is_guard(
                value
            ):
                self.answers.add(name)
                return sure
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return sure
        return self.look(node, sure)

    def is_guard(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Call):
            return _own(node.func) and node.func.attr in GUARDS
        if isinstance(node, ast.Name):
            return node.id in self.answers
        # The last answer on the screen is an object of one conversation.
        return (
            isinstance(node, ast.Compare)
            and isinstance(node.ops[0], ast.Is)
            and _own(node.comparators[0], "_last_assistant_msg")
        )

    def ask(self, test: ast.expr, sure: bool) -> tuple[bool, bool]:
        """What is known when ``test`` is true, and when it is not."""
        if self.is_guard(test):
            return True, sure
        match test:
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                yes, no = self.ask(operand, sure)
                return no, yes
            case ast.Compare(ops=[ast.IsNot()]):
                same = ast.Compare(test.left, [ast.Is()], test.comparators)
                yes, no = self.ask(same, sure)
                return no, yes
            case ast.Await(value=ast.Call(func=func)) if (
                _own(func) and func.attr in ASKS_ITSELF
            ):
                self.look(test, sure)
                return True, False
            case ast.BoolOp():
                # Each part is reached only through the ones before it.
                through = isinstance(test.op, ast.And)
                left = []
                for value in test.values:
                    yes, no = self.ask(value, sure)
                    sure = yes if through else no
                    left.append(no if through else yes)
                return (sure, all(left)) if through else (all(left), sure)
        sure = self.look(test, sure)
        return sure, sure

    def look(self, node: ast.AST, sure: bool) -> bool:
        """Note what ``node`` touches; after an ``await`` in it nothing is known."""
        found = list(walk(node))
        waits = any(isinstance(n, ast.Await) for n in found)
        for n in found:
            name = touched(n)
            # What a wait gives is stored after it: ``self.x = await ...``.
            stored = isinstance(getattr(n, "ctx", None), ast.Store)
            if name and (not sure or (waits and stored)):
                self.unasked.append((n.lineno, name))
        if waits:
            self.answers.clear()
        return sure and not waits


def both(one: bool | None, other: bool | None) -> bool | None:
    """What is known where two ways meet."""
    if one is None or other is None:
        return other if one is None else one
    return one and other


def walk(node: ast.AST):
    """``node`` and what is in it, without the functions defined there."""
    yield node
    for child in ast.iter_child_nodes(node):
        if not isinstance(
            child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
        ):
            yield from walk(child)


def touched(node: ast.AST) -> str | None:
    """What of the open conversation ``node`` reads or changes."""
    if _own(node, "session_id"):
        return "session_id"
    if _own(node) and node.attr in KEPT and isinstance(node.ctx, ast.Store):
        return node.attr
    if isinstance(node, ast.Call) and _own(node.func) and node.func.attr in WRITERS:
        return node.func.attr
    return None


def unasked(source: str) -> list[tuple[str, int, str]]:
    """``(method, line, what)`` of everything touched after a wait without asking."""
    return [
        (method.name, line, name)
        for method in ast.walk(ast.parse(source))
        if isinstance(method, ast.AsyncFunctionDef)
        for line, name in sorted(set(Waits(method).unasked))
    ]


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("path", PARTS, ids=lambda path: path.name)
def test_the_open_chat_is_compared_in_one_place(path):
    by_hand = [
        node.lineno
        for node in ast.walk(ast.parse(_source(path)))
        if isinstance(node, ast.Compare)
        and any(_own(side, "session_id") for side in (node.left, *node.comparators))
    ]

    assert not by_hand, f"{path.name}: ask self._is_open() at the lines {by_hand}"


@pytest.mark.parametrize("path", PARTS, ids=lambda path: path.name)
def test_nothing_of_the_open_chat_is_touched_after_a_wait_without_asking(path):
    found = [
        f"{path.name}:{line} {method}: {name}"
        for method, line, name in unasked(_source(path))
        if (method, name) not in MEANT
    ]

    assert not found, "ask self._is_open(session_id) after the await first"


def test_every_exception_is_still_there():
    there = {
        (method, name) for path in PARTS for method, _, name in unasked(_source(path))
    }

    assert set(MEANT) <= there, "take what is gone out of MEANT"


# --------------------------------------------------------- the reading itself
LOAD = """
class View:
    async def load(self):
        session_id = self.session_id
        {}
"""


def _reads(*lines: str) -> list[str]:
    return [name for _, _, name in unasked(LOAD.format("\n        ".join(lines)))]


@pytest.mark.parametrize(
    ("lines", "wrong"),
    [
        (["book = await get()", "self.pinned_book = book"], ["pinned_book"]),
        (["self.pinned_book = await get()"], ["pinned_book"]),
        (
            [
                "b = await get()",
                "if self._is_open(session_id):",
                "    self.pinned_book = b",
            ],
            [],
        ),
        (
            ["b = await get()", "if self._is_open(session_id):", "    pass"]
            + ["self.pinned_book = b"],
            ["pinned_book"],
        ),
        (
            ["b = await get()", "if not b or not self._is_free(session_id):"]
            + ["    return", "self.pinned_book = b"],
            [],
        ),
        (
            ["b = await get()", "if not b and not self._is_open(session_id):"]
            + ["    return", "self.pinned_book = b"],
            ["pinned_book"],
        ),
        (
            ["b = await get()", "same = self._is_open(session_id)", "if same:"]
            + ["    self._render_book()", "    await get()", "    self._render_book()"],
            ["_render_book"],
        ),
        (["if a:", "    await get()", "    return", "self.pinned_book = None"], []),
        (["if a:", "    await get()", "self.pinned_book = None"], ["pinned_book"]),
        (
            ["try:", "    b = await get()", "except E:", "    self._render_book()"],
            ["_render_book"],
        ),
        (
            ["while True:", "    self._render_book()", "    await get()"],
            ["_render_book"],
        ),
        (["for a in b:", "    await get(self.session_id)"], ["session_id"]),
        (
            ["if not self._is_open(a) and not await get():", "    self._render_book()"],
            ["_render_book"],
        ),
    ],
)
def test_the_reading_tells_what_was_asked_from_what_was_not(lines, wrong):
    assert _reads(*lines) == wrong


# ------------------------------------------------------------- the answers
@pytest.mark.parametrize(
    ("streaming", "emptying", "answers"),
    [
        (False, None, (True, True, True)),
        (True, None, (True, False, False)),
        (False, "s-1", (True, True, False)),
        (False, "s-2", (True, True, True)),
    ],
)
def test_the_three_questions(streaming, emptying, answers):
    chat = ChatOpenMixin()
    chat.session_id, chat._is_streaming, chat._emptying = "s-1", streaming, emptying

    asked = (chat._is_open("s-1"), chat._is_free("s-1"), chat._may_begin_turn())

    assert asked == answers
    assert not chat._is_open("s-2")
    assert not chat._is_free("s-2")
