"""The dialog "Търсене в разговорите": what it reads, shows and opens."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft
import httpx
import pytest
from helpers import mounted

from api.errors import APIError
from api.models import ArchivedConversation, Message
from state.settings import Settings, save_settings
from views import theme
from views.chat import ChatView
from views.conversation_search import (
    CONTEXT_MESSAGES,
    Conversation,
    SearchedMessage,
)
from views.search_dialog import (
    FOUND_KEY,
    MAX_SHOWN,
    READING_TEXT,
    SearchDialog,
    counted,
)

CHAT_1 = "11111111-1111-1111-1111-111111111111"
CHAT_2 = "22222222-2222-2222-2222-222222222222"
OLD = "archived:aaaaaaaa-0000-4000-8000-000000000001"
START = datetime(2024, 12, 1, 12, 0, tzinfo=UTC)

TALKS = {
    CHAT_1: ["Колко е сметката за ток?", "Сметката е **80 евро**."],
    CHAT_2: ["Рецепта за баница", "Точи се на ръка."],
    OLD: ["Стара сметка за вода", "Платена е."],
}


def messages(texts: list[str], day: int = 0) -> list[Message]:
    return [
        Message(
            id=f"{day}-{i}",
            role="assistant" if i % 2 else "user",
            content=text,
            created_at=START + timedelta(days=day, minutes=i),
        )
        for i, text in enumerate(texts)
    ]


@pytest.fixture
def backend(mock_api_client):
    """A backend with two chats of the list and one conversation in the archive."""

    async def get_messages(session_id, limit=None, before=None):
        return messages(TALKS[session_id], day=list(TALKS).index(session_id) * -1)

    mock_api_client.get_messages = AsyncMock(side_effect=get_messages)
    mock_api_client.list_archive = AsyncMock(
        return_value=[
            ArchivedConversation(
                archive_id=OLD, name="Чат 9", archived_at=START, last_message_at=START
            )
        ]
    )
    return mock_api_client


@pytest.fixture
def view(mock_page, backend) -> ChatView:
    save_settings(
        Settings(
            user_id="user-1",
            session_id=CHAT_1,
            display_name="Мария",
            chat_sessions=[
                {"id": CHAT_1, "name": "Чат 1"},
                {"id": CHAT_2, "name": "Рецепти"},
            ],
        )
    )
    view = ChatView(mock_page, backend)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()
    mock_page.run_task.reset_mock()
    mock_page.show_dialog.reset_mock()
    return view


def opened(view, mock_page) -> SearchDialog:
    """Press the button; the dialog, before it has read anything."""
    view.search_btn.on_click(None)
    read = mock_page.run_task.call_args.args[0]
    search = read.__self__
    assert mock_page.show_dialog.call_args.args[0] is search.dialog
    return search


async def ready(view, mock_page) -> SearchDialog:
    search = opened(view, mock_page)
    await search.read()
    return search


def type_query(search: SearchDialog, query: str) -> list[ft.ListTile]:
    search.field.value = query
    search.field.on_change(None)
    return search.rows.controls


def text_of(control: ft.Text) -> str:
    return control.value or "".join(span.text for span in control.spans)


# ---------------------------------------------------------------- what is searched
@pytest.mark.asyncio
async def test_the_chats_and_the_archive_are_searched_the_newest_first(view, mock_page):
    search = await ready(view, mock_page)
    assert search.status.value == (
        "Търси се в 6 съобщения от 3 разговора, заедно с архива."
    )
    assert search.rows.controls == []

    rows = type_query(search, "сметка")

    assert [row.title.value.split(" · ")[:2] for row in rows] == [
        ["Чат 1", "Лили"],
        ["Чат 1", "Мария"],
        ["Чат 9 (архив)", "Мария"],
    ]
    assert text_of(rows[0].subtitle) == "Сметката е 80 евро."
    marked = [span.text for span in rows[0].subtitle.spans if span.style]
    assert marked == ["Сметка"]
    assert search.status.value == "Намерени: 3."


@pytest.mark.asyncio
async def test_each_letter_looks_in_what_was_read_and_asks_nothing(
    view, mock_page, backend
):
    search = await ready(view, mock_page)
    asked = backend.get_messages.await_count
    assert asked == 3

    for query in ("б", "ба", "бан", "баница"):
        type_query(search, query)

    assert len(search.rows.controls) == 1
    assert type_query(search, "няма го") == []
    assert search.status.value == ("Нищо не е намерено в 6 съобщения от 3 разговора.")
    assert backend.get_messages.await_count == asked


@pytest.mark.asyncio
async def test_what_is_typed_while_it_reads_is_looked_for_after(view, mock_page):
    search = opened(view, mock_page)
    assert search.ring.visible is True
    assert type_query(search, "баница") == []
    assert search.status.value == READING_TEXT

    await search.read()

    assert search.ring.visible is False
    assert len(search.rows.controls) == 1


@pytest.mark.asyncio
async def test_a_long_list_is_cut_and_says_how_many_there_are(view, mock_page):
    search = await ready(view, mock_page)
    said = tuple(SearchedMessage(True, f"ток {n}", START) for n in range(MAX_SHOWN + 7))
    search.conversations = [Conversation(CHAT_1, "Чат 1", False, said, cut=True)]

    assert len(type_query(search, "ток")) == MAX_SHOWN
    assert search.status.value == (
        "Намерени: 57. Показани са най-новите 50. "
        "От най-дългите разговори се търси само в по-новата част."
    )


def test_one_is_counted_as_one():
    assert counted(1, "разговор", "разговора") == "1 разговор"
    assert counted(2, "разговор", "разговора") == "2 разговора"


# --------------------------------------------------------------- what is not read
@pytest.mark.asyncio
async def test_what_cannot_be_read_does_not_stop_the_rest(
    view, mock_page, backend, caplog
):
    read = backend.get_messages.side_effect

    async def one_fails(session_id, **kwargs):
        if session_id == CHAT_2:
            raise APIError(500, "boom")
        return await read(session_id, **kwargs)

    backend.get_messages.side_effect = one_fails
    backend.list_archive.side_effect = APIError(404, "no archive")

    with caplog.at_level(logging.WARNING):
        search = await ready(view, mock_page)

    assert len(type_query(search, "сметка")) == 2
    assert search.status.value == (
        "Намерени: 2. Част от разговорите не можаха да се прочетат."
    )
    assert search.status.color == theme.MUTED
    assert CHAT_2[:17] in caplog.text and CHAT_2 not in caplog.text


@pytest.mark.asyncio
async def test_a_backend_that_is_away_is_told(view, mock_page, backend):
    backend.get_messages.side_effect = httpx.ConnectError("down")
    backend.list_archive.side_effect = httpx.ConnectError("down")

    search = await ready(view, mock_page)

    assert search.status.value == (
        "Разговорите не можаха да се прочетат. "
        "Бекендът не е достъпен. Провери връзката и опитай отново."
    )
    assert search.status.color == theme.PROBLEM


@pytest.mark.asyncio
async def test_what_is_looked_for_stays_out_of_the_log(view, mock_page, caplog):
    with caplog.at_level(logging.DEBUG):
        search = await ready(view, mock_page)
        type_query(search, "баница")[0].on_click(None)

    assert "баница" not in caplog.text


def test_closing_the_dialog_stops_the_reading(view, mock_page):
    search = opened(view, mock_page)

    search.dialog.on_dismiss(None)

    mock_page.run_task.return_value.cancel.assert_called_once_with()


# ---------------------------------------------------------- one that was found
def reader_of(mock_page) -> ft.AlertDialog:
    return mock_page.show_dialog.call_args.args[0]


@pytest.mark.asyncio
async def test_a_click_shows_the_message_among_the_others(view, mock_page):
    search = await ready(view, mock_page)
    type_query(search, "евро")[0].on_click(None)

    reader = reader_of(mock_page)
    before, found = reader.content.controls

    assert reader.title.value == "Чат 1"
    assert before.value.startswith("Мария · ")
    assert before.value.endswith("\nКолко е сметката за ток?")
    assert found.key == ft.ScrollKey(FOUND_KEY), "a plain key is not scrolled to"
    assert text_of(found.content).endswith("\nСметката е 80 евро.")
    assert search.dialog.open is True, "the list is still under it"


@pytest.mark.asyncio
async def test_a_long_conversation_is_shown_around_the_message(view, mock_page):
    search = await ready(view, mock_page)
    said = tuple(SearchedMessage(True, f"номер-{n}.", None) for n in range(200))
    search.conversations = [Conversation(CHAT_1, "Чат 1", False, said)]

    type_query(search, "номер-100.")[0].on_click(None)
    note, before, _found, after = reader_of(mock_page).content.controls

    assert note.value == "Показани са 61 от 200 съобщения, около намереното."
    assert before.value.startswith(f"Мария\nномер-{100 - CONTEXT_MESSAGES}.")
    assert after.value.endswith(f"номер-{100 + CONTEXT_MESSAGES}.")


@pytest.mark.asyncio
async def test_a_chat_of_the_list_can_be_opened_from_there(view, mock_page):
    search = await ready(view, mock_page)
    type_query(search, "баница")[0].on_click(None)
    reader = reader_of(mock_page)
    view._reset_conversation()

    back, open_chat = reader.actions
    assert back.content == "Обратно"
    open_chat.on_click(None)
    task, *args = mock_page.run_task.call_args.args
    await task(*args)

    assert reader.open is False
    assert search.dialog.open is False
    assert view.session_id == CHAT_2
    assert view.session_dropdown.value == CHAT_2


@pytest.mark.asyncio
async def test_an_archived_conversation_has_nothing_to_open(view, mock_page):
    search = await ready(view, mock_page)
    type_query(search, "вода")[0].on_click(None)

    reader = reader_of(mock_page)

    assert reader.title.value == "Чат 9 (архив)"
    assert [action.content for action in reader.actions] == ["Обратно"]
    reader.actions[0].on_click(None)
    assert reader.open is False
    assert search.dialog.open is True


@pytest.mark.parametrize("error", [None, RuntimeError("gone")])
@pytest.mark.asyncio
async def test_the_reader_is_scrolled_to_the_message(view, mock_page, error):
    search = await ready(view, mock_page)
    column = ft.Column()

    with (
        patch("views.search_dialog.READER_SETTLE_DELAY", 0),
        patch.object(ft.Column, "scroll_to", new=AsyncMock(side_effect=error)) as move,
    ):
        await search._scroll_to_found(column)
        move.assert_not_awaited()  # closed before that
        with mounted(ft.Column):
            await search._scroll_to_found(column)

    move.assert_awaited_once_with(scroll_key=FOUND_KEY, duration=0)
