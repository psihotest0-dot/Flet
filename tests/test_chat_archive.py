"""The archive of the conversations (P107): the list, reading one, deleting one for good."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft
import pytest

from api.errors import APIError
from api.models import ArchivedConversation, Message
from state.settings import Settings, save_settings
from views.chat import ChatView
from views.chat_archive import (
    ARCHIVE_EMPTY_TEXT,
    ARCHIVE_READ_LIMIT,
    archive_subtitle,
    archive_title,
    transcript,
)

CHAT_1 = "11111111-1111-1111-1111-111111111111"
OLD = "archived:aaaaaaaa-0000-4000-8000-000000000001"
OLDER = "archived:bbbbbbbb-0000-4000-8000-000000000002"


def conversation(archive_id: str = OLD, **fields) -> ArchivedConversation:
    values = {
        "archive_id": archive_id,
        "name": "Чат 3",
        "original_session_id": CHAT_1,
        "archived_at": datetime(2026, 12, 5, 12, 0, tzinfo=UTC),
        "last_message_at": datetime(2026, 12, 4, 12, 0, tzinfo=UTC),
        "messages": 4,
        "first_message": "здравей,\n как си?",
    }
    values.update(fields)
    return ArchivedConversation(**values)


def make_view(mock_page, mock_api_client) -> ChatView:
    save_settings(
        Settings(
            user_id="user-1",
            session_id=CHAT_1,
            chat_sessions=[{"id": CHAT_1, "name": "Чат 1"}],
        )
    )
    view = ChatView(mock_page, mock_api_client)
    view.update = MagicMock()
    mock_page.run_task.reset_mock()
    mock_page.show_dialog.reset_mock()
    mock_api_client.reset_mock()
    return view


async def open_archive(view, mock_page, mock_api_client, conversations):
    mock_api_client.list_archive = AsyncMock(return_value=conversations)
    await view.on_archive_click(None)
    dialog = mock_page.show_dialog.call_args.args[0]
    empty, rows = dialog.content.controls
    return dialog, empty, rows


async def press(mock_page, button: ft.IconButton) -> None:
    """Press a button whose click starts a task, and run the task."""
    mock_page.run_task.reset_mock()
    button.on_click(None)
    task, *args = mock_page.run_task.call_args.args
    await task(*args)


# ------------------------------------------------------------- the words
def test_the_words_of_an_archived_conversation():
    assert archive_title(conversation()) == "Чат 3"
    assert archive_title(conversation(name="  ")) == "Без име"
    line = archive_subtitle(conversation())
    assert line.startswith("04.12.2026 · 4 съобщения · „здравей, как си?“")
    assert "1 съобщение" in archive_subtitle(conversation(messages=1, first_message=""))
    assert "„" not in archive_subtitle(conversation(first_message=""))


def test_the_transcript_names_who_wrote_and_says_when_it_is_cut():
    messages = [
        Message(role="user", content=" здравей "),
        Message(role="assistant", content="здрасти"),
    ]
    assert transcript(messages, 2) == "Ти: здравей\n\nЛили: здрасти"
    assert transcript(messages, 2, "Мария") == "Мария: здравей\n\nЛили: здрасти"
    assert transcript(messages, 250).startswith(
        "(Показани са последните 2 от 250 съобщения.)"
    )


# --------------------------------------------------------------- the list
@pytest.mark.asyncio
async def test_the_archive_lists_the_conversations(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    dialog, empty, rows = await open_archive(
        view, mock_page, mock_api_client, [conversation(), conversation(OLDER)]
    )

    assert dialog.title.value == "Архив на разговорите"
    assert empty.visible is False
    assert len(rows.controls) == 2
    assert rows.controls[0].title.value == "Чат 3"
    assert view.archive_btn.tooltip == "Архив на разговорите"


@pytest.mark.asyncio
async def test_an_empty_archive_says_what_goes_there(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    _dialog, empty, rows = await open_archive(view, mock_page, mock_api_client, [])

    assert empty.visible is True
    assert empty.value == ARCHIVE_EMPTY_TEXT
    assert rows.controls == []


@pytest.mark.asyncio
async def test_an_archive_that_cannot_be_read_says_so(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.list_archive = AsyncMock(side_effect=APIError(500, "boom"))

    with patch("views.chat_archive.show_snackbar") as snackbar:
        await view.on_archive_click(None)

    assert "Архивът не можа да се зареди" in snackbar.call_args.args[1]
    mock_page.show_dialog.assert_not_called()


# ------------------------------------------------------------ reading one
@pytest.mark.asyncio
async def test_reading_an_archived_conversation_shows_its_messages(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    _dialog, _empty, rows = await open_archive(
        view,
        mock_page,
        mock_api_client,
        [conversation(), conversation(OLDER, name="Чат 2", messages=2)],
    )
    mock_api_client.get_messages = AsyncMock(
        return_value=[
            Message(role="user", content="здравей"),
            Message(role="assistant", content="здрасти"),
        ]
    )
    read_button = rows.controls[1].trailing.controls[0]

    await press(mock_page, read_button)

    mock_api_client.get_messages.assert_awaited_once_with(
        OLDER, limit=ARCHIVE_READ_LIMIT
    )
    reader = mock_page.show_dialog.call_args.args[0]
    assert reader.title.value == "Чат 2"
    text = reader.content.controls[0]
    assert text.value == "Ти: здравей\n\nЛили: здрасти"
    assert text.selectable is True


@pytest.mark.asyncio
async def test_an_archived_conversation_names_the_person_as_the_chat_does(
    mock_page, mock_api_client
):
    # Ф7 а: the name from the settings, not "Ти".
    view = make_view(mock_page, mock_api_client)
    view.set_display_name("Мария")
    _dialog, _empty, rows = await open_archive(
        view, mock_page, mock_api_client, [conversation(messages=2)]
    )
    mock_api_client.get_messages = AsyncMock(
        return_value=[
            Message(role="user", content="здравей"),
            Message(role="assistant", content="здрасти"),
        ]
    )

    await press(mock_page, rows.controls[0].trailing.controls[0])

    reader = mock_page.show_dialog.call_args.args[0]
    assert reader.content.controls[0].value == "Мария: здравей\n\nЛили: здрасти"


@pytest.mark.asyncio
async def test_a_conversation_that_cannot_be_read_says_so(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    _dialog, _empty, rows = await open_archive(
        view, mock_page, mock_api_client, [conversation()]
    )
    mock_api_client.get_messages = AsyncMock(side_effect=APIError(500, "boom"))
    shown = mock_page.show_dialog.call_count

    with patch("views.chat_archive.show_snackbar") as snackbar:
        await press(mock_page, rows.controls[0].trailing.controls[0])

    assert "не можа да се прочете" in snackbar.call_args.args[1]
    assert mock_page.show_dialog.call_count == shown, "no reader"


# ---------------------------------------------------------- deleting one
@pytest.mark.asyncio
async def test_deleting_one_for_good_asks_deletes_it_and_takes_it_off_the_list(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    _dialog, empty, rows = await open_archive(
        view, mock_page, mock_api_client, [conversation(), conversation(OLDER)]
    )
    mock_api_client.delete_session = AsyncMock()

    with (
        patch(
            "views.chat_archive.confirm_dialog", new=AsyncMock(return_value=True)
        ) as ask,
        patch("views.chat_archive.show_snackbar") as snackbar,
    ):
        await press(mock_page, rows.controls[0].trailing.controls[1])

    assert "„Чат 3“ ще бъде изтрит завинаги" in ask.await_args.args[2]
    mock_api_client.delete_session.assert_awaited_once_with(OLD)
    assert [tile.title.value for tile in rows.controls] == ["Чат 3"]
    assert len(rows.controls) == 1
    assert empty.visible is False
    assert snackbar.call_args.kwargs["success"] is True

    with patch("views.chat_archive.confirm_dialog", new=AsyncMock(return_value=True)):
        await press(mock_page, rows.controls[0].trailing.controls[1])

    mock_api_client.delete_session.assert_awaited_with(OLDER)
    assert rows.controls == []
    assert empty.visible is True


@pytest.mark.asyncio
async def test_declining_or_a_failed_delete_keeps_it(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    _dialog, _empty, rows = await open_archive(
        view, mock_page, mock_api_client, [conversation()]
    )
    mock_api_client.delete_session = AsyncMock()
    delete_button = rows.controls[0].trailing.controls[1]

    with patch("views.chat_archive.confirm_dialog", new=AsyncMock(return_value=False)):
        await press(mock_page, delete_button)
    mock_api_client.delete_session.assert_not_awaited()
    assert len(rows.controls) == 1

    mock_api_client.delete_session = AsyncMock(side_effect=APIError(500, "boom"))
    with (
        patch("views.chat_archive.confirm_dialog", new=AsyncMock(return_value=True)),
        patch("views.ui_utils.show_snackbar") as snackbar,
    ):
        await press(mock_page, delete_button)
    assert "Грешка при изтриване на разговора" in snackbar.call_args.args[1]
    assert len(rows.controls) == 1
