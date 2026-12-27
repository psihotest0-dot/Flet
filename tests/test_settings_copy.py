"""The question at the start when the settings are lost and a good copy is there."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from unittest.mock import MagicMock

import flet as ft
import pytest
from flet.messaging.protocol import MessageAction
from helpers import real_session

import main as main_module
from state.settings import Settings, SettingsCopy, load_settings, save_settings
from views.settings_copy import COPY_TITLE, chats_text, copy_text, wants_copy

USER_ID = "123e4567-e89b-12d3-a456-426614174000"
MADE = datetime(2026, 12, 26, 21, 10)


def known() -> Settings:
    return Settings(
        user_id=USER_ID,
        session_id="s-1",
        chat_sessions=[{"id": "s-1", "name": "Тайно"}, {"id": "s-2", "name": "Чат 2"}],
        display_name="Иван",
        theme="light",
    )


@pytest.fixture
def lost(isolated_settings):
    """The settings were read once without trouble; then the file went."""
    save_settings(known())
    load_settings()
    isolated_settings.unlink()
    return isolated_settings


@pytest.fixture
def built(monkeypatch):
    """The settings ``main`` built the window with; the window itself is not needed."""
    calls: list[Settings] = []
    monkeypatch.setattr(main_module, "setup_logging", lambda: None)
    monkeypatch.setattr(
        main_module, "build_window", lambda page, settings: calls.append(settings)
    )
    return calls


async def asked(page: ft.Page) -> ft.AlertDialog:
    """The window with the question, once it is on the page."""
    for _ in range(50):
        for dialog in page._dialogs.controls:
            if isinstance(dialog, ft.AlertDialog) and dialog.open:
                return dialog
        await asyncio.sleep(0.01)
    raise AssertionError("no question")


async def answer(dialog: ft.AlertDialog, text: str) -> None:
    (button,) = [action for action in dialog.actions if action.content == text]
    button.on_click(None)
    await asyncio.sleep(0.05)


@pytest.mark.parametrize(
    ("count", "text"), [(0, "0 чата"), (1, "1 чат"), (7, "7 чата")]
)
def test_the_chats_are_counted_in_words(count, text):
    assert chats_text(count) == text


def test_the_question_says_which_copy_it_is():
    text = copy_text(SettingsCopy(known(), MADE))

    assert "26.12.2026 21:10" in text
    assert "2 чата" in text
    assert "„Иван“" in text
    assert USER_ID not in text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("button", "wanted"), [("Започни отначало", False), ("Върни ги", True)]
)
async def test_there_are_two_answers_and_no_third(mock_page, button, wanted):
    question = asyncio.ensure_future(wants_copy(mock_page, SettingsCopy(known(), MADE)))
    await asyncio.sleep(0)
    dialog = mock_page.show_dialog.call_args.args[0]
    assert [action.content for action in dialog.actions] == [
        "Започни отначало",
        "Върни ги",
    ]

    await answer(dialog, button)

    assert await question is wanted


@pytest.mark.asyncio
async def test_a_question_that_goes_without_an_answer_keeps_the_identity():
    assert await wants_copy(None, SettingsCopy(known(), MADE)) is True


@pytest.mark.asyncio
async def test_taking_the_copy_builds_the_old_window(lost, built):
    session, _ = real_session()
    main_module.main(session.page)
    dialog = await asked(session.page)

    assert dialog.title.value == COPY_TITLE
    assert session.page.theme_mode == ft.ThemeMode.LIGHT, "the look of the copy"
    assert built == []
    assert not lost.exists(), "nothing is written before the answer"

    await answer(dialog, "Върни ги")

    assert built == [known()]
    assert json.loads(lost.read_text(encoding="utf-8"))["user_id"] == USER_ID


@pytest.mark.asyncio
async def test_starting_anew_leaves_the_copy_on_the_disk(lost, built, caplog):
    session, _ = real_session()
    main_module.main(session.page)
    await answer(await asked(session.page), "Започни отначало")

    (settings,) = built
    assert settings == Settings()
    assert "starting anew" in caplog.text

    # What ``build_window`` does with it, and the start after that.
    settings.user_id = "u-new"
    save_settings(settings)
    assert load_settings().user_id == "u-new"
    (kept,) = lost.parent.glob("settings.json.bak.*")
    assert json.loads(kept.read_text(encoding="utf-8"))["user_id"] == USER_ID


@pytest.mark.asyncio
async def test_settings_that_are_there_bring_no_question(isolated_settings, built):
    save_settings(known())
    session, _ = real_session()

    main_module.main(session.page)

    assert built == [known()]


@pytest.mark.asyncio
async def test_a_window_that_cannot_be_built_says_so(lost, monkeypatch, caplog):
    monkeypatch.setattr(main_module, "setup_logging", lambda: None)
    monkeypatch.setattr(
        main_module, "build_window", MagicMock(side_effect=RuntimeError("no window"))
    )
    session, connection = real_session()
    main_module.main(session.page)
    await answer(await asked(session.page), "Върни ги")

    assert "The window was not built" in caplog.text
    assert MessageAction.SESSION_CRASHED in connection.actions()
