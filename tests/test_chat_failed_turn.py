"""A message that failed, an answer that would be cut: nothing is lost without a word."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from helpers import mounted, real_session

from api.errors import APIError, StreamError
from api.models import Message
from api.stream import TextChunk
from state.settings import Settings, load_settings, save_settings
from views.chat import ChatView
from views.chat_paired import EMPTY_TAIL
from views.chat_turns import ACTIVITY_CHECKING_TEXT, FailedTurn, Stored, stored_part
from views.ui_utils import is_mounted

CHAT_1 = "11111111-1111-1111-1111-111111111111"
CHAT_2 = "22222222-2222-2222-2222-222222222222"
OFFLINE = httpx.ConnectError("refused")


def said(message_id: str | None, role: str, text: str) -> Message:
    return Message(id=message_id, role=role, content=text)


FIRST = [said("q1", "user", "first"), said("a1", "assistant", "one")]


def stream(*events, error=None, started=None, gate=None):
    """A stream of the client: ``events``, then a wait for ``gate``, then ``error``."""

    async def run(**_kwargs):
        for event in events:
            yield event
        if started is not None:
            started.set()
        if gate is not None:
            await gate.wait()
        if error is not None:
            raise error

    return MagicMock(side_effect=lambda **kwargs: run(**kwargs))


@pytest.fixture
def view(mock_page, mock_api_client) -> ChatView:
    save_settings(
        Settings(
            user_id="user-1",
            session_id=CHAT_1,
            chat_sessions=[
                {"id": CHAT_1, "name": "Чат 1"},
                {"id": CHAT_2, "name": "Чат 2"},
            ],
        )
    )
    mock_api_client.list_telegram_sessions = AsyncMock(return_value=[])
    mock_api_client.list_attachments = AsyncMock(return_value=[])
    view = ChatView(mock_page, mock_api_client)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()
    mock_page.run_task.reset_mock()
    return view


def shown(view: ChatView) -> list[tuple[str, str]]:
    return [(m.role, m.text_value) for m in view._messages_on_screen()]


async def send(view: ChatView, text: str) -> None:
    view._set_input(text)
    await view.send_message_click(None)


async def load(view: ChatView, api, history: list[Message]) -> None:
    api.get_messages = AsyncMock(return_value=history)
    await view.load_history()


def backend_has(api, *history: Message) -> None:
    async def get_messages(session_id, limit=None, before=None):
        return list(history)[-limit:] if limit else list(history)

    api.get_messages = AsyncMock(side_effect=get_messages)


# ==================================================== "Опитай отново" after a failure
@pytest.mark.asyncio
async def test_a_message_that_never_arrived_is_sent_again(view, mock_api_client):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(error=OFFLINE)
    mock_api_client.regenerate_chat = stream(TextChunk("a new answer to FIRST"))
    await send(view, "second")
    assert view.input_field.value == "second", "back in the field, as before"

    backend_has(mock_api_client, *FIRST)
    mock_api_client.stream_chat = stream(TextChunk("two"))
    await view.regenerate_last()

    # The regeneration answers the last STORED message: it would have replaced "one".
    mock_api_client.regenerate_chat.assert_not_called()
    mock_api_client.stream_chat.assert_called_once_with(
        session_id=CHAT_1, content="second"
    )
    assert shown(view) == [
        ("user", "first"),
        ("assistant", "one"),
        ("user", "second"),
        ("assistant", "two"),
    ]
    assert view.input_field.value == "", "in the field it would be sent twice"
    assert view._last_assistant_msg.failed_turn is None


@pytest.mark.asyncio
async def test_a_stored_question_without_an_answer_is_answered_not_repeated(
    view, mock_api_client
):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(TextChunk("hal"), error=StreamError("boom"))
    await send(view, "second")

    backend_has(mock_api_client, *FIRST, said("q2", "user", "second"))
    mock_api_client.stream_chat = stream()
    mock_api_client.regenerate_chat = stream(TextChunk("two"))
    await view.regenerate_last()

    mock_api_client.stream_chat.assert_not_called()
    mock_api_client.regenerate_chat.assert_called_once_with(session_id=CHAT_1)
    assert shown(view)[2:] == [("user", "second"), ("assistant", "two")]


@pytest.mark.asyncio
async def test_an_answer_that_was_written_after_all_is_drawn(view, mock_api_client):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(
        TextChunk("tw"), error=httpx.ReadError("the connection was cut")
    )
    mock_api_client.regenerate_chat = stream()
    await send(view, "second")

    backend_has(
        mock_api_client,
        *FIRST,
        said("q2", "user", "second"),
        said("a2", "assistant", "two"),
    )
    mock_api_client.stream_chat = stream()
    await view.regenerate_last()

    mock_api_client.stream_chat.assert_not_called()
    mock_api_client.regenerate_chat.assert_not_called()
    assert shown(view)[2:] == [("user", "second"), ("assistant", "two")]
    assert view._last_assistant_msg.message_id == "a2"


@pytest.mark.asyncio
async def test_an_answer_that_cannot_be_read_leaves_the_button(view, mock_api_client):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(error=OFFLINE)
    await send(view, "second")
    failed = view._last_assistant_msg
    written = [
        *FIRST,
        said("q2", "user", "second"),
        said("a2", "assistant", "two"),
    ]
    mock_api_client.get_messages = AsyncMock(side_effect=[written, OFFLINE])

    with patch("views.chat.show_snackbar") as snackbar:
        await view.regenerate_last()

    snackbar.assert_called_once()
    assert view._last_assistant_msg is failed
    assert failed.regenerate_btn.visible is True


@pytest.mark.asyncio
async def test_the_same_words_answered_earlier_are_not_taken_for_this_message(
    view, mock_api_client
):
    history = [said("q1", "user", "още"), said("a1", "assistant", "one")]
    await load(view, mock_api_client, history)
    mock_api_client.stream_chat = stream(error=OFFLINE)
    mock_api_client.regenerate_chat = stream()
    await send(view, "още")

    backend_has(mock_api_client, *history)
    mock_api_client.stream_chat = stream(TextChunk("two"))
    await view.regenerate_last()

    mock_api_client.regenerate_chat.assert_not_called()
    mock_api_client.stream_chat.assert_called_once()
    assert shown(view)[-1] == ("assistant", "two")


@pytest.mark.asyncio
async def test_a_second_failure_can_be_tried_again(view, mock_api_client):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(error=OFFLINE)
    mock_api_client.regenerate_chat = stream()
    await send(view, "second")
    backend_has(mock_api_client, *FIRST)

    await view.regenerate_last()

    assert shown(view)[2:] == [("user", "second"), ("assistant", "")]
    assert view.input_field.value == "second"
    turn = view._last_assistant_msg.failed_turn
    assert (turn.text, turn.before) == ("second", "a1"), "the known end is not lost"
    mock_api_client.stream_chat = stream(TextChunk("two"))
    await view.regenerate_last()
    assert shown(view)[2:] == [("user", "second"), ("assistant", "two")]
    mock_api_client.regenerate_chat.assert_not_called()


@pytest.mark.asyncio
async def test_without_a_connection_nothing_changes_and_the_button_stays(
    view, mock_api_client, caplog
):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(error=OFFLINE)
    mock_api_client.regenerate_chat = stream()
    await send(view, "second")
    before = shown(view)
    mock_api_client.stream_chat = stream()
    mock_api_client.get_messages = AsyncMock(side_effect=OFFLINE)

    with patch("views.chat_turns.show_snackbar") as snackbar:
        await view.regenerate_last()

    assert "Бекендът не е достъпен" in snackbar.call_args.args[1]
    assert shown(view) == before
    assert view.input_field.value == "second"
    failed = view._last_assistant_msg
    assert failed.regenerate_btn.visible is True
    assert failed.activity_indicator.visible is False
    mock_api_client.stream_chat.assert_not_called()
    mock_api_client.regenerate_chat.assert_not_called()
    assert "could not check whether the message was stored" in caplog.text
    assert "second" not in caplog.text, "what the person writes is not for the log"


@pytest.mark.asyncio
async def test_a_new_text_in_the_field_is_not_touched(view, mock_api_client):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(error=OFFLINE)
    await send(view, "second")
    view._set_input("something else")
    backend_has(mock_api_client, *FIRST)
    mock_api_client.stream_chat = stream(TextChunk("two"))

    await view.regenerate_last()

    assert view.input_field.value == "something else"


@pytest.mark.asyncio
async def test_the_mode_goes_with_the_message_and_the_model_with_the_chat(
    view, mock_api_client
):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(error=OFFLINE)
    view.settings.cloud_modes[CHAT_1] = "cloud"
    view.chat_mode = "library"
    await send(view, "second")
    assert view.chat_mode is None
    # The paid model was the trouble: the person goes back to the one at home.
    view.settings.cloud_modes[CHAT_1] = "home"
    backend_has(mock_api_client, *FIRST)
    mock_api_client.stream_chat = stream(TextChunk("two"))

    await view.regenerate_last()

    mock_api_client.stream_chat.assert_called_once_with(
        session_id=CHAT_1, content="second", mode="library", use_paid=False
    )


@pytest.mark.asyncio
async def test_a_stopped_answer_is_checked_too(view, mock_api_client):
    # Stopped while it waited for its turn: nothing of it is stored.
    await load(view, mock_api_client, FIRST)
    started = asyncio.Event()
    mock_api_client.stream_chat = stream(started=started, gate=asyncio.Event())
    mock_api_client.regenerate_chat = stream()
    sending = asyncio.ensure_future(send(view, "second"))
    await started.wait()
    await view.stop_generation_click(None)
    await sending
    backend_has(mock_api_client, *FIRST)
    mock_api_client.stream_chat = stream(TextChunk("two"))

    await view.regenerate_last()

    mock_api_client.regenerate_chat.assert_not_called()
    assert shown(view)[2:] == [("user", "second"), ("assistant", "two")]


@pytest.mark.asyncio
async def test_a_good_answer_is_regenerated_without_a_question_to_the_backend(
    view, mock_api_client
):
    await load(view, mock_api_client, FIRST)
    mock_api_client.get_messages.reset_mock()
    mock_api_client.regenerate_chat = stream(error=APIError(500, "boom"))

    with patch("views.chat_turns.show_snackbar"):
        await view.regenerate_last()

    mock_api_client.get_messages.assert_not_awaited()
    mock_api_client.regenerate_chat.assert_called_once()


@pytest.mark.parametrize("meanwhile", ["another-chat", "another-message"])
@pytest.mark.asyncio
async def test_what_the_person_did_during_the_check_wins(
    view, mock_api_client, meanwhile
):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(error=OFFLINE)
    mock_api_client.regenerate_chat = stream()
    await send(view, "second")
    failed = view._last_assistant_msg
    asked, answer = asyncio.Event(), asyncio.Event()

    async def get_messages(session_id, limit=None):
        asked.set()
        await answer.wait()
        return FIRST

    mock_api_client.get_messages = AsyncMock(side_effect=get_messages)
    mock_api_client.stream_chat = stream(TextChunk("x"))
    checking = asyncio.ensure_future(view.regenerate_last())
    await asked.wait()
    assert failed.activity_label.value == ACTIVITY_CHECKING_TEXT
    assert failed.regenerate_btn.visible is False
    await view.regenerate_last()  # a second press does nothing
    assert mock_api_client.get_messages.await_count == 1

    if meanwhile == "another-chat":
        view._activate_session(CHAT_2)
    else:
        view._is_streaming = True
    answer.set()
    await checking

    mock_api_client.stream_chat.assert_not_called()
    mock_api_client.regenerate_chat.assert_not_called()
    assert view._checking_turn is False


Q, A = said("q", "user", " да "), said("a", "assistant", "добре")


@pytest.mark.parametrize(
    ("page", "before", "expected"),
    [
        ([], EMPTY_TAIL, Stored.NOTHING),
        ([], None, Stored.NOTHING),
        ([Q], EMPTY_TAIL, Stored.QUESTION),
        ([Q, A], EMPTY_TAIL, Stored.ANSWER),
        ([Q, A], "a", Stored.NOTHING),
        # The conversation ended with the same question, still without an answer.
        ([Q], "q", Stored.NOTHING),
        ([*FIRST, Q, A], "a1", Stored.ANSWER),
        # From Telegram, after the question.
        ([*FIRST, Q, said("t", "user", "друго")], "a1", Stored.ANSWER),
        ([*FIRST, said("t", "user", "друго")], "a1", Stored.NOTHING),
        # The end is not known: an answer may be an old one, a bare question is not.
        ([Q, A], None, Stored.NOTHING),
        ([*FIRST, Q], None, Stored.QUESTION),
        # The known end is further back than the page goes.
        ([Q, A], "long-ago", Stored.NOTHING),
    ],
)
def test_what_the_backend_has_of_a_turn(page, before, expected):
    turn = FailedTurn("да", {}, "", question_row=None, before=before)

    assert stored_part(page, turn) is expected


# ==================================================== another chat during an answer
async def start_answer(view, api) -> asyncio.Future:
    started = asyncio.Event()
    api.stream_chat = stream(TextChunk("half"), started=started, gate=asyncio.Event())
    sending = asyncio.ensure_future(send(view, "a long question"))
    await started.wait()
    return sending


async def open_chat(view: ChatView, session_id: str) -> None:
    view.session_dropdown.value = session_id
    await view.on_session_change(MagicMock(control=view.session_dropdown))


@pytest.mark.parametrize("way", ["dropdown", "new-chat"])
@pytest.mark.asyncio
async def test_an_answer_being_written_is_not_cut_without_a_question(
    view, mock_api_client, way
):
    sending = await start_answer(view, mock_api_client)

    with patch("views.chat.confirm_dialog", AsyncMock(return_value=False)) as ask:
        if way == "dropdown":
            await open_chat(view, CHAT_2)
        else:
            await view.on_new_chat_click(None)

    ask.assert_awaited_once()
    assert view._is_streaming is True, "the answer goes on"
    assert view.session_id == CHAT_1
    assert view.session_dropdown.value == CHAT_1, "the list shows the open chat"
    saved = load_settings()
    assert saved.session_id == CHAT_1
    assert len(saved.chat_sessions) == 2
    assert shown(view)[0] == ("user", "a long question")

    await view.stop_generation_click(None)
    await sending


@pytest.mark.parametrize("way", ["dropdown", "new-chat"])
@pytest.mark.asyncio
async def test_a_yes_stops_the_answer_and_opens_the_chat(view, mock_api_client, way):
    sending = await start_answer(view, mock_api_client)

    with patch("views.chat.confirm_dialog", AsyncMock(return_value=True)):
        if way == "dropdown":
            await open_chat(view, CHAT_2)
            assert view.session_id == CHAT_2
        else:
            await view.on_new_chat_click(None)
            assert view.session_id not in (CHAT_1, CHAT_2)
    await sending

    assert view._is_streaming is False
    assert load_settings().session_id == view.session_id
    assert shown(view) == []


@pytest.mark.asyncio
async def test_a_chat_that_joined_during_the_question_is_not_dropped(
    view, mock_api_client
):
    sending = await start_answer(view, mock_api_client)

    async def yes(*_args, **_kwargs):
        view.settings.chat_sessions.append({"id": "tg-1", "name": "Telegram"})
        return True

    with patch("views.chat.confirm_dialog", side_effect=yes):
        await open_chat(view, CHAT_2)
    await sending

    assert [chat["id"] for chat in load_settings().chat_sessions] == [
        CHAT_1,
        CHAT_2,
        "tg-1",
    ]


@pytest.mark.asyncio
async def test_without_an_answer_the_chat_opens_at_once(view):
    with patch("views.chat.confirm_dialog", AsyncMock()) as ask:
        await open_chat(view, CHAT_2)
        await open_chat(view, CHAT_2)  # the open one: nothing to do either

    ask.assert_not_called()
    assert view.session_id == CHAT_2


@pytest.mark.asyncio
async def test_a_history_that_came_while_the_old_answer_was_closing_is_drawn(
    view, mock_api_client, mock_page
):
    sending = await start_answer(view, mock_api_client)
    view._activate_session(CHAT_2)
    # The old stream is not closed yet when the history of the new chat comes.
    mock_api_client.get_messages = AsyncMock(return_value=FIRST)
    assert view._is_streaming is True
    await view.load_history()
    assert shown(view) == []
    mock_page.run_task.reset_mock()

    await sending

    mock_page.run_task.assert_any_call(view.load_history)


# ==================================================== the connection is back
def jobs(mock_page) -> list[str]:
    return [call.args[0].__name__ for call in mock_page.run_task.call_args_list]


def test_an_empty_screen_reads_its_history_when_the_backend_is_back(view, mock_page):
    view.read_again()

    assert jobs(mock_page) == [
        "load_paired_sessions",
        "_watch_task",
        "load_attachments",
        "load_book",
        "load_project",
        "load_history",
    ]


def test_messages_on_the_screen_are_not_drawn_over(view, mock_page):
    view.add_message("user", "not sent yet", notify=False)

    view.read_again()

    assert "load_history" not in jobs(mock_page)
    assert "load_paired_sessions" in jobs(mock_page)


@pytest.mark.asyncio
async def test_a_history_that_failed_is_drawn_when_the_backend_is_back(
    view, mock_api_client, mock_page
):
    mock_api_client.get_messages = AsyncMock(side_effect=OFFLINE)
    with patch("views.chat.show_snackbar"):
        await view.load_history()
    assert view._retry_row in view.chat_list.controls
    mock_page.run_task.reset_mock()
    mock_api_client.get_messages = AsyncMock(return_value=FIRST)

    view.read_again()

    assert "load_history" in jobs(mock_page), "the line with the button is no message"
    with mounted(ChatView):
        await view.load_history()
    assert shown(view) == [("user", "first"), ("assistant", "one")]


# ============================================ a history drawn over a failed message
@pytest.mark.asyncio
async def test_a_history_read_again_leaves_the_message_that_was_not_sent(
    view, mock_api_client
):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(error=OFFLINE)
    await send(view, "second")
    failed = view._last_assistant_msg
    bill = [said("q2", "user", "bill.pdf"), said("a2", "assistant", "read it")]

    await load(view, mock_api_client, FIRST + bill)

    assert shown(view)[:5] == [
        ("user", "first"),
        ("assistant", "one"),
        ("user", "bill.pdf"),
        ("assistant", "read it"),
        ("user", "second"),
    ]
    assert view._last_assistant_msg is failed
    assert view._last_assistant_row is view.chat_list.controls[-1]
    answers = [m for m in view._messages_on_screen() if m.role == "assistant"]
    offered = [m for m in answers if m.regenerate_btn.visible]
    assert offered == [failed], "one button, under the message that failed"

    # The button sends it: the backend does not have it.
    mock_api_client.stream_chat = stream(TextChunk("two"))
    await view.regenerate_last()

    assert mock_api_client.stream_chat.call_args.kwargs["content"] == "second"
    assert shown(view)[-2:] == [("user", "second"), ("assistant", "two")]


@pytest.mark.asyncio
async def test_a_failed_message_the_backend_has_is_drawn_once(view, mock_api_client):
    await load(view, mock_api_client, FIRST)
    mock_api_client.stream_chat = stream(error=StreamError("cut"))
    await send(view, "second")

    await load(
        view,
        mock_api_client,
        [*FIRST, said("q2", "user", "second"), said("a2", "assistant", "two")],
    )

    assert shown(view)[2:] == [("user", "second"), ("assistant", "two")]


@pytest.mark.asyncio
async def test_flet_itself_takes_the_unsent_message_back_under_the_history(
    mock_api_client,
):
    # The same rows are taken off and put back in one update: a mock page takes all.
    session, connection = real_session()
    for name in ("list_telegram_sessions", "list_attachments"):
        setattr(mock_api_client, name, AsyncMock(return_value=[]))
    mock_api_client.get_messages = AsyncMock(return_value=[])
    mock_api_client.stream_chat = stream(error=OFFLINE)
    view = ChatView(session.page, mock_api_client)
    session.page.add(view)
    await send(view, "second")
    failed = view._last_assistant_msg

    connection.sent.clear()
    await load(view, mock_api_client, FIRST)

    assert connection.sent, "the client was told"
    assert shown(view)[:3] == [
        ("user", "first"),
        ("assistant", "one"),
        ("user", "second"),
    ]
    assert is_mounted(failed)
    # Neither is frozen: both can still be changed.
    failed.set_regenerate_visible(False)
    failed.failed_turn.question_row.visible = False
    session.page.update()
    view.will_unmount()


@pytest.mark.asyncio
async def test_a_failure_that_comes_as_another_chat_opens_stays_in_its_own(
    view, mock_api_client
):
    await load(view, mock_api_client, FIRST)

    async def fails(**_kwargs):
        # The click on the other chat comes first, then the news that this has failed:
        # there is no answer left to stop.
        asyncio.get_running_loop().call_soon(view._activate_session, CHAT_2)
        raise OFFLINE
        yield

    mock_api_client.stream_chat = MagicMock(side_effect=fails)

    await send(view, "second")

    assert view.session_id == CHAT_2
    assert (view.input_field.value or "") == "", "the field is of the other chat"
    assert view._drafts[CHAT_1] == "second"
