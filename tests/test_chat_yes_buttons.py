"""The buttons "Да" / "Не" under an answer that waits for one of them (Ф1, backend P137)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from api.errors import StreamError
from api.models import Message
from api.stream import AwaitsYes, TextChunk
from state.settings import Settings, save_settings
from views.chat import ChatView
from views.chat_message import NO_WORD, YES_WORD

CHAT_1 = "11111111-1111-1111-1111-111111111111"
QUESTION = "Да запиша ли напомнянето за 12.12 в 10:00?"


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
    """``stream_chat`` and ``regenerate_chat`` write ``events``, then raise ``fail``."""

    async def stream(**_kwargs):
        for event in events:
            yield event
        if fail is not None:
            raise fail

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    mock_api_client.regenerate_chat = MagicMock(side_effect=lambda **kw: stream(**kw))


async def ask(view: ChatView, mock_api_client, *events, text="напомни ми", fail=None):
    streaming(mock_api_client, *events, fail=fail)
    view.input_field.value = text
    await view.send_message_click(None)
    return view._last_assistant_msg


async def a_question(view: ChatView, mock_api_client):
    """An answer that waits for "да" - the buttons are under it."""
    message = await ask(view, mock_api_client, TextChunk(QUESTION), AwaitsYes())
    assert message.awaits_yes
    return message


@pytest.mark.asyncio
async def test_an_answer_that_waits_for_yes_gets_the_two_buttons(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)

    message = await a_question(view, mock_api_client)

    assert message.yes_row.visible
    assert [b.content for b in message.yes_row.controls] == ["Да", "Не"]
    assert mock_api_client.stream_chat.call_args.kwargs["content"] == "напомни ми"


@pytest.mark.asyncio
async def test_an_answer_without_the_frame_has_no_buttons(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)

    message = await ask(view, mock_api_client, TextChunk(QUESTION))

    assert not message.yes_row.visible


@pytest.mark.asyncio
async def test_an_answer_that_failed_after_the_frame_has_no_buttons(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)

    message = await ask(
        view,
        mock_api_client,
        TextChunk(QUESTION),
        AwaitsYes(),
        fail=StreamError("моделът не отговаря"),
    )

    assert not message.yes_row.visible


@pytest.mark.asyncio
async def test_an_answer_stopped_after_the_frame_has_no_buttons(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)

    async def stream(**_kwargs):
        yield TextChunk(QUESTION)
        yield AwaitsYes()
        view._stop_generation = True  # "Спри" before the end: nothing is stored
        yield TextChunk("…")

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    view.input_field.value = "напомни ми"
    await view.send_message_click(None)

    assert not view._last_assistant_msg.yes_row.visible


@pytest.mark.asyncio
@pytest.mark.parametrize(("button", "word"), [(0, YES_WORD), (1, NO_WORD)])
async def test_a_button_sends_exactly_its_word_and_goes_away(
    mock_page, mock_api_client, button, word
):
    view = make_view(mock_page, mock_api_client)
    question = await a_question(view, mock_api_client)
    # What the person had begun to write, and the mode for that message.
    view.input_field.value = "после ще питам"
    view.choose_mode("books")
    streaming(mock_api_client, TextChunk("Записах го."))

    await question.yes_row.controls[button].on_click(None)

    sent = mock_api_client.stream_chat.call_args.kwargs
    assert sent["content"] == word
    assert "mode" not in sent, "a button is an answer, not the message of the mode"
    assert view.chat_mode == "books", "the mode waits for the next message"
    assert view.input_field.value == "после ще питам"
    assert not question.yes_row.visible
    assert view._last_assistant_msg is not question
    assert view._last_assistant_msg.text_value == "Записах го."


@pytest.mark.asyncio
async def test_a_typed_message_takes_the_buttons_away(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    question = await a_question(view, mock_api_client)

    await ask(view, mock_api_client, TextChunk("Добре."), text="по-добре в 11")

    assert not question.yes_row.visible
    assert mock_api_client.stream_chat.call_args.kwargs["content"] == "по-добре в 11"


@pytest.mark.asyncio
async def test_a_button_under_an_older_answer_only_goes_away(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    question = await a_question(view, mock_api_client)
    await ask(view, mock_api_client, TextChunk("Добре."), text="по-добре в 11")
    # Drawn again by a stale screen, say: its question is over.
    question.yes_row.visible = True
    mock_api_client.stream_chat.reset_mock()

    await question.yes_row.controls[0].on_click(None)

    mock_api_client.stream_chat.assert_not_called()
    assert not question.yes_row.visible


@pytest.mark.asyncio
async def test_a_button_while_an_answer_is_written_does_nothing(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    question = await a_question(view, mock_api_client)
    view._is_streaming = True
    mock_api_client.stream_chat.reset_mock()

    await question.yes_row.controls[0].on_click(None)

    mock_api_client.stream_chat.assert_not_called()
    assert question.yes_row.visible, "the question still waits"


@pytest.mark.asyncio
async def test_a_message_from_telegram_takes_the_buttons_away(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    question = await a_question(view, mock_api_client)

    view._append_new(
        [
            Message(id="m8", role="user", content="да"),
            Message(id="m9", role="assistant", content="Записах го."),
        ]
    )

    assert not question.yes_row.visible


@pytest.mark.asyncio
async def test_a_regenerated_answer_says_for_itself_whether_it_waits(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    question = await a_question(view, mock_api_client)
    streaming(mock_api_client, TextChunk("Друг отговор, без въпрос."))

    await view.regenerate_last()

    assert view._last_assistant_msg is not question
    assert not view._last_assistant_msg.yes_row.visible

    streaming(mock_api_client, TextChunk(QUESTION), AwaitsYes())
    await view.regenerate_last()

    assert view._last_assistant_msg.yes_row.visible


@pytest.mark.asyncio
async def test_a_failed_regeneration_gives_the_kept_answer_its_buttons_back(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    question = await a_question(view, mock_api_client)
    streaming(mock_api_client, fail=StreamError("моделът не отговаря"))

    await view.regenerate_last()

    assert view._last_assistant_msg is question
    assert question.yes_row.visible


@pytest.mark.asyncio
async def test_an_answer_read_from_the_history_has_no_buttons(
    mock_page, mock_api_client
):
    # The history keeps no flag: the buttons come only with the stream.
    view = make_view(mock_page, mock_api_client)
    mock_api_client.get_messages = MagicMock()

    async def history(**_kwargs):
        return [
            Message(id="m1", role="user", content="напомни ми"),
            Message(id="m2", role="assistant", content=QUESTION),
        ]

    mock_api_client.get_messages.side_effect = history
    await view.load_history()

    assert view._last_assistant_msg.text_value == QUESTION
    assert not view._last_assistant_msg.yes_row.visible
