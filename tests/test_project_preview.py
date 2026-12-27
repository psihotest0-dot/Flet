"""The window with the files of a folder, before a project of code is attached."""

from __future__ import annotations

import asyncio

import flet as ft
import pytest
from helpers import real_session

from views.code_folder import FolderProject, MaskedFile
from views.project_preview import (
    MAX_LINE_CHARS,
    MOST_LINES,
    ProjectPreview,
    choose_files,
    files_text,
    masked_lines,
)


def project(*paths: str, **masked: MaskedFile) -> FolderProject:
    return FolderProject(
        name="Бот",
        folder="C:/Бот",
        digest="d",
        files=[{"path": path, "text": "x = 1\n"} for path in paths],
        left_out=0,
        masked={f"{name}.py": its for name, its in masked.items()},
    )


def texts(control: ft.Control) -> list[str]:
    """Everything written in the window, from top to bottom."""
    found = []
    for name in ("content", "controls", "title"):
        inner = getattr(control, name, None)
        for part in inner if isinstance(inner, list) else [inner]:
            if isinstance(part, ft.Control):
                found += texts(part)
    if isinstance(control, ft.Text):
        found.append(control.value)
    if isinstance(control, ft.Checkbox):
        found.append(control.label)
    return found


def tick(preview: ProjectPreview, path: str, value: bool) -> None:
    preview.ticks[path].value = value
    preview._on_tick(None)


def test_files_are_counted_in_words():
    assert [files_text(1), files_text(60)] == ["1 файл", "60 файла"]


def test_the_lines_with_something_hidden_are_cut_and_counted():
    short = MaskedFile(1, [(12, 'password = "***"')])
    assert masked_lines(short) == ['12: password = "***"']

    many = MaskedFile(20, [(n, "x" * 500) for n in range(1, MOST_LINES + 9)])
    shown = masked_lines(many)
    assert len(shown) == MOST_LINES + 1
    assert shown[0] == "1: " + "x" * (MAX_LINE_CHARS - 1) + "…"
    assert shown[-1] == "… и още 8"


@pytest.mark.asyncio
async def test_the_files_with_something_hidden_stand_first(mock_page):
    read = project(
        "a.py", "b.py", "keys.py", keys=MaskedFile(2, [(3, 'token = "***"')])
    )
    preview = ProjectPreview(mock_page, read, {"b.py"})

    written = texts(preview.dialog)[-8:-1]  # the last is the title
    assert written == [
        "Тръгват 2 от 3 файла, скрити стойности: 2.",
        "Със скрито (1)",
        "keys.py",
        '3: token = "***"',
        "Останалите (2)",
        "a.py",
        "b.py",
    ]
    assert preview.taken_out == {"b.py"}


@pytest.mark.asyncio
async def test_a_tick_changes_the_count_and_nothing_cannot_be_attached(mock_page):
    preview = ProjectPreview(
        mock_page, project("a.py", "keys.py", keys=MaskedFile(1, [])), ()
    )
    assert preview.attach_btn.disabled is False

    tick(preview, "keys.py", False)
    assert preview.count.value == "Тръгват 1 от 2 файла."
    tick(preview, "a.py", False)
    assert preview.count.value == "Тръгват 0 от 2 файла."
    assert preview.attach_btn.disabled is True
    tick(preview, "a.py", True)
    assert preview.attach_btn.disabled is False


@pytest.mark.parametrize("attach", [True, False])
@pytest.mark.asyncio
async def test_the_answer_on_a_real_page(monkeypatch, attach):
    session, connection = real_session()
    made = []
    init = ProjectPreview.__init__

    def remember(self, *args):
        init(self, *args)
        made.append(self)

    monkeypatch.setattr(ProjectPreview, "__init__", remember)
    waiting = asyncio.ensure_future(
        choose_files(session.page, project("a.py", "b.py"), {"b.py"})
    )
    await asyncio.sleep(0)
    (preview,) = made
    assert preview.dialog.open is True

    connection.sent.clear()
    tick(preview, "a.py", False)
    tick(preview, "b.py", True)
    assert connection.sent, "the count reached the client"
    cancel, attach_btn = preview.dialog.actions
    (attach_btn if attach else cancel).on_click(None)

    assert await waiting == (frozenset({"a.py"}) if attach else None)
    assert preview.dialog.open is False
    attach_btn.on_click(None)  # A second press while the window goes away.


@pytest.mark.asyncio
async def test_without_a_page_nothing_is_chosen():
    assert await choose_files(None, project("a.py"), ()) is None
