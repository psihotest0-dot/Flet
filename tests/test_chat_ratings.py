"""👍/👎 over an answer (P167): data for the tone adapter (backend P162)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import flet as ft
import pytest

from api.errors import APIError
from api.models import Message
from api.stream import TextChunk
from state.settings import Settings, save_settings
from views.chat import ChatView
from views.chat_message import (
    RATING_BACK_TIP,
    RATING_FAILED_TEXT,
    RATING_GONE_TEXT,
    ChatMessage,
)

CHAT_1 = "11111111-1111-1111-1111-111111111111"
ANSWER_ID = "6f1c2a52-0000-4000-8000-0000000000aa"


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
    view.scroll_to_bottom = MagicMock()
    return view


def streaming(mock_api_client, *events, fail: Exception | None = None):
    async def stream(**_kwargs):
        for event in events:
            yield event
        if fail is not None:
            raise fail

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    mock_api_client.regenerate_chat = MagicMock(side_effect=lambda **kw: stream(**kw))


def stored(*pairs: tuple[str, str, str]) -> list[Message]:
    """The newest messages as ``GET /messages`` gives them: (id, role, content)."""
    return [Message(id=i, role=r, content=c, session_id=CHAT_1) for i, r, c in pairs]


async def send(view, mock_api_client, text="здравей", *events, fail=None):
    streaming(
        mock_api_client, *(events or (TextChunk("Здравей и на теб!"),)), fail=fail
    )
    view.input_field.value = text
    await view.send_message_click(None)
    return view._last_assistant_msg


def answer(api_client, message_id=ANSWER_ID, rating=None, page=None) -> ChatMessage:
    return ChatMessage(
        role="assistant",
        text="отговор",
        page=page,
        api_client=api_client,
        message_id=message_id,
        rating=rating,
    )


@pytest.mark.asyncio
async def test_a_new_answer_gets_its_id_and_the_thumbs(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.get_messages = AsyncMock(
        return_value=stored(
            ("q-1", "user", "здравей"), (ANSWER_ID, "assistant", "Здравей и на теб!")
        )
    )

    message = await send(view, mock_api_client)

    assert message.message_id == ANSWER_ID
    assert message.thumb_up_btn.visible and message.thumb_down_btn.visible
    mock_api_client.get_messages.assert_awaited_with(CHAT_1, limit=2)


@pytest.mark.asyncio
async def test_the_thumbs_stay_off_when_the_newest_answer_is_not_this_turns(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    # A turn from Telegram came between: the question before the newest answer is another.
    mock_api_client.get_messages = AsyncMock(
        return_value=stored(
            ("q-9", "user", "от телеграм"), ("a-9", "assistant", "друго")
        )
    )

    message = await send(view, mock_api_client)

    assert message.message_id is None
    assert not message.thumb_up_btn.visible


@pytest.mark.asyncio
async def test_a_failed_or_stopped_answer_is_not_rated(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.get_messages = AsyncMock(
        return_value=stored(("q-1", "user", "здравей"), (ANSWER_ID, "assistant", "x"))
    )

    message = await send(
        view,
        mock_api_client,
        "здравей",
        TextChunk("наполо"),
        fail=APIError(500, "boom"),
    )

    assert message.message_id is None
    assert not message.thumb_up_btn.visible


@pytest.mark.asyncio
async def test_a_regenerated_answer_gets_the_new_id(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.get_messages = AsyncMock(
        return_value=stored(("q-1", "user", "здравей"), (ANSWER_ID, "assistant", "a"))
    )
    await send(view, mock_api_client)
    mock_api_client.get_messages = AsyncMock(
        return_value=stored(("q-1", "user", "здравей"), ("new-id", "assistant", "b"))
    )
    streaming(mock_api_client, TextChunk("нов отговор"))

    await view.regenerate_last()

    assert view._last_assistant_msg.message_id == "new-id"
    assert view._last_assistant_msg.rating == 0


@pytest.mark.asyncio
async def test_a_press_keeps_the_rating_and_the_chosen_one_again_takes_it_back(
    mock_page,
):
    client = MagicMock()
    client.rate_answer = AsyncMock()
    message = answer(client, page=mock_page)

    await message.rate(1)
    assert message.rating == 1
    assert message.thumb_up_btn.icon == ft.Icons.THUMB_UP
    assert message.thumb_up_btn.tooltip == RATING_BACK_TIP
    assert message.thumb_down_btn.icon == ft.Icons.THUMB_DOWN_OUTLINED

    await message.rate(-1)
    assert message.rating == -1
    await message.rate(-1)
    assert message.rating == 0
    assert message.thumb_down_btn.icon == ft.Icons.THUMB_DOWN_OUTLINED

    assert [c.args for c in client.rate_answer.await_args_list] == [
        (ANSWER_ID, 1),
        (ANSWER_ID, -1),
        (ANSWER_ID, 0),
    ]


def test_an_answer_from_the_history_shows_its_rating():
    message = answer(MagicMock(), rating=-1)

    assert message.thumb_down_btn.visible
    assert message.thumb_down_btn.icon == ft.Icons.THUMB_DOWN
    assert message.thumb_up_btn.icon == ft.Icons.THUMB_UP_OUTLINED


def test_no_thumbs_without_an_id_or_on_the_persons_message():
    assert not answer(MagicMock(), message_id=None).thumb_up_btn.visible
    user = ChatMessage(
        role="user", text="въпрос", api_client=MagicMock(), message_id="x"
    )
    assert not hasattr(user, "thumb_up_btn")


@pytest.mark.asyncio
async def test_an_answer_that_is_gone_loses_its_thumbs(mock_page, monkeypatch):
    shown = []
    monkeypatch.setattr(
        "views.chat_message.show_snackbar", lambda _page, text: shown.append(text)
    )
    client = MagicMock()
    client.rate_answer = AsyncMock(side_effect=APIError(404, "answer not found"))
    message = answer(client, page=mock_page)

    await message.rate(1)

    assert message.rating == 0
    assert not message.thumb_up_btn.visible
    assert shown == [RATING_GONE_TEXT]


@pytest.mark.asyncio
async def test_a_failed_rating_is_said_and_nothing_changes(mock_page, monkeypatch):
    shown = []
    monkeypatch.setattr(
        "views.chat_message.show_snackbar", lambda _page, text: shown.append(text)
    )
    client = MagicMock()
    client.rate_answer = AsyncMock(side_effect=APIError(500, "boom"))
    message = answer(client, rating=1, page=mock_page)

    await message.rate(-1)

    assert message.rating == 1
    assert message.thumb_up_btn.visible
    assert shown and shown[0].startswith(RATING_FAILED_TEXT)


@pytest.mark.asyncio
async def test_the_history_draws_the_ids_and_ratings(mock_page, mock_api_client):
    mock_api_client.get_messages = AsyncMock(
        return_value=[
            Message(id="q-1", role="user", content="въпрос", session_id=CHAT_1),
            Message(
                id=ANSWER_ID,
                role="assistant",
                content="отговор",
                session_id=CHAT_1,
                rating=1,
            ),
        ]
    )
    view = make_view(mock_page, mock_api_client)

    await view.load_history()

    last = view._last_assistant_msg
    assert last.message_id == ANSWER_ID
    assert last.rating == 1
    assert last.thumb_up_btn.icon == ft.Icons.THUMB_UP
