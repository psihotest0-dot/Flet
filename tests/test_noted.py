"""The line "📅 Запомних: …" under an answer whose message told an event of the future.

The backend keeps an important event with its day the person told of (P154) and says so
with ``event: noted`` in the stream (only when the request asks with ``noted_events``).
The app shows the line quietly under the answer; the history does not keep it.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from api.client import STREAM_ASKS
from api.stream import Noted, TextChunk, parse_frame
from state.settings import Settings, save_settings
from views.chat import ChatView
from views.chat_message import ChatMessage

CHAT = "11111111-1111-1111-1111-111111111111"
LINE = "📅 Запомних: скенер за синузит — понеделник, 14.12, в 16:00. Ако не е така, кажи „махни го“."


def test_the_client_asks_for_the_frame():
    assert STREAM_ASKS["noted_events"] is True


def test_the_noted_frame_gives_the_line():
    assert parse_frame("noted", '{"noted": "' + LINE + '"}') == [Noted(LINE)]


@pytest.mark.parametrize(
    "data", ["not json", "[]", '{"noted": 5}', '{"noted": "  "}', "{}"]
)
def test_a_noted_frame_this_client_cannot_read_is_skipped(data):
    assert parse_frame("noted", data) == []


def test_the_line_shows_only_under_an_answer():
    answer = ChatMessage("assistant", "Успех утре!")
    assert not answer.noted_label.visible
    answer.set_noted(LINE)
    assert answer.noted_label.visible
    assert answer.noted_label.value == LINE
    assert answer.noted_label.italic

    question = ChatMessage("user", "утре съм на скенер")
    question.set_noted(LINE)
    assert not question.noted_label.visible
    answer = ChatMessage("assistant", "x")
    answer.set_noted("   ")
    assert not answer.noted_label.visible


@pytest.mark.asyncio
async def test_the_stream_shows_the_line_under_the_answer(mock_page, mock_api_client):
    save_settings(
        Settings(
            user_id="user-1",
            session_id=CHAT,
            chat_sessions=[{"id": CHAT, "name": "Чат"}],
        )
    )
    view = ChatView(mock_page, mock_api_client)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()

    async def stream(**_kwargs):
        yield TextChunk("Успех утре!")
        yield Noted(LINE)

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    view.input_field.value = "утре от 16:00 съм на скенер за синузит"
    await view.send_message_click(None)

    answer = view._last_assistant_msg
    assert answer.text_value == "Успех утре!", "the frame is not shown as text"
    assert answer.noted_label.value == LINE
