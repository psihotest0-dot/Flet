"""The button "Още от книгата" under the last answer from the books (Ф4, backend P121)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from api.errors import StreamError
from api.models import Message
from api.stream import AwaitsYes, Sources, TextChunk
from state.settings import Settings, save_settings
from views.chat import ChatView
from views.chat_message import MORE_BUTTON, MORE_WORD

CHAT_1 = "11111111-1111-1111-1111-111111111111"
PASSAGE = {
    "chunk_id": "00000000-0000-4000-8000-000000000001",
    "file_name": "справочник.pdf",
    "content_snippet": "Населението на страната е…",
    "score": 0,
    "source_type": "text",
}
SCANNED = {**PASSAGE, "source_type": "ocr"}
MEMORY = {**PASSAGE, "file_name": "", "source_type": "memory"}
CONCEPT = {**PASSAGE, "source_type": "concept"}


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


async def ask(view, mock_api_client, *events, text="какво пише за Франция?", fail=None):
    streaming(mock_api_client, *events, fail=fail)
    view.input_field.value = text
    await view.send_message_click(None)
    return view._last_assistant_msg


async def from_books(view, mock_api_client):
    message = await ask(
        view, mock_api_client, Sources([PASSAGE]), TextChunk("Във Франция живеят…")
    )
    assert message.more_btn.visible
    return message


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [PASSAGE, SCANNED], ids=["text", "ocr"])
async def test_an_answer_from_the_books_gets_the_button(
    mock_page, mock_api_client, source
):
    view = make_view(mock_page, mock_api_client)

    message = await ask(view, mock_api_client, Sources([source]), TextChunk("…"))

    assert message.more_btn.visible
    assert message.more_btn.content == MORE_BUTTON


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "events",
    [
        pytest.param([TextChunk("Здравей!")], id="no sources"),
        pytest.param([Sources([MEMORY]), TextChunk("Помня.")], id="a memory"),
        pytest.param([Sources([CONCEPT]), TextChunk("Понятие.")], id="a concept"),
    ],
)
async def test_an_answer_not_from_the_books_has_no_button(
    mock_page, mock_api_client, events
):
    view = make_view(mock_page, mock_api_client)

    message = await ask(view, mock_api_client, *events)

    assert not message.more_btn.visible


@pytest.mark.asyncio
async def test_the_button_sends_more_and_leaves_the_field_and_the_mode(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    answer = await from_books(view, mock_api_client)
    view.input_field.value = "после ще питам"
    view.choose_mode("web")
    streaming(mock_api_client, Sources([PASSAGE]), TextChunk("Нататък пише…"))

    await answer.more_btn.on_click(None)

    sent = mock_api_client.stream_chat.call_args.kwargs
    assert sent["content"] == MORE_WORD == "още"
    assert "mode" not in sent
    assert view.chat_mode == "web"
    assert view.input_field.value == "после ще питам"
    assert not answer.more_btn.visible, "only the last answer has it"
    assert view._last_assistant_msg.more_btn.visible, "the next part may go on too"


@pytest.mark.asyncio
async def test_a_typed_message_takes_the_button_away(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    answer = await from_books(view, mock_api_client)

    await ask(view, mock_api_client, TextChunk("Здравей!"), text="здрасти")

    assert not answer.more_btn.visible
    assert not view._last_assistant_msg.more_btn.visible


@pytest.mark.asyncio
async def test_the_button_under_an_older_answer_only_goes_away(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    answer = await from_books(view, mock_api_client)
    await ask(view, mock_api_client, TextChunk("Здравей!"), text="здрасти")
    answer.more_btn.visible = True  # a stale screen
    mock_api_client.stream_chat.reset_mock()

    await answer.more_btn.on_click(None)

    mock_api_client.stream_chat.assert_not_called()
    assert not answer.more_btn.visible


@pytest.mark.asyncio
async def test_an_answer_that_waits_for_yes_has_the_yes_buttons_only(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)

    message = await ask(
        view,
        mock_api_client,
        Sources([PASSAGE]),
        TextChunk("В книгите няма. Да потърся ли в интернет?"),
        AwaitsYes(),
    )

    assert message.yes_row.visible
    assert not message.more_btn.visible


@pytest.mark.asyncio
async def test_an_answer_that_failed_has_no_button(mock_page, mock_api_client):
    # The backend did not keep it: "още" would go on from the answer before it.
    view = make_view(mock_page, mock_api_client)

    message = await ask(
        view,
        mock_api_client,
        Sources([PASSAGE]),
        TextChunk("Във Фра"),
        fail=StreamError("моделът не отговаря"),
    )

    assert not message.more_btn.visible


@pytest.mark.asyncio
async def test_a_stopped_answer_has_no_button(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)

    async def stream(**_kwargs):
        yield Sources([PASSAGE])
        yield TextChunk("Във Фра")
        view._stop_generation = True
        yield TextChunk("нция")

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    view.input_field.value = "какво пише за Франция?"
    await view.send_message_click(None)

    assert view._last_assistant_msg.stopped_note.visible
    assert not view._last_assistant_msg.more_btn.visible


@pytest.mark.asyncio
async def test_the_last_answer_of_the_history_from_the_books_has_the_button(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.get_messages = AsyncMock(
        return_value=[
            Message(id="m1", role="user", content="какво пише за Франция?"),
            Message(id="m2", role="assistant", content="…", sources=[PASSAGE]),
            Message(id="m3", role="user", content="а за Испания?"),
            Message(id="m4", role="assistant", content="…", sources=[PASSAGE]),
        ]
    )

    await view.load_history()

    answers = [m for m in view._messages_on_screen() if m.role == "assistant"]
    assert [m.more_btn.visible for m in answers] == [False, True]


@pytest.mark.asyncio
async def test_a_message_from_telegram_moves_the_button_to_the_last_answer(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    answer = await from_books(view, mock_api_client)

    view._append_new(
        [
            Message(id="m8", role="user", content="здрасти"),
            Message(id="m9", role="assistant", content="Здравей!"),
        ]
    )

    assert not answer.more_btn.visible
    assert not view._last_assistant_msg.more_btn.visible


@pytest.mark.asyncio
async def test_a_failed_regeneration_gives_the_kept_answer_its_button_back(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    answer = await from_books(view, mock_api_client)
    streaming(mock_api_client, fail=StreamError("моделът не отговаря"))

    await view.regenerate_last()

    assert view._last_assistant_msg is answer
    assert answer.more_btn.visible
