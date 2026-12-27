from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft
import httpx
import pytest
from helpers import mounted

from api.errors import APIError, StreamError
from api.limits import SUPPORTED_EXTENSIONS
from api.models import IngestedFile, Memory, Message, UploadResult
from api.stream import Sources, TextChunk, Working
from state.chat_sessions import (
    ChatSession,
    normalize_chat_sessions,
    store_chat_sessions,
)
from state.settings import Settings, load_settings, save_settings
from views import theme
from views.chat import (
    HISTORY_PAGE_SIZE,
    HISTORY_REQUEST_LIMIT,
    ChatView,
)
from views.chat_message import ChatMessage
from views.chat_turns import (
    ACTIVITY_THINKING_TEXT,
    ACTIVITY_WORKING_TEXT,
    activity_label,
    status_label,
)
from views.files import (
    BULK_POLL_THRESHOLD,
    FILTER_ALL,
    NO_FILES_TEXT,
    NO_MATCH_TEXT,
    SORT_NAME,
    SORT_SIZE,
    SORT_UPLOADED,
    SORTS,
    FilesView,
    embedding_state,
    size_label,
    uploaded_label,
    visible_files,
)
from views.memory import MemoryView


@pytest.fixture
def chat_view(mock_page, mock_api_client):
    view = ChatView(mock_page, mock_api_client)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()
    return view


# ------------------------------------------------------------------ mount/start
@pytest.mark.asyncio
async def test_chat_view_did_mount(mock_page, mock_api_client):
    view = ChatView(mock_page, mock_api_client)
    view.did_mount()
    # verify task was run
    mock_page.run_task.assert_called_with(view.load_history)


@pytest.mark.asyncio
async def test_memory_view_did_mount(mock_page, mock_api_client):
    view = MemoryView(mock_page, mock_api_client)
    view.did_mount()
    mock_page.run_task.assert_any_call(view.load_memories)
    mock_page.run_task.assert_any_call(view.load_proposals_and_rules)


@pytest.mark.asyncio
async def test_files_view_did_mount(mock_page, mock_api_client):
    view = FilesView(mock_page, mock_api_client)
    view.did_mount()
    mock_page.run_task.assert_any_call(view.initial_load)


@pytest.mark.asyncio
async def test_files_view_polls_only_when_tab_is_active(mock_page, mock_api_client):
    view = FilesView(mock_page, mock_api_client)
    view.did_mount()

    poll_calls = [
        call
        for call in mock_page.run_task.call_args_list
        if call.args and call.args[0] == view.poll_statuses
    ]
    assert poll_calls == []

    view.set_active(True)
    mock_page.run_task.assert_any_call(view.poll_statuses)
    assert view._polling is True

    view.set_active(False)
    assert view._polling is False
    assert view._poll_task is None


# ------------------------------------------------------------------- chat view
@pytest.mark.asyncio
async def test_load_history_batches_updates(chat_view, mock_api_client):
    mock_api_client.get_messages = AsyncMock(
        return_value=[
            Message(role="user" if i % 2 == 0 else "assistant", content=f"msg {i}")
            for i in range(50)
        ]
    )

    with mounted(ChatView):
        await chat_view.load_history()

    assert len(chat_view.chat_list.controls) == 50
    # One update and one scroll for the whole history, not one per message.
    assert chat_view.update.call_count == 1
    # The client has not measured these rows: the scroll has to settle at the end.
    chat_view.scroll_to_bottom.assert_called_once_with(settle=True)


@pytest.mark.asyncio
async def test_load_history_caps_rendered_messages(chat_view, mock_api_client):
    mock_api_client.get_messages = AsyncMock(
        return_value=[
            Message(role="user", content="x") for _ in range(HISTORY_PAGE_SIZE + 20)
        ]
    )

    with mounted(ChatView):
        await chat_view.load_history()

    # The "showing last N messages" hint plus the capped history.
    assert len(chat_view.chat_list.controls) == HISTORY_PAGE_SIZE + 1


@pytest.mark.asyncio
async def test_load_history_ignores_stale_session(chat_view, mock_api_client):
    async def get_messages(session_id, limit=None):
        # The user switched sessions while the request was in flight.
        chat_view.session_id = "another-session"
        return [Message(role="user", content="stale")]

    mock_api_client.get_messages = get_messages

    with mounted(ChatView):
        await chat_view.load_history()

    assert chat_view.chat_list.controls == []


@pytest.mark.asyncio
async def test_load_history_failure_is_logged_and_shown(
    chat_view, mock_api_client, caplog
):
    mock_api_client.get_messages = AsyncMock(side_effect=httpx.ConnectError("refused"))

    with patch("views.chat.show_snackbar") as snackbar, caplog.at_level("ERROR"):
        await chat_view.load_history()

    assert "Failed to load the history of chat" in caplog.text
    snackbar.assert_called_once()
    assert "Историята на чата не се зареди" in snackbar.call_args.args[1]
    assert "Бекендът не е достъпен" in snackbar.call_args.args[1]


def _retry_button(view: ChatView) -> ft.TextButton | None:
    rows = [row for row in view.chat_list.controls if row is view._retry_row]
    return rows[0].controls[1] if rows else None


@pytest.mark.asyncio
async def test_an_empty_chat_whose_history_did_not_come_can_ask_again(
    chat_view, mock_api_client
):
    mock_api_client.get_messages = AsyncMock(side_effect=httpx.ConnectError("refused"))
    with patch("views.chat.show_snackbar"):
        await chat_view.load_history()

    button = _retry_button(chat_view)
    assert button is not None and button.content == "Опитай отново"
    assert chat_view._retry_row.controls[0].value == "Историята на чата не се зареди."
    assert chat_view.empty_state.visible is False, "not 'start a conversation'"

    mock_api_client.get_messages = AsyncMock(
        return_value=[Message(id="m1", role="user", content="здравей")]
    )
    with mounted(ChatView):
        await chat_view.on_retry_history_click(None)

    assert _retry_button(chat_view) is None, "the history took its place"
    assert [m.text_value for m in chat_view._messages_on_screen()] == ["здравей"]


@pytest.mark.asyncio
async def test_a_second_failure_keeps_one_line_and_gives_the_button_back(
    chat_view, mock_api_client
):
    mock_api_client.get_messages = AsyncMock(side_effect=httpx.ConnectError("refused"))
    with patch("views.chat.show_snackbar"):
        await chat_view.load_history()
        await chat_view.on_retry_history_click(None)

    assert len(chat_view.chat_list.controls) == 1
    assert _retry_button(chat_view).disabled is False


@pytest.mark.asyncio
async def test_a_failed_reload_keeps_the_messages_and_adds_no_line(
    chat_view, mock_api_client
):
    chat_view.add_message("user", "вече тук", notify=False)
    mock_api_client.get_messages = AsyncMock(side_effect=httpx.ConnectError("refused"))

    with patch("views.chat.show_snackbar"):
        await chat_view.load_history()

    assert _retry_button(chat_view) is None
    assert [m.text_value for m in chat_view._messages_on_screen()] == ["вече тук"]


def _history_failure(caplog) -> logging.LogRecord:
    (record,) = [
        r for r in caplog.records if "Failed to load the history" in r.getMessage()
    ]
    return record


@pytest.mark.asyncio
async def test_a_failed_connection_is_logged_as_one_line_without_a_traceback(
    chat_view, mock_api_client, caplog
):
    mock_api_client.get_messages = AsyncMock(side_effect=httpx.ConnectError("refused"))

    with patch("views.chat.show_snackbar"), caplog.at_level("ERROR"):
        await chat_view.load_history()

    # With the backend down this would be a traceback in app.log for every try.
    assert not _history_failure(caplog).exc_info


@pytest.mark.asyncio
async def test_a_bug_is_logged_with_its_traceback(chat_view, mock_api_client, caplog):
    mock_api_client.get_messages = AsyncMock(side_effect=AttributeError("no such name"))

    with patch("views.chat.show_snackbar"), caplog.at_level("ERROR"):
        await chat_view.load_history()

    exc_type, _value, traceback = _history_failure(caplog).exc_info
    assert exc_type is AttributeError
    assert traceback is not None


@pytest.mark.asyncio
async def test_load_history_failure_of_a_left_chat_is_not_shown(
    chat_view, mock_api_client
):
    async def get_messages(session_id, limit=None):
        chat_view.session_id = "another-session"
        raise httpx.ConnectError("refused")

    mock_api_client.get_messages = get_messages

    with patch("views.chat.show_snackbar") as snackbar:
        await chat_view.load_history()

    snackbar.assert_not_called()


@pytest.mark.asyncio
async def test_new_chat_warns_when_the_settings_cannot_be_saved(chat_view):
    with (
        patch("views.chat.save_settings", return_value=False),
        patch("views.chat.show_snackbar") as snackbar,
    ):
        await chat_view.on_new_chat_click(None)

    snackbar.assert_called_once()
    assert "Грешка при запазване" in snackbar.call_args.args[1]


@pytest.mark.asyncio
async def test_load_history_requests_one_message_more_than_it_shows(
    chat_view, mock_api_client
):
    with mounted(ChatView):
        await chat_view.load_history()

    # The backend returns only 50 messages unless it is asked for more; the extra
    # one is how the view finds out that older messages exist.
    assert HISTORY_REQUEST_LIMIT == HISTORY_PAGE_SIZE + 1
    mock_api_client.get_messages.assert_awaited_once_with(
        session_id=chat_view.session_id, limit=HISTORY_REQUEST_LIMIT
    )


def history_page(count: int) -> list[Message]:
    """``count`` messages, oldest first, like the backend answers."""
    return [Message(role="user", content=f"m{i}") for i in range(1, count + 1)]


@pytest.mark.asyncio
async def test_load_history_says_when_older_messages_are_hidden(
    chat_view, mock_api_client
):
    mock_api_client.get_messages = AsyncMock(
        return_value=history_page(HISTORY_REQUEST_LIMIT)
    )

    with mounted(ChatView):
        await chat_view.load_history()

    hint, *rows = chat_view.chat_list.controls
    assert isinstance(hint, ft.Text)
    assert str(HISTORY_PAGE_SIZE) in hint.value
    # The newest messages stay; the oldest one - the extra - is dropped.
    shown = [row.controls[0].content.md.value for row in rows]
    assert len(shown) == HISTORY_PAGE_SIZE
    assert shown[0] == "m2"
    assert shown[-1] == f"m{HISTORY_REQUEST_LIMIT}"


@pytest.mark.asyncio
async def test_load_history_has_no_hint_when_everything_fits(
    chat_view, mock_api_client
):
    mock_api_client.get_messages = AsyncMock(
        return_value=history_page(HISTORY_PAGE_SIZE)
    )

    with mounted(ChatView):
        await chat_view.load_history()

    assert len(chat_view.chat_list.controls) == HISTORY_PAGE_SIZE
    assert not any(isinstance(c, ft.Text) for c in chat_view.chat_list.controls)


STORED_SOURCES = [
    {
        "chunk_id": "c1",
        "file_name": "book.pdf",
        "page_number": 3,
        "content_snippet": "Река Дунав е граница.",
        "score": 87.5,
        "score_type": "cosine",
        "source_type": "text",
    }
]


@pytest.mark.asyncio
async def test_load_history_keeps_the_sources_of_stored_answers(
    chat_view, mock_api_client
):
    mock_api_client.get_messages = AsyncMock(
        return_value=[
            Message(role="user", content="question"),
            Message(role="assistant", content="answer", sources=STORED_SOURCES),
        ]
    )

    with mounted(ChatView):
        await chat_view.load_history()

    question, answer = [row.controls[0].content for row in chat_view.chat_list.controls]
    assert question.sources == []
    assert answer.sources == STORED_SOURCES

    # Drawn with the message itself, without an update of its own.
    assert answer.sources_row.visible is True
    chips = [c for c in answer.sources_row.controls if isinstance(c, ft.Chip)]
    assert [chip.label.value for chip in chips] == ["book.pdf"]
    # A message without references keeps its source row hidden.
    assert question.sources_row.visible is False


@pytest.mark.asyncio
async def test_sources_of_a_second_frame_join_the_first_ones(
    chat_view, mock_api_client
):
    # The backend sends the sources of the prompt first, and the passages the model
    # found with a tool while it answered in a second "sources" frame, with only the
    # new ones (the same contract as docs/openapi.yaml, /chat/stream).
    summary = {
        "chunk_id": "s1",
        "file_name": "summary.pdf",
        "content_snippet": "Резюме на книгата.",
        "score": 0.12,
        "score_type": "distance",
        "source_type": "concept",
    }
    passage = {
        "chunk_id": "p1",
        "file_name": "book.pdf",
        "content_snippet": "Откъс от книгата.",
        "score": 0,
        "source_type": "text",
    }

    async def fake_stream(**_kwargs):
        yield Sources([summary])
        yield Sources([passage])
        yield Sources([passage])  # a repeated frame adds nothing
        yield TextChunk("Отговор")

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: fake_stream(**kw))
    chat_view.input_field.value = "какво пише в книгата"

    with mounted(ChatView):
        await chat_view.send_message_click(None)

    answer = chat_view.chat_list.controls[-1].controls[0].content
    assert answer.sources == [summary, passage]
    chips = [c for c in answer.sources_row.controls if isinstance(c, ft.Chip)]
    assert [chip.label.value for chip in chips] == ["summary.pdf", "book.pdf"]


@pytest.mark.asyncio
async def test_streaming_does_not_update_view_per_chunk(chat_view, mock_api_client):
    async def fake_stream(**_kwargs):
        for _ in range(100):
            yield TextChunk("chunk")

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: fake_stream(**kw))
    chat_view.input_field.value = "hi"

    with mounted(ChatView):
        await chat_view.send_message_click(None)

    # One update after adding the two messages, one when the stream ends.
    assert chat_view.update.call_count == 2
    assert chat_view.scroll_to_bottom.call_count == 1


@pytest.mark.parametrize(
    ("silent_for", "expected"),
    [
        (0.0, ACTIVITY_THINKING_TEXT),
        (0.99, ACTIVITY_THINKING_TEXT),
        (1.0, ACTIVITY_WORKING_TEXT),
        (4.9, ACTIVITY_WORKING_TEXT),
        (5.0, f"{ACTIVITY_WORKING_TEXT} 5 s"),
        (61.7, f"{ACTIVITY_WORKING_TEXT} 61 s"),
    ],
)
def test_the_wheel_says_thinking_while_frames_come_and_how_long_it_is_silent_after(
    silent_for, expected
):
    assert activity_label(silent_for) == expected


@pytest.mark.parametrize(
    ("lasted", "expected"),
    [
        (0.0, "Чета част 3 от 8…"),
        (4.9, "Чета част 3 от 8…"),
        (5.0, "Чета част 3 от 8… 5 s"),
        (61.7, "Чета част 3 от 8… 61 s"),
    ],
)
def test_a_status_says_how_long_it_has_lasted_once_it_is_long(lasted, expected):
    assert status_label("Чета част 3 от 8…", lasted) == expected


async def run_stream_with_the_wheel_recorded(
    chat_view, mock_page, mock_api_client, monkeypatch, stream, done
):
    """Send "hi" over ``stream``; what is done to the wheel goes into ``done``, in order."""
    monkeypatch.setattr("views.chat_turns.ACTIVITY_INDICATOR_DELAY", 0.35)
    monkeypatch.setattr("views.chat_turns.ACTIVITY_SECONDS_FROM", 1)
    monkeypatch.setattr(
        ChatMessage,
        "show_activity_indicator",
        lambda self, label: done.append(("show", label)),
    )
    monkeypatch.setattr(
        ChatMessage,
        "hide_activity_indicator",
        lambda self: done.append(("hide", None)),
    )
    mock_page.run_task.side_effect = lambda fn, *args: (
        asyncio.ensure_future(fn(*args))
        if fn.__name__ == "show_activity_after_delay"
        else MagicMock()
    )
    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    chat_view.input_field.value = "hi"

    await chat_view.send_message_click(None)


@pytest.mark.asyncio
async def test_hidden_reasoning_keeps_the_wheel_on_and_says_the_model_is_thinking(
    chat_view, mock_page, mock_api_client, monkeypatch
):
    # Nothing changes on screen while the model reasons, so the wheel is there; and
    # frames keep coming, which is what it says: thinking, not waiting.
    done = []

    async def stream(**_kwargs):
        # Longer than the delay plus one look of the wheel (every 0.25 s).
        for _ in range(16):
            yield Working()
            await asyncio.sleep(0.05)
        yield TextChunk("answer")

    await run_stream_with_the_wheel_recorded(
        chat_view, mock_page, mock_api_client, monkeypatch, stream, done
    )

    shows = [label for what, label in done if what == "show"]
    assert shows, "the reasoning did not bring the wheel"
    assert set(shows) == {ACTIVITY_THINKING_TEXT}
    # The reasoning frames did not take it away: only the answer did.
    assert done.index(("hide", None)) > done.index(("show", ACTIVITY_THINKING_TEXT))
    assert chat_view._is_streaming is False


@pytest.mark.asyncio
async def test_a_stream_that_says_nothing_shows_the_wheel_and_how_long(
    chat_view, mock_page, mock_api_client, monkeypatch
):
    # A tool that takes its time, or a model that has not begun: no frame at all.
    done = []

    async def stream(**_kwargs):
        await asyncio.sleep(1.7)
        yield TextChunk("answer")

    await run_stream_with_the_wheel_recorded(
        chat_view, mock_page, mock_api_client, monkeypatch, stream, done
    )

    shows = [label for what, label in done if what == "show"]
    assert ACTIVITY_THINKING_TEXT not in shows
    assert shows[0].startswith(ACTIVITY_WORKING_TEXT)
    assert any(label.endswith(" s") for label in shows), shows


@pytest.mark.asyncio
async def test_a_change_on_screen_takes_the_wheel_away_and_an_empty_frame_does_not(
    chat_view, mock_page, mock_api_client, monkeypatch
):
    done = []
    after_the_empty_frame = []

    async def stream(**_kwargs):
        await asyncio.sleep(0.6)  # the wheel comes
        yield Working()
        # The generator goes on only after the frame above was handled.
        after_the_empty_frame.extend(done)
        yield Sources([{"file_name": "book.pdf"}])

    await run_stream_with_the_wheel_recorded(
        chat_view, mock_page, mock_api_client, monkeypatch, stream, done
    )

    assert any(what == "show" for what, _label in after_the_empty_frame), (
        "the wheel was not there before the empty frame"
    )
    assert ("hide", None) not in after_the_empty_frame
    # The sources did change what is on screen: they took it away.
    assert ("hide", None) in done[len(after_the_empty_frame) :]


def test_the_wheel_is_a_spinning_ring_that_is_hidden_until_it_is_needed():
    message = ChatMessage("assistant", "")
    ring = message.activity_indicator.controls[0]

    assert message.activity_indicator.visible is False
    assert isinstance(ring, ft.ProgressRing)
    # No value: it spins without claiming to know how far the answer is.
    assert ring.value is None


def test_showing_the_wheel_sets_what_it_says_and_a_new_label_sends_only_the_label():
    message = ChatMessage("assistant", "")

    with patch("views.chat_message.safe_update") as send:
        message.show_activity_indicator("Лили мисли…")
        message.show_activity_indicator("Лили мисли…")
        message.show_activity_indicator("Лили работи… 7 s")

    assert message.activity_indicator.visible is True
    assert message.activity_label.value == "Лили работи… 7 s"
    # Once for the wheel to appear, once for the text that changed; the same text
    # again sends nothing.
    assert [call.args[1] for call in send.call_args_list] == [
        message.activity_indicator,
        message.activity_label,
    ]


def test_hiding_the_wheel_and_an_error_take_it_away():
    message = ChatMessage("assistant", "")
    message.show_activity_indicator("Лили работи…")

    message.hide_activity_indicator()
    assert message.activity_indicator.visible is False

    message.show_activity_indicator("Лили работи…")
    message.finalize_with_error("грешка")
    assert message.activity_indicator.visible is False


@pytest.mark.asyncio
async def test_send_message_is_not_reentrant(chat_view, mock_api_client):
    chat_view._is_streaming = True
    chat_view.input_field.value = "hi"

    with mounted(ChatView):
        await chat_view.send_message_click(None)

    mock_api_client.stream_chat.assert_not_called()


@pytest.mark.asyncio
async def test_send_message_ignores_blank_input(chat_view, mock_api_client):
    chat_view.input_field.value = "   "

    with mounted(ChatView):
        await chat_view.send_message_click(None)

    mock_api_client.stream_chat.assert_not_called()
    assert chat_view._is_streaming is False


@pytest.mark.asyncio
async def test_send_message_resets_state_after_stream_error(chat_view, mock_api_client):
    async def failing_stream(**_kwargs):
        raise RuntimeError("boom")
        yield  # pragma: no cover

    mock_api_client.stream_chat = MagicMock(
        side_effect=lambda **kw: failing_stream(**kw)
    )
    chat_view.input_field.value = "hi"

    with mounted(ChatView):
        await chat_view.send_message_click(None)

    assert chat_view._is_streaming is False
    assert chat_view._stop_generation is False
    assert chat_view.send_btn.visible is True
    assert chat_view.stop_btn.visible is False
    # The failed input is restored so the user can retry.
    assert chat_view.input_field.value == "hi"


# ----------------------------------------------------------------- chat errors
def failing_stream(error, *chunks):
    """A chat/regenerate stream that yields ``chunks`` and then raises ``error``."""

    async def stream(**_kwargs):
        for chunk in chunks:
            yield chunk
        raise error

    return MagicMock(side_effect=lambda **kwargs: stream(**kwargs))


def chat_messages(view: ChatView):
    """The ChatMessage controls of the list, oldest first."""
    return [row.controls[0].content for row in view.chat_list.controls]


def slow_stream(closed: list, started: asyncio.Event):
    """A stream that wrote half an answer and goes on writing for a long time."""

    async def stream(**_kwargs):
        try:
            yield TextChunk("half of an answ")
            started.set()
            await asyncio.sleep(10)
            yield TextChunk("er that was never finished")
        finally:
            closed.append(True)

    return MagicMock(side_effect=lambda **kwargs: stream(**kwargs))


@pytest.mark.asyncio
async def test_stop_cuts_the_answer_and_says_that_it_is_not_kept(
    chat_view, mock_api_client
):
    closed, started = [], asyncio.Event()
    mock_api_client.stream_chat = slow_stream(closed, started)
    chat_view.input_field.value = "hi"

    with mounted(ChatView):
        sending = asyncio.ensure_future(chat_view.send_message_click(None))
        await started.wait()
        await chat_view.stop_generation_click(None)
        await sending

    _question, answer = chat_messages(chat_view)
    # What was written stays on screen ...
    assert answer.md.value == "half of an answ"
    # ... with the truth about it: the backend stores only a whole answer.
    assert answer.stopped_note.visible is True
    assert "не се запазва" in answer.stopped_note.value
    # The stream was closed, which is what tells the backend to stop writing.
    assert closed == [True]
    assert chat_view._stream_task is None
    assert chat_view._is_streaming is False
    assert chat_view._stop_generation is False
    assert chat_view.send_btn.visible is True
    assert chat_view.stop_btn.visible is False
    assert answer.regenerate_btn.visible is True


@pytest.mark.asyncio
async def test_a_finished_answer_has_no_stopped_note(chat_view, mock_api_client):
    async def stream(**_kwargs):
        yield TextChunk("the whole answer")

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    chat_view.input_field.value = "hi"

    await chat_view.send_message_click(None)

    _question, answer = chat_messages(chat_view)
    assert answer.md.value == "the whole answer"
    assert answer.stopped_note.visible is False


@pytest.mark.asyncio
async def test_a_failed_answer_has_no_stopped_note(chat_view, mock_api_client):
    mock_api_client.stream_chat = failing_stream(StreamError("boom"), TextChunk("x"))
    chat_view.input_field.value = "hi"

    await chat_view.send_message_click(None)

    _question, answer = chat_messages(chat_view)
    assert answer.error_text.visible is True
    assert answer.stopped_note.visible is False


@pytest.mark.asyncio
async def test_cancelling_the_handler_is_not_taken_for_stop(chat_view, mock_api_client):
    closed, started = [], asyncio.Event()
    mock_api_client.stream_chat = slow_stream(closed, started)
    chat_view.input_field.value = "hi"

    sending = asyncio.ensure_future(chat_view.send_message_click(None))
    await started.wait()
    sending.cancel()

    # AGENTS.md rule 7: a cancellation goes up, whoever asked for it.
    with pytest.raises(asyncio.CancelledError):
        await sending
    _question, answer = chat_messages(chat_view)
    assert answer.stopped_note.visible is False
    assert closed == [True]
    assert chat_view._stream_task is None
    assert chat_view._is_streaming is False
    assert chat_view.send_btn.visible is True


@pytest.mark.asyncio
async def test_leaving_the_chat_stops_the_answer_that_is_being_read(
    chat_view, mock_api_client
):
    closed, started = [], asyncio.Event()
    mock_api_client.stream_chat = slow_stream(closed, started)
    chat_view.input_field.value = "hi"

    sending = asyncio.ensure_future(chat_view.send_message_click(None))
    await started.wait()
    chat_view.will_unmount()
    await sending

    assert closed == [True]
    assert chat_view._is_streaming is False


@pytest.mark.asyncio
async def test_stream_error_is_shown_as_red_text_not_html(chat_view, mock_api_client):
    mock_api_client.stream_chat = failing_stream(
        StreamError("Failed to generate a response (request_id: 1)"),
        TextChunk("partial"),
    )
    chat_view.input_field.value = "hi"

    await chat_view.send_message_click(None)

    _question, answer = chat_messages(chat_view)
    # The body stays plain Markdown - no HTML tags that would be shown verbatim.
    assert answer.md.value == "partial"
    assert "<" not in answer.md.value
    assert answer.error_text in answer.controls
    assert answer.error_text.visible is True
    assert answer.error_text.value == "Нещо се обърка. Опитай отново."
    assert answer.error_text.color == theme.PROBLEM
    # The backend already stored the user's turn: it is not put back in the input.
    assert chat_view.input_field.value == ""


@pytest.mark.parametrize(
    ("error", "expected", "input_is_restored"),
    [
        (httpx.ConnectError("refused"), "Бекендът не е достъпен", True),
        (httpx.ReadTimeout("slow"), "Бекендът не е достъпен", True),
        (APIError(503, "llm unavailable"), "Грешка в бекенда (HTTP 503)", True),
        (
            APIError(400, "content must be at most 32000 characters"),
            "Заявката е отхвърлена: content must be at most 32000 characters",
            True,
        ),
        (StreamError("boom"), "Нещо се обърка", False),
        (RuntimeError("boom"), "Грешка при получаване на отговора", True),
    ],
    ids=["connect-error", "read-timeout", "5xx", "4xx", "stream-error", "unexpected"],
)
@pytest.mark.asyncio
async def test_chat_tells_the_kinds_of_failure_apart(
    chat_view, mock_api_client, error, expected, input_is_restored
):
    mock_api_client.stream_chat = failing_stream(error)
    chat_view.input_field.value = "hi"

    await chat_view.send_message_click(None)

    answer = chat_messages(chat_view)[-1]
    assert answer.error_text.visible is True
    assert expected in answer.error_text.value
    assert answer.error_text.color == theme.PROBLEM
    assert chat_view.input_field.value == ("hi" if input_is_restored else "")


async def load_answered_chat(view: ChatView, api_client):
    api_client.get_messages = AsyncMock(
        return_value=[
            Message(role="user", content="question"),
            Message(role="assistant", content="old answer"),
        ]
    )
    with mounted(ChatView):
        await view.load_history()


@pytest.mark.asyncio
async def test_regeneration_replaces_the_previous_answer(chat_view, mock_api_client):
    await load_answered_chat(chat_view, mock_api_client)
    question_row, old_row = chat_view.chat_list.controls
    mock_api_client.regenerate_chat = MagicMock(
        side_effect=lambda **kw: _chunks(TextChunk("new answer"))
    )

    await chat_view.regenerate_last()

    assert len(chat_view.chat_list.controls) == 2
    assert chat_view.chat_list.controls[0] is question_row
    new_answer = chat_messages(chat_view)[1]
    assert new_answer.md.value == "new answer"
    assert chat_view.chat_list.controls[1] is not old_row
    assert chat_view._last_assistant_msg is new_answer


async def _chunks(*chunks):
    for chunk in chunks:
        yield chunk


@pytest.mark.parametrize(
    ("error", "chunks", "expected"),
    [
        (APIError(500, "boom"), (), "HTTP 500"),
        (httpx.ConnectError("refused"), (), "Бекендът не е достъпен"),
        # Fails after part of the new answer was already painted.
        (StreamError("boom"), (TextChunk("half of a new answ"),), "Нещо се обърка"),
    ],
    ids=["api-error", "connect-error", "stream-error-after-text"],
)
@pytest.mark.asyncio
async def test_failed_regeneration_puts_the_previous_answer_back(
    chat_view, mock_api_client, error, chunks, expected
):
    await load_answered_chat(chat_view, mock_api_client)
    question_row, old_row = chat_view.chat_list.controls
    old_answer = chat_view._last_assistant_msg
    mock_api_client.regenerate_chat = failing_stream(error, *chunks)

    with patch("views.chat_turns.show_snackbar") as snackbar:
        await chat_view.regenerate_last()

    # The backend keeps the old answer when regeneration fails, so the screen
    # must show it again instead of an empty gap or a half-written reply.
    assert len(chat_view.chat_list.controls) == 2
    assert chat_view.chat_list.controls[0] is question_row
    assert chat_view.chat_list.controls[1] is old_row
    assert chat_view._last_assistant_msg is old_answer
    assert chat_view._last_assistant_row is old_row
    assert old_answer.md.value == "old answer"
    assert old_answer.regenerate_btn.visible is True
    snackbar.assert_called_once()
    assert expected in snackbar.call_args.args[1]
    assert chat_view._is_streaming is False
    assert chat_view.send_btn.visible is True


@pytest.mark.asyncio
async def test_stopped_regeneration_puts_the_previous_answer_back(
    chat_view, mock_api_client
):
    await load_answered_chat(chat_view, mock_api_client)
    question_row, old_row = chat_view.chat_list.controls
    old_answer = chat_view._last_assistant_msg

    async def stream(**_kwargs):
        yield TextChunk("half of a new answ")
        # The user presses "Стоп" while the new answer is being written.
        await chat_view.stop_generation_click(None)
        yield TextChunk("er that was never finished")

    mock_api_client.regenerate_chat = MagicMock(side_effect=lambda **kw: stream(**kw))

    with patch("views.chat_turns.show_snackbar") as snackbar:
        await chat_view.regenerate_last()

    # The backend swaps the stored answer only after a complete new one, so the
    # interrupted attempt leaves the old answer in the history - and on screen.
    assert len(chat_view.chat_list.controls) == 2
    assert chat_view.chat_list.controls[0] is question_row
    assert chat_view.chat_list.controls[1] is old_row
    assert chat_view._last_assistant_msg is old_answer
    assert old_answer.md.value == "old answer"
    assert old_answer.regenerate_btn.visible is True
    # Not an error: the user asked for it, the message only explains the swap.
    snackbar.assert_called_once()
    assert "спряна" in snackbar.call_args.args[1]
    assert snackbar.call_args.kwargs == {"success": True}
    assert chat_view._stop_generation is False
    assert chat_view._is_streaming is False
    assert chat_view.send_btn.visible is True


# ---------------------------------------------------------------- chat sessions
CHAT_1 = "11111111-1111-1111-1111-111111111111"
CHAT_2 = "22222222-2222-2222-2222-222222222222"


def seed_chat_sessions(session_id: str | None = CHAT_1) -> None:
    save_settings(
        Settings(
            user_id="user-1",
            session_id=session_id,
            chat_sessions=[
                {"id": CHAT_1, "name": "Чат 1"},
                {"id": CHAT_2, "name": "Чат 2"},
            ],
        )
    )


def make_chat_view(mock_page, mock_api_client, **kwargs) -> ChatView:
    view = ChatView(mock_page, mock_api_client, **kwargs)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()
    return view


def dropdown_keys(view: ChatView) -> list[str]:
    return [option.key for option in view.session_dropdown.options]


def test_chat_view_opens_the_saved_session(mock_page, mock_api_client):
    seed_chat_sessions(session_id=CHAT_2)

    view = make_chat_view(mock_page, mock_api_client)

    assert view.session_id == CHAT_2
    assert dropdown_keys(view) == [CHAT_1, CHAT_2]
    assert view.session_dropdown.value == CHAT_2
    assert load_settings().session_id == CHAT_2


def test_chat_view_reuses_stored_chat_when_session_id_is_missing(
    mock_page, mock_api_client
):
    # A settings.json without the active id must not mint a brand new session.
    seed_chat_sessions(session_id=None)

    view = make_chat_view(mock_page, mock_api_client)

    assert view.session_id == CHAT_1
    saved = load_settings()
    assert saved.session_id == CHAT_1
    assert saved.chat_sessions == [
        {"id": CHAT_1, "name": "Чат 1"},
        {"id": CHAT_2, "name": "Чат 2"},
    ]


def test_chat_view_keeps_a_session_missing_from_chat_sessions(
    mock_page, mock_api_client
):
    save_settings(
        Settings(
            user_id="user-1",
            session_id="legacy-session",
            chat_sessions=[{"id": CHAT_1, "name": "Чат 1"}],
        )
    )

    view = make_chat_view(mock_page, mock_api_client)

    assert view.session_id == "legacy-session"
    assert "legacy-session" in dropdown_keys(view)
    assert len(load_settings().chat_sessions) == 2


def test_chat_entry_without_an_id_is_rebound_to_the_active_session(
    mock_page, mock_api_client
):
    # A broken write leaves the active chat without an id; it must be kept and
    # rebound to the saved session_id instead of being replaced by a new one.
    save_settings(
        Settings(
            user_id="user-1", session_id="legacy", chat_sessions=[{"name": "Чат 1"}]
        )
    )

    view = make_chat_view(mock_page, mock_api_client)

    assert view.session_id == "legacy"
    assert load_settings().chat_sessions == [{"id": "legacy", "name": "Чат 1"}]


def test_chat_view_reconnects_to_a_hand_edited_settings_file(
    isolated_settings, mock_page, mock_api_client
):
    # The reported bug: a trailing comma made load_settings() discard the file,
    # so main() minted a new user_id and ChatView a new session_id on every run.
    isolated_settings.write_text(
        "{\n"
        '    "base_url": "http://localhost:8080",\n'
        '    "user_id": "123e4567-e89b-12d3-a456-426614174000",\n'
        '    "session_id": "763ebf47-618b-4410-bb08-7cce59fdff02",\n'
        '    "chat_sessions": [\n'
        '        {"id": "763ebf47-618b-4410-bb08-7cce59fdff02", "name": "Чат 1"},\n'
        "    ]\n"
        "}\n",
        encoding="utf-8",
    )

    view = make_chat_view(mock_page, mock_api_client)

    assert view.session_id == "763ebf47-618b-4410-bb08-7cce59fdff02"
    assert dropdown_keys(view) == ["763ebf47-618b-4410-bb08-7cce59fdff02"]
    saved = load_settings()
    assert saved.user_id == "123e4567-e89b-12d3-a456-426614174000"
    assert saved.session_id == "763ebf47-618b-4410-bb08-7cce59fdff02"
    # No backup: the file was repaired, not thrown away.
    assert list(isolated_settings.parent.glob("settings.json.broken.*")) == []


@pytest.mark.asyncio
async def test_chat_selection_and_new_chat_keep_the_stored_user_id(
    mock_page, mock_api_client
):
    seed_chat_sessions(session_id=CHAT_1)
    view = make_chat_view(mock_page, mock_api_client)

    view.session_dropdown.value = CHAT_2
    await view.on_session_change(None)
    await view.on_new_chat_click(None)

    saved = load_settings()
    assert saved.user_id == "user-1"
    assert saved.session_id == view.session_id


def test_normalize_chat_sessions_tolerates_legacy_and_duplicate_entries():
    settings = Settings.model_construct(
        base_url="http://localhost:8080",
        user_id="user-1",
        session_id=CHAT_2,
        chat_sessions=[
            "Чат 1",  # bare name, as written by an early build
            {"id": CHAT_2, "name": ""},
            {"session_id": CHAT_2},  # duplicate id
            "Чат 2",
        ],
    )

    assert normalize_chat_sessions(settings) == [ChatSession(CHAT_2, "Чат 1")]


def test_store_chat_sessions_writes_the_file_form_of_the_chats():
    settings = Settings(user_id="user-1", session_id="old")

    store_chat_sessions(
        settings, [ChatSession(CHAT_1, "Чат 1"), ChatSession(CHAT_2, "Чат 2")], CHAT_2
    )

    assert settings.chat_sessions == [
        {"id": CHAT_1, "name": "Чат 1"},
        {"id": CHAT_2, "name": "Чат 2"},
    ]
    assert settings.session_id == CHAT_2


@pytest.mark.asyncio
async def test_session_change_uses_the_saved_id(mock_page, mock_api_client):
    seed_chat_sessions(session_id=CHAT_1)
    view = make_chat_view(mock_page, mock_api_client)
    mock_page.run_task.reset_mock()

    view.session_dropdown.value = CHAT_2
    await view.on_session_change(None)

    assert view.session_id == CHAT_2
    saved = load_settings()
    assert saved.session_id == CHAT_2
    # Selecting a chat must reuse its id instead of adding a new session.
    assert [chat["id"] for chat in saved.chat_sessions] == [CHAT_1, CHAT_2]
    mock_page.run_task.assert_called_with(view.load_history)


@pytest.mark.asyncio
async def test_session_change_prefers_the_event_value(mock_page, mock_api_client):
    seed_chat_sessions(session_id=CHAT_1)
    view = make_chat_view(mock_page, mock_api_client)

    await view.on_session_change(SimpleNamespace(control=SimpleNamespace(value=CHAT_2)))

    assert view.session_id == CHAT_2
    assert load_settings().session_id == CHAT_2


@pytest.mark.asyncio
async def test_session_change_maps_a_chat_name_to_its_saved_id(
    mock_page, mock_api_client
):
    # Legacy option keyed by the label instead of the session id.
    seed_chat_sessions(session_id=CHAT_1)
    view = make_chat_view(mock_page, mock_api_client)

    view.session_dropdown.value = "Чат 2"
    await view.on_session_change(None)

    assert view.session_id == CHAT_2
    assert view.session_dropdown.value == CHAT_2
    assert load_settings().session_id == CHAT_2
    assert len(load_settings().chat_sessions) == 2


@pytest.mark.asyncio
async def test_session_change_creates_id_only_for_an_unknown_chat(
    mock_page, mock_api_client
):
    seed_chat_sessions(session_id=CHAT_1)
    view = make_chat_view(mock_page, mock_api_client)

    await view.on_session_change(
        SimpleNamespace(control=SimpleNamespace(value="Нов чат"))
    )

    saved = load_settings()
    created = [chat for chat in saved.chat_sessions if chat["name"] == "Нов чат"]
    assert len(created) == 1
    assert created[0]["id"] == view.session_id == saved.session_id
    assert uuid.UUID(view.session_id)
    assert len(saved.chat_sessions) == 3


@pytest.mark.asyncio
async def test_session_change_notifies_the_app_and_same_chat_is_a_noop(
    mock_page, mock_api_client
):
    seed_chat_sessions(session_id=CHAT_1)
    changes: list[str] = []
    view = make_chat_view(mock_page, mock_api_client, on_session_changed=changes.append)
    mock_page.run_task.reset_mock()

    view.session_dropdown.value = CHAT_1  # already open
    await view.on_session_change(None)

    assert changes == []
    mock_page.run_task.assert_not_called()

    view.session_dropdown.value = CHAT_2
    await view.on_session_change(None)

    assert changes == [CHAT_2]
    mock_page.run_task.assert_called_with(view.load_history)


@pytest.mark.asyncio
async def test_new_chat_keeps_the_existing_sessions(mock_page, mock_api_client):
    seed_chat_sessions(session_id=CHAT_1)
    view = make_chat_view(mock_page, mock_api_client)
    mock_page.run_task.reset_mock()

    await view.on_new_chat_click(None)

    saved = load_settings()
    assert [chat["name"] for chat in saved.chat_sessions] == ["Чат 1", "Чат 2", "Чат 3"]
    assert saved.session_id == view.session_id
    assert view.session_id not in (CHAT_1, CHAT_2)
    assert dropdown_keys(view)[-1] == view.session_id
    # A brand new chat has no history to load.
    mock_page.run_task.assert_not_called()


# ----------------------------------------------------------------- files view
def _files_view(mock_page, mock_api_client, files):
    view = FilesView(mock_page, mock_api_client)
    view.files = files
    view.update_list()
    return view


@pytest.mark.asyncio
async def test_poll_updates_only_the_state_of_the_file(mock_page, mock_api_client):
    view = _files_view(
        mock_page,
        mock_api_client,
        [
            IngestedFile(
                id="f1",
                file_name="a.txt",
                status="processing",
                category="general",
                embedding_status="processing",
            )
        ],
    )
    state = view._state_texts["f1"]
    cards_before = view.list_column.controls
    assert state.value == "Обработва се"

    updated = IngestedFile(
        id="f1",
        file_name="a.txt",
        status="completed",
        category="general",
        chunk_count=7,
        has_embeddings=True,
        embedding_status="completed",
    )
    with patch("views.files.safe_update") as safe_update_mock:
        view._apply_status("f1", updated)

    # One small text is sent - the list is not built again.
    safe_update_mock.assert_called_once_with(view, state)
    assert state.value == "Готово · 7 части"
    assert state.color == theme.OK
    assert view.list_column.controls is cards_before
    assert view.files[0].status == "completed"
    assert view.files[0].chunk_count == 7


@pytest.mark.asyncio
async def test_poll_skips_unchanged_cells(mock_page, mock_api_client):
    file = IngestedFile(
        id="f1",
        file_name="a.txt",
        status="completed",
        chunk_count=3,
        has_embeddings=True,
        embedding_status="completed",
    )
    view = _files_view(mock_page, mock_api_client, [file])

    with patch("views.files.safe_update") as safe_update_mock:
        view._apply_status("f1", file.model_copy())

    # Nothing changed, so nothing is re-sent to the client.
    safe_update_mock.assert_not_called()


def _category_event(value):
    return SimpleNamespace(control=SimpleNamespace(value=value))


@pytest.mark.asyncio
async def test_category_change_is_sent_to_the_backend_and_kept(
    mock_page, mock_api_client
):
    file = IngestedFile(
        id="f1", file_name="a.txt", status="completed", category="general"
    )
    view = _files_view(mock_page, mock_api_client, [file])
    mock_api_client.update_file_category = AsyncMock(
        return_value=file.model_copy(
            update={"category": "philosophy", "manual_override": True}
        )
    )
    event = _category_event("philosophy")

    with patch("views.files.show_snackbar") as snackbar:
        await view.create_category_change_handler("f1")(event)

    mock_api_client.update_file_category.assert_awaited_once_with("f1", "philosophy")
    assert view.files[0].category == "philosophy"
    assert view.files[0].manual_override is True
    assert event.control.value == "philosophy"
    assert snackbar.call_args.kwargs.get("success") is True


@pytest.mark.asyncio
async def test_refused_category_change_puts_the_saved_category_back(
    mock_page, mock_api_client
):
    file = IngestedFile(
        id="f1", file_name="a.txt", status="completed", category="general"
    )
    view = _files_view(mock_page, mock_api_client, [file])
    mock_api_client.update_file_category = AsyncMock(
        side_effect=APIError(400, "category must be one of: general")
    )
    event = _category_event("philosophy")

    with (
        patch("views.files.show_snackbar") as snackbar,
        patch("views.files.safe_update") as safe_update_mock,
    ):
        await view.create_category_change_handler("f1")(event)

    # The database was not changed, so the dropdown must not claim it was.
    assert event.control.value == "general"
    assert view.files[0].category == "general"
    safe_update_mock.assert_called_once_with(view, event.control)
    assert "Грешка при обновяване на категорията" in snackbar.call_args.args[1]


def test_the_card_of_a_file_says_whether_it_can_be_searched(mock_page, mock_api_client):
    view = _files_view(
        mock_page,
        mock_api_client,
        [
            IngestedFile(
                id="f1",
                file_name="indexed.pdf",
                status="completed",
                chunk_count=12,
                has_embeddings=True,
                embedding_status="completed",
                category="law",
                file_size=2_500_000,
                created_at=datetime(2026, 11, 14, 12, tzinfo=UTC),
            ),
            IngestedFile(
                id="f2",
                file_name="scan.pdf",
                status="completed",
                chunk_count=0,
                has_embeddings=False,
                embedding_status="empty",
            ),
        ],
    )

    assert view._state_texts["f1"].value == "Готово · 12 части"
    assert view._state_texts["f2"].value == "Няма текст"
    about, category, delete = view._cards["f1"].content.controls
    name, line = about.controls
    assert name.value == "indexed.pdf"
    assert [text.value for text in line.controls] == [
        "Готово · 12 части",
        "2,4 MB · качен на 14.11.2026",
    ]
    assert category.value == "law"
    assert delete.tooltip == "Изтрий"
    # Without a size and a date there is no line about them, and no lonely dot.
    assert view._cards["f2"].content.controls[0].controls[1].controls[1].value == ""


@pytest.mark.parametrize(
    ("file", "expected"),
    [
        (IngestedFile(status="pending"), ("Изчаква", theme.MUTED)),
        (IngestedFile(status="processing"), ("Обработва се", theme.ACCENT)),
        (
            IngestedFile(
                status="completed",
                chunk_count=2,
                has_embeddings=True,
                embedding_status="completed",
            ),
            ("Готово · 2 части", theme.OK),
        ),
        (
            IngestedFile(
                status="completed",
                chunk_count=1,
                has_embeddings=True,
                embedding_status="completed",
            ),
            ("Готово · 1 част", theme.OK),
        ),
        (
            IngestedFile(
                status="completed",
                chunk_count=0,
                has_embeddings=False,
                embedding_status="empty",
            ),
            ("Няма текст", theme.ATTENTION),
        ),
        (IngestedFile(status="failed"), ("Грешка", theme.PROBLEM)),
        # Payload from a backend without embedding metadata: fall back to status.
        (IngestedFile(status="completed"), ("Готово", theme.OK)),
    ],
)
def test_embedding_state_maps_backend_statuses(file, expected):
    label, color, _tooltip = embedding_state(file)
    assert (label, color) == expected


@pytest.mark.asyncio
async def test_failed_upload_shows_the_backend_text(
    mock_page, mock_api_client, tmp_path
):
    picked = tmp_path / "big.pdf"
    picked.write_bytes(b"x")
    mock_api_client.upload_file = AsyncMock(side_effect=APIError(413, "file too large"))
    view = FilesView(mock_page, mock_api_client)

    with (
        patch("views.files.safe_update"),
        patch("views.files.show_snackbar") as snackbar,
    ):
        await view.upload_files(
            [ft.FilePickerFile(id=0, name="big.pdf", size=1, path=str(picked))]
        )

    snackbar.assert_called_once()
    # The backend answers 413 in English; the user reads it in Bulgarian.
    assert "big.pdf: над позволения от бекенда размер" in snackbar.call_args.args[1]


def _picked(tmp_path, *names):
    """Files as the picker reports them: a name and a path on disk."""
    files = []
    for name in names:
        path = tmp_path / name
        path.write_bytes(b"x")
        files.append(
            ft.FilePickerFile(id=len(files), name=name, size=1, path=str(path))
        )
    return files


@pytest.mark.asyncio
async def test_a_file_goes_to_the_client_as_a_path_not_as_bytes(
    mock_page, mock_api_client, tmp_path
):
    mock_api_client.upload_file = AsyncMock(
        return_value=UploadResult(IngestedFile(id="1", file_name="ok.txt"))
    )
    (picked,) = _picked(tmp_path, "ok.txt")
    view = FilesView(mock_page, mock_api_client)

    with (
        patch("views.files.safe_update"),
        patch("views.files.show_snackbar"),
        patch.object(
            Path, "read_bytes", side_effect=AssertionError("read into memory")
        ),
    ):
        await view.upload_files([picked])

    mock_api_client.upload_file.assert_awaited_once_with(Path(picked.path), "ok.txt")


@pytest.mark.asyncio
async def test_a_file_over_the_limit_is_not_sent(mock_page, mock_api_client, tmp_path):
    mock_api_client.upload_file = AsyncMock()
    (picked,) = _picked(tmp_path, "huge.pdf")
    view = FilesView(mock_page, mock_api_client)

    with (
        patch("views.files.safe_update"),
        patch("views.files.show_snackbar") as snackbar,
        patch("views.files.MAX_UPLOAD_BYTES", 0),
    ):
        await view.upload_files([picked])

    mock_api_client.upload_file.assert_not_called()
    assert "huge.pdf: файлът е по-голям от 500 MB" in snackbar.call_args.args[1]


@pytest.mark.asyncio
async def test_the_log_holds_the_kind_of_an_uploaded_file_and_never_its_name(
    mock_page, mock_api_client, tmp_path, caplog
):
    secret = "диагноза-Иван"
    unsupported, refused, huge = _picked(
        tmp_path, f"{secret}.doc", f"{secret}.pdf", f"{secret}.epub"
    )

    async def upload(path, name, *_args):
        # What a file that cannot be opened looks like: the path is in the message.
        raise PermissionError(13, "Permission denied", str(path))

    mock_api_client.upload_file = AsyncMock(side_effect=upload)
    view = FilesView(mock_page, mock_api_client)

    with (
        patch("views.files.safe_update"),
        patch("views.files.show_snackbar") as snackbar,
        patch("views.files.MAX_UPLOAD_BYTES", 0),
        caplog.at_level(logging.WARNING, logger="views.files"),
    ):
        await view.upload_files([unsupported])
        await view.upload_files([huge])
    mock_api_client.upload_file.assert_not_called()
    with (
        patch("views.files.safe_update"),
        patch("views.files.show_snackbar"),
        caplog.at_level(logging.WARNING, logger="views.files"),
    ):
        await view.upload_files([refused])

    assert "Skipped a .doc file: the format is not supported." in caplog.text
    assert "Skipped a .epub file: 1 bytes is over the 500 MB limit." in caplog.text
    assert "Failed to upload a .pdf file: PermissionError (errno 13)" in caplog.text
    assert secret not in caplog.text
    assert str(tmp_path) not in caplog.text
    # The screen is the user's own and names the files.
    assert secret in snackbar.call_args_list[0].args[1]


@pytest.mark.asyncio
async def test_unsupported_file_is_not_uploaded(mock_page, mock_api_client, tmp_path):
    mock_api_client.upload_file = AsyncMock(
        return_value=UploadResult(IngestedFile(id="1", file_name="ok.txt"))
    )
    view = FilesView(mock_page, mock_api_client)

    with (
        patch("views.files.safe_update"),
        patch("views.files.show_snackbar") as snackbar,
    ):
        await view.upload_files(
            _picked(tmp_path, "letter.doc", "slides.pptx", "ok.txt")
        )

    # Only the supported file reaches the backend.
    assert [c.args[1] for c in mock_api_client.upload_file.call_args_list] == ["ok.txt"]
    message = snackbar.call_args.args[1]
    assert "letter.doc: форматът не се поддържа" in message
    assert "slides.pptx: форматът не се поддържа" in message
    assert snackbar.call_args.kwargs.get("success") is False


@pytest.mark.asyncio
async def test_duplicate_upload_is_announced(mock_page, mock_api_client, tmp_path):
    existing = IngestedFile(id="1", file_name="book.pdf", status="completed")

    # Uploads run concurrently, so the answer must depend on the file, not on
    # the order of the calls.
    async def upload(_content, name, *_args):
        return (
            UploadResult(existing, duplicate=True)
            if name == "book.pdf"
            else UploadResult(IngestedFile(id="2", file_name=name))
        )

    mock_api_client.upload_file = AsyncMock(side_effect=upload)
    view = FilesView(mock_page, mock_api_client)

    with (
        patch("views.files.safe_update"),
        patch("views.files.show_snackbar") as snackbar,
    ):
        await view.upload_files(_picked(tmp_path, "book.pdf", "new.txt"))

    snackbar.assert_called_once()
    assert snackbar.call_args.args[1] == "Файлът вече е качен: book.pdf"
    # Not an error: a duplicate is shown as information, not in red.
    assert snackbar.call_args.kwargs.get("success") is True


@pytest.mark.asyncio
async def test_new_file_and_duplicate_are_reported_together_with_errors(
    mock_page, mock_api_client, tmp_path
):
    async def upload(_content, name, *_args):
        if name == "b.pdf":
            raise APIError(413, "file too large")
        return UploadResult(IngestedFile(id="1", file_name=name), duplicate=True)

    mock_api_client.upload_file = AsyncMock(side_effect=upload)
    view = FilesView(mock_page, mock_api_client)

    with (
        patch("views.files.safe_update"),
        patch("views.files.show_snackbar") as snackbar,
    ):
        await view.upload_files(_picked(tmp_path, "a.pdf", "b.pdf"))

    message = snackbar.call_args.args[1]
    assert "Грешка при качване: b.pdf: над позволения от бекенда размер" in message
    assert "Файлът вече е качен: a.pdf" in message
    assert snackbar.call_args.kwargs.get("success") is False


@pytest.mark.asyncio
async def test_a_plain_upload_shows_no_message(mock_page, mock_api_client, tmp_path):
    mock_api_client.upload_file = AsyncMock(
        return_value=UploadResult(IngestedFile(id="1", file_name="a.txt"))
    )
    view = FilesView(mock_page, mock_api_client)

    with (
        patch("views.files.safe_update"),
        patch("views.files.show_snackbar") as snackbar,
    ):
        await view.upload_files(_picked(tmp_path, "a.txt"))

    snackbar.assert_not_called()


@pytest.mark.asyncio
async def test_file_picker_offers_only_supported_extensions(mock_page, mock_api_client):
    view = FilesView(mock_page, mock_api_client)
    # Nothing chosen: the dialog was closed.
    view.file_picker.pick_files = AsyncMock(return_value=[])

    await view.upload_btn.on_click(None)

    mock_api_client.upload_file.assert_not_called()
    kwargs = view.file_picker.pick_files.await_args.kwargs
    assert kwargs["file_type"] == ft.FilePickerFileType.CUSTOM
    assert kwargs["allowed_extensions"] == list(SUPPORTED_EXTENSIONS)
    assert kwargs["allow_multiple"] is True
    for ext in ("pdf", "docx", "epub", "txt", "png"):
        assert ext in kwargs["allowed_extensions"]
    for ext in ("doc", "rtf", "zip"):
        assert ext not in kwargs["allowed_extensions"]


def _library():
    """Four files with every field the filters and sorts look at."""
    return [
        IngestedFile(
            id="a",
            file_name="Марк Аврелий - Към себе си.pdf",
            category="philosophy",
            status="completed",
            embedding_status="completed",
            has_embeddings=True,
            chunk_count=800,
            file_size=2_500_000,
            created_at=datetime(2026, 11, 1, 10, tzinfo=UTC),
        ),
        IngestedFile(
            id="b",
            file_name="питър пан.epub",
            category="literature",
            status="completed",
            embedding_status="completed",
            has_embeddings=True,
            chunk_count=369,
            file_size=300_000,
            created_at=datetime(2026, 11, 14, 7, tzinfo=UTC),
        ),
        IngestedFile(
            id="c",
            file_name="scan.pdf",
            category="general",
            status="completed",
            embedding_status="empty",
            has_embeddings=False,
            chunk_count=0,
            file_size=900,
            created_at=datetime(2026, 11, 5, 9, tzinfo=UTC),
        ),
        # An old payload: no size, no date, no category.
        IngestedFile(id="d", file_name="Notes.TXT", status="processing"),
    ]


def test_visible_files_filters_by_name_category_and_vectors():
    files = _library()
    ids = lambda shown: [f.id for f in shown]  # noqa: E731

    assert ids(visible_files(files, query="ПИТЪР")) == ["b"], "the name, any case"
    assert ids(visible_files(files, query="  notes ")) == ["d"]
    assert ids(visible_files(files, category="philosophy")) == ["a"]
    assert ids(visible_files(files, category="general")) == ["c", "d"], (
        "a file without a category is general"
    )
    assert ids(visible_files(files, state="empty")) == ["c"]
    assert ids(visible_files(files, state="processing")) == ["d"]
    assert ids(visible_files(files, query="pdf", state="completed")) == ["a"]
    assert visible_files(files, query="няма такъв") == []


def test_visible_files_sorts_and_keeps_unknown_values_last():
    files = _library()
    ids = lambda shown: [f.id for f in shown]  # noqa: E731

    # Newest first by default, as the backend sends them; no date goes last.
    assert ids(visible_files(files)) == ["b", "c", "a", "d"]
    assert ids(visible_files(files, sort_column=SORT_UPLOADED, ascending=True)) == [
        "a",
        "c",
        "b",
        "d",
    ]
    assert ids(visible_files(files, sort_column=SORT_SIZE, ascending=False)) == [
        "a",
        "b",
        "c",
        "d",
    ]
    assert ids(visible_files(files, sort_column=SORT_SIZE, ascending=True)) == [
        "c",
        "b",
        "a",
        "d",
    ]
    assert ids(visible_files(files, sort_column=SORT_NAME, ascending=True)) == [
        "d",
        "c",
        "a",
        "b",
    ], "Latin before Cyrillic, without regard to case"


@pytest.mark.parametrize(
    ("size", "label"),
    [(None, ""), (0, "0 B"), (900, "900 B"), (14_000, "14 KB"), (2_500_000, "2,4 MB")],
)
def test_size_label(size, label):
    assert size_label(size) == label


def test_uploaded_label_is_the_local_date():
    stamp = datetime(2026, 11, 14, 7, tzinfo=UTC)
    assert uploaded_label(stamp) == stamp.astimezone().strftime("%d.%m.%Y")
    assert uploaded_label(None) == ""


def test_filters_and_sort_rebuild_the_list_and_the_count(mock_page, mock_api_client):
    view = _files_view(mock_page, mock_api_client, _library())
    assert len(view.list_column.controls) == 4
    assert view.count_text.value == "4 файла"

    view.search_field.value = "pdf"
    view._on_filter_change()
    assert sorted(view._cards) == ["a", "c"]
    assert view.count_text.value == "Показани 2 от 4"

    view.category_filter.value = "philosophy"
    view._on_filter_change()
    assert list(view._cards) == ["a"]

    view.search_field.value = ""
    view.category_filter.value = FILTER_ALL
    view.sort_dropdown.value = "smallest"
    view._on_filter_change()
    assert list(view._cards) == ["c", "b", "a", "d"]
    assert view.list_column.controls == list(view._cards.values())
    assert view.count_text.value == "4 файла"


def test_every_choice_of_the_order_sorts_and_the_first_is_the_order_of_the_backend(
    mock_page, mock_api_client
):
    view = _files_view(mock_page, mock_api_client, _library())
    assert view.sort_dropdown.value == "newest"
    assert [option.key for option in view.sort_dropdown.options] == list(SORTS)

    for key, (_label, column, ascending) in SORTS.items():
        view.sort_dropdown.value = key
        view.sort_dropdown.on_select(None)
        assert list(view._cards) == [
            f.id
            for f in visible_files(_library(), sort_column=column, ascending=ascending)
        ]


def test_an_empty_list_of_files_says_why(mock_page, mock_api_client):
    view = FilesView(mock_page, mock_api_client)
    assert view.empty_hint.visible is False, "nothing is known before the first load"

    view.update_list()
    assert (view.empty_hint.visible, view.empty_hint.value) == (True, NO_FILES_TEXT)

    view.files = _library()
    view.update_list()
    assert view.empty_hint.visible is False

    view.search_field.value = "no such name"
    view._on_filter_change()
    assert (view.empty_hint.visible, view.empty_hint.value) == (True, NO_MATCH_TEXT)

    view.files = view.files[:1]
    view.search_field.value = ""
    view.update_list()
    view.remove_file(view.files[0].id)
    assert (view.empty_hint.visible, view.empty_hint.value) == (True, NO_FILES_TEXT)


def test_a_state_change_under_the_filter_by_state_drops_the_card(
    mock_page, mock_api_client
):
    view = _files_view(mock_page, mock_api_client, _library())
    view.state_filter.value = "processing"
    view._on_filter_change()
    assert list(view._cards) == ["d"]

    view._apply_status(
        "d",
        IngestedFile(
            id="d",
            file_name="Notes.TXT",
            status="completed",
            embedding_status="completed",
            has_embeddings=True,
            chunk_count=3,
        ),
    )
    # The file is no longer processing, so the filtered list no longer shows it.
    assert list(view._cards) == []
    assert view.count_text.value == "Показани 0 от 4"


def test_deleting_a_row_updates_the_count(mock_page, mock_api_client):
    view = _files_view(mock_page, mock_api_client, _library())
    view.remove_file("b")
    assert "b" not in view._cards
    assert view.count_text.value == "3 файла"


def _pending(n):
    return [
        IngestedFile(id=f"p{i}", file_name=f"book{i}.pdf", status="processing")
        for i in range(n)
    ]


async def _one_poll(view):
    """Run poll_statuses for exactly one round."""
    rounds = 0

    async def fake_sleep(_seconds):
        nonlocal rounds
        rounds += 1
        if rounds > 1:
            view._polling = False

    view._polling = True
    with patch("views.files.asyncio.sleep", fake_sleep):
        await view.poll_statuses()


@pytest.mark.asyncio
async def test_many_unfinished_files_are_polled_with_one_list(
    mock_page, mock_api_client
):
    files = _pending(BULK_POLL_THRESHOLD + 1)
    view = _files_view(mock_page, mock_api_client, files)
    done = [f.model_copy(update={"status": "completed"}) for f in files]
    mock_api_client.list_files = AsyncMock(return_value=done[:-1])  # one was deleted
    mock_api_client.get_file_status = AsyncMock()

    await _one_poll(view)

    mock_api_client.list_files.assert_awaited_once()
    mock_api_client.get_file_status.assert_not_called()
    assert [f.status for f in view.files] == ["completed"] * len(done[:-1])
    # The deleted one is not asked about again, and its row is gone.
    assert files[-1].id not in view._cards


@pytest.mark.asyncio
async def test_an_unfinished_file_deleted_elsewhere_stops_being_asked_about(
    mock_page, mock_api_client, caplog
):
    files = _pending(2)
    view = _files_view(mock_page, mock_api_client, files)

    async def status(file_id):
        if file_id == "p1":
            raise APIError(404, "file not found")
        return IngestedFile(id=file_id, file_name="x", status="completed")

    mock_api_client.get_file_status = AsyncMock(side_effect=status)

    with caplog.at_level("WARNING"):
        await _one_poll(view)

    assert [f.id for f in view.files] == ["p0"]
    assert "p1" not in view._cards
    assert not caplog.records, "a file that is gone is not a warning"


@pytest.mark.asyncio
async def test_an_older_list_does_not_overwrite_a_newer_one(mock_page, mock_api_client):
    view = _files_view(mock_page, mock_api_client, [])
    release = asyncio.Event()
    old, new = _pending(1), _pending(2)

    async def slow_old_list():
        await release.wait()
        return old

    mock_api_client.list_files = AsyncMock(side_effect=slow_old_list)
    first = asyncio.create_task(view.initial_load())
    await asyncio.sleep(0)
    # "Обнови" (or the end of an upload) while the first answer is on its way.
    mock_api_client.list_files = AsyncMock(return_value=new)
    await view.initial_load()
    release.set()
    await first

    assert [f.id for f in view.files] == ["p0", "p1"]


@pytest.mark.asyncio
async def test_a_file_moved_out_of_the_filtered_category_leaves_the_table(
    mock_page, mock_api_client
):
    view = _files_view(
        mock_page,
        mock_api_client,
        [IngestedFile(id="f1", file_name="a.pdf", status="completed", category="law")],
    )
    view.category_filter.value = "law"
    view.update_list()
    assert len(view.list_column.controls) == 1
    moved = IngestedFile(
        id="f1", file_name="a.pdf", status="completed", category="history"
    )
    mock_api_client.update_file_category = AsyncMock(return_value=moved)

    await view.create_category_change_handler("f1")(
        SimpleNamespace(control=SimpleNamespace(value="history"))
    )

    assert view.list_column.controls == []
    assert view.count_text.value == "Показани 0 от 1"


@pytest.mark.asyncio
async def test_a_few_unfinished_files_are_polled_one_by_one(mock_page, mock_api_client):
    files = _pending(BULK_POLL_THRESHOLD)
    view = _files_view(mock_page, mock_api_client, files)
    mock_api_client.list_files = AsyncMock()

    async def status(file_id):
        return IngestedFile(id=file_id, file_name="x", status="completed")

    mock_api_client.get_file_status = AsyncMock(side_effect=status)

    await _one_poll(view)

    assert mock_api_client.get_file_status.await_count == BULK_POLL_THRESHOLD
    mock_api_client.list_files.assert_not_called()
    assert all(f.status == "completed" for f in view.files)


@pytest.mark.asyncio
async def test_a_failed_list_poll_keeps_the_rows(mock_page, mock_api_client):
    files = _pending(BULK_POLL_THRESHOLD + 2)
    view = _files_view(mock_page, mock_api_client, files)
    mock_api_client.list_files = AsyncMock(side_effect=APIError(500, "boom"))

    await _one_poll(view)

    assert [f.status for f in view.files] == ["processing"] * len(files)


def test_embedding_state_explains_an_empty_file():
    label, _color, tooltip = embedding_state(
        IngestedFile(
            status="completed",
            chunk_count=0,
            has_embeddings=False,
            embedding_status="empty",
        )
    )
    assert label == "Няма текст"
    assert "няма да бъде намерен" in tooltip


def test_embedding_state_names_the_unread_parts():
    file = IngestedFile(
        status="completed",
        chunk_count=2,
        has_embeddings=True,
        embedding_status="completed",
        unread_parts="страници 12, 45-47",
    )
    label, color, tooltip = embedding_state(file)
    assert (label, color) == ("Готово · 2 части · с непрочетени", theme.ATTENTION)
    assert "страници 12, 45-47" in tooltip

    # While it is read again the parts the last reading left out may not hold.
    again = file.model_copy(update={"embedding_status": "processing"})
    assert "непрочетени" not in embedding_state(again)[0]


# ---------------------------------------------------------------- memory view
@pytest.mark.asyncio
async def test_a_failed_load_that_a_newer_one_replaced_says_nothing(
    mock_page, mock_api_client
):
    # Ф7 д: the filter changed while the first load was out; the first one then failed.
    view = MemoryView(mock_page, mock_api_client)
    first_out = asyncio.Event()
    fail_first = asyncio.Event()
    calls = 0

    async def list_memories(status=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            first_out.set()
            await fail_first.wait()
            raise httpx.ConnectError("refused")
        return [Memory(id="m2", content="нов", status="active")]

    mock_api_client.list_memories = AsyncMock(side_effect=list_memories)

    with patch("views.memory.show_snackbar") as snackbar:
        older = asyncio.ensure_future(view.load_memories())
        await first_out.wait()
        await view.load_memories()
        fail_first.set()
        await older

        snackbar.assert_not_called()
        assert [m.id for m in view.memories] == ["m2"]

        # The newest one failing still says so.
        mock_api_client.list_memories = AsyncMock(
            side_effect=httpx.ConnectError("refused")
        )
        await view.load_memories()
        snackbar.assert_called_once()


def _memory_row(mock_page, mock_api_client, memory):
    view = MemoryView(mock_page, mock_api_client)
    view.memories = [memory]
    view.update_list()
    return view, view.list_column.controls[0]


@pytest.mark.asyncio
async def test_memory_row_edit_does_not_rebuild_table(mock_page, mock_api_client):
    view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="old", status="active")
    )
    rows_before = view.list_column.controls

    with patch("views.memory.safe_update") as safe_update_mock:
        row._edit(None)
        assert row.content_text_container.visible is False
        assert row.content_field_container.visible is True
        assert row.save_btn.visible is True
        assert safe_update_mock.call_count == 1

        row._cancel(None)

    assert row.content_text_container.visible is True
    assert row.content_field.value == "old"
    # The table and its row objects are untouched.
    assert view.list_column.controls is rows_before
    assert view.list_column.controls[0] is row


@pytest.mark.asyncio
async def test_memory_row_save_updates_only_its_cells(mock_page, mock_api_client):
    view, row = _memory_row(
        mock_page,
        mock_api_client,
        Memory(id="m1", content="old", status="active", importance=2),
    )
    updated = Memory(id="m1", content="new", status="active", importance=2)
    mock_api_client.update_memory = AsyncMock(return_value=updated)

    with patch("views.memory.safe_update"):
        row.content_field.value = "new"
        await row._save(None)

    mock_api_client.update_memory.assert_awaited_once_with(
        memory_id="m1", content="new", status="active", importance=2
    )
    assert row.content_text.value == "new"
    assert row.content_text_container.visible is True
    assert view.memories[0] is updated
    assert view.list_column.controls[0] is row


@pytest.mark.asyncio
async def test_memory_row_blank_save_is_a_noop(mock_page, mock_api_client):
    _view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="old", status="active")
    )

    with patch("views.memory.safe_update"):
        row.content_field.value = "   "
        await row._save(None)

    mock_api_client.update_memory.assert_not_called()
    assert row.content_field.value == "old"
    assert row.content_text_container.visible is True


@pytest.mark.asyncio
async def test_memory_row_save_error_keeps_edit_mode(mock_page, mock_api_client):
    view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="old", status="active")
    )
    mock_api_client.update_memory = AsyncMock(side_effect=RuntimeError("boom"))

    with patch("views.memory.safe_update"):
        row._edit(None)
        row.content_field.value = "new"
        await row._save(None)

    # Still in edit mode so the user can retry, and nothing changed locally.
    assert row.content_field_container.visible is True
    assert row.save_btn.disabled is False
    assert row.memory.content == "old"
    assert view.memories[0].content == "old"


@pytest.mark.asyncio
async def test_memory_row_save_error_shows_the_backend_text(mock_page, mock_api_client):
    _view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="old", status="active")
    )
    mock_api_client.update_memory = AsyncMock(
        side_effect=APIError(400, "content must be at most 32000 characters")
    )

    with (
        patch("views.memory.safe_update"),
        patch("views.memory.show_snackbar") as snackbar,
    ):
        row._edit(None)
        row.content_field.value = "new"
        await row._save(None)

    snackbar.assert_called_once()
    assert "content must be at most 32000 characters" in snackbar.call_args.args[1]
    assert "Client error" not in snackbar.call_args.args[1]


@pytest.mark.asyncio
async def test_memory_row_save_over_the_byte_limit_is_not_sent(
    mock_page, mock_api_client
):
    _view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="old", status="active")
    )
    mock_api_client.update_memory = AsyncMock()

    with (
        patch("views.memory.safe_update"),
        patch("views.memory.show_snackbar") as snackbar,
    ):
        row._edit(None)
        # 20000 letters is under "32000 characters", but 40000 bytes in UTF-8.
        row.content_field.value = "я" * 20000
        await row._save(None)

    mock_api_client.update_memory.assert_not_called()
    snackbar.assert_called_once()
    assert "40000" in snackbar.call_args.args[1]
    # Still editing, so the text can be shortened and saved again.
    assert row.content_field_container.visible is True
    assert row._saving is False
    assert row.save_btn.disabled is False


@pytest.mark.asyncio
async def test_memory_row_activate_updates_status_in_place(mock_page, mock_api_client):
    view, row = _memory_row(
        mock_page,
        mock_api_client,
        Memory(id="m1", content="a", status="candidate", importance=3),
    )
    mock_api_client.update_memory = AsyncMock(
        return_value=Memory(id="m1", content="a", status="active", importance=3)
    )

    with patch("views.memory.safe_update"):
        await row._activate(None)

    mock_api_client.update_memory.assert_awaited_once_with(
        memory_id="m1", content="a", status="active", importance=3
    )
    assert row.status_text.value == "активен"
    assert row.status_text.color == theme.MUTED
    assert row.activate_btn.visible is False
    assert view.memories[0].status == "active"


@pytest.mark.asyncio
async def test_memory_row_delete_removes_row(mock_page, mock_api_client):
    view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="a", status="active")
    )
    mock_api_client.delete_memory = AsyncMock(return_value=None)

    with (
        patch("views.memory.safe_update"),
        patch("views.memory.confirm_dialog", new=AsyncMock(return_value=True)),
    ):
        await row._delete(None)

    mock_api_client.delete_memory.assert_awaited_once_with("m1")
    assert view.list_column.controls == []
    assert view.memories == []
    assert view.empty_hint.visible is True


@pytest.mark.asyncio
async def test_memory_row_delete_of_a_memory_that_is_gone_removes_the_row(
    mock_page, mock_api_client
):
    # The backend answers 404 for a memory that does not exist any more.
    view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="a", status="active")
    )
    mock_api_client.delete_memory = AsyncMock(
        side_effect=APIError(404, "memory not found")
    )

    with (
        patch("views.memory.safe_update"),
        patch("views.memory.confirm_dialog", new=AsyncMock(return_value=True)),
    ):
        await row._delete(None)

    assert view.list_column.controls == []
    assert view.memories == []
    mock_page.show_dialog.assert_not_called()  # no error snackbar: nothing went wrong


@pytest.mark.asyncio
async def test_memory_row_delete_error_keeps_row_and_says_so(
    mock_page, mock_api_client
):
    view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="a", status="active")
    )
    mock_api_client.delete_memory = AsyncMock(
        side_effect=APIError(500, "internal server error")
    )

    with (
        patch("views.memory.safe_update"),
        patch("views.memory.confirm_dialog", new=AsyncMock(return_value=True)),
    ):
        await row._delete(None)

    assert view.list_column.controls == [row]
    assert (
        "Грешка при изтриване" in mock_page.show_dialog.call_args.args[0].content.value
    )


@pytest.mark.asyncio
async def test_memory_row_delete_cancelled_keeps_row(mock_page, mock_api_client):
    view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="a", status="active")
    )

    with (
        patch("views.memory.safe_update"),
        patch("views.memory.confirm_dialog", new=AsyncMock(return_value=False)),
    ):
        await row._delete(None)

    mock_api_client.delete_memory.assert_not_called()
    assert view.list_column.controls == [row]


def _files_view_with_one_file(mock_page, mock_api_client) -> FilesView:
    view = FilesView(mock_page, mock_api_client)
    view.files = [IngestedFile(id="f1", file_name="a.pdf", status="completed")]
    view.update_list()
    return view


@pytest.mark.asyncio
async def test_deleting_a_file_that_is_gone_already_removes_its_row(
    mock_page, mock_api_client
):
    # Deleted from another client: the backend answers 404, what the user wanted is true.
    view = _files_view_with_one_file(mock_page, mock_api_client)
    mock_api_client.delete_file = AsyncMock(side_effect=APIError(404, "file not found"))

    with patch("views.files.confirm_dialog", new=AsyncMock(return_value=True)):
        await view.create_delete_handler("f1")(None)

    assert view.files == []
    assert view.list_column.controls == []
    mock_page.show_dialog.assert_not_called()  # no error snackbar


@pytest.mark.asyncio
async def test_a_file_that_could_not_be_deleted_keeps_its_row_and_says_so(
    mock_page, mock_api_client
):
    view = _files_view_with_one_file(mock_page, mock_api_client)
    mock_api_client.delete_file = AsyncMock(side_effect=APIError(500, "db down"))

    with patch("views.files.confirm_dialog", new=AsyncMock(return_value=True)):
        await view.create_delete_handler("f1")(None)

    assert len(view.list_column.controls) == 1
    assert (
        mock_page.show_dialog.call_args.args[0].content.value
        == "Грешка при изтриване на файла: db down"
    )


@pytest.mark.asyncio
async def test_memory_row_ignores_updates_for_detached_view(mock_page, mock_api_client):
    view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="old", status="active")
    )
    # The view was never put on a page (or its session is gone): ``view.page``
    # raises, and an update of a row would raise with it.
    with pytest.raises(RuntimeError):
        _ = view.page

    row._edit(None)  # must not raise

    assert row.content_field_container.visible is True


# ------------------------------------------------------- memory: importance
@pytest.mark.parametrize("stored", [None, 0], ids=["missing", "legacy-zero"])
@pytest.mark.asyncio
async def test_memory_row_save_never_sends_zero_importance(
    mock_page, mock_api_client, stored
):
    # The backend answers 400 to importance 0 (valid: 1-10).
    _view, row = _memory_row(
        mock_page,
        mock_api_client,
        Memory(id="m1", content="old", status="active", importance=stored),
    )
    mock_api_client.update_memory = AsyncMock(
        return_value=Memory(id="m1", content="new", status="active", importance=5)
    )

    with patch("views.memory.safe_update"):
        row.content_field.value = "new"
        await row._save(None)

    mock_api_client.update_memory.assert_awaited_once_with(
        memory_id="m1", content="new", status="active", importance=5
    )


@pytest.mark.asyncio
async def test_memory_row_activate_without_importance_sends_a_valid_one(
    mock_page, mock_api_client
):
    _view, row = _memory_row(
        mock_page, mock_api_client, Memory(id="m1", content="a", status="candidate")
    )
    mock_api_client.update_memory = AsyncMock(
        return_value=Memory(id="m1", content="a", status="active", importance=5)
    )

    with patch("views.memory.safe_update"):
        await row._activate(None)

    mock_api_client.update_memory.assert_awaited_once_with(
        memory_id="m1", content="a", status="active", importance=5
    )


def test_the_card_of_a_memory_shows_its_importance(mock_page, mock_api_client):
    view, row = _memory_row(
        mock_page,
        mock_api_client,
        Memory(id="m1", content="a", status="active", importance=3),
    )

    assert row.importance_text.value == "Важност 3"
    assert [option.key for option in row.importance_dropdown.options] == [
        str(value) for value in range(1, 11)
    ]


@pytest.mark.asyncio
async def test_memory_row_importance_can_be_edited_on_its_own(
    mock_page, mock_api_client
):
    view, row = _memory_row(
        mock_page,
        mock_api_client,
        Memory(id="m1", content="same", status="active", importance=3),
    )
    mock_api_client.update_memory = AsyncMock(
        return_value=Memory(id="m1", content="same", status="active", importance=8)
    )

    with patch("views.memory.safe_update"):
        row._edit(None)
        assert row.importance_dropdown.visible is True
        assert row.importance_text.visible is False
        assert row.importance_dropdown.value == "3"

        row.importance_dropdown.value = "8"
        await row._save(None)

    mock_api_client.update_memory.assert_awaited_once_with(
        memory_id="m1", content="same", status="active", importance=8
    )
    assert row.importance_text.value == "Важност 8"
    assert row.importance_text.visible is True
    assert row.importance_dropdown.visible is False
    assert view.memories[0].importance == 8


@pytest.mark.asyncio
async def test_memory_row_save_without_any_change_is_a_noop(mock_page, mock_api_client):
    _view, row = _memory_row(
        mock_page,
        mock_api_client,
        Memory(id="m1", content="same", status="active", importance=3),
    )

    with patch("views.memory.safe_update"):
        row._edit(None)
        await row._save(None)

    mock_api_client.update_memory.assert_not_called()
    assert row.content_text_container.visible is True


@pytest.mark.asyncio
async def test_memory_row_cancel_restores_the_importance(mock_page, mock_api_client):
    _view, row = _memory_row(
        mock_page,
        mock_api_client,
        Memory(id="m1", content="same", status="active", importance=3),
    )

    with patch("views.memory.safe_update"):
        row._edit(None)
        row.importance_dropdown.value = "9"
        row._cancel(None)

    assert row.importance_dropdown.value == "3"
    assert row.importance_text.value == "Важност 3"


def test_memory_content_tooltip_names_the_fact_key(mock_page, mock_api_client):
    _view, with_key = _memory_row(
        mock_page,
        mock_api_client,
        Memory(id="m1", content="a", metadata={"fact_key": "user.city"}),
    )
    _view, without_key = _memory_row(
        mock_page, mock_api_client, Memory(id="m2", content="b", metadata=None)
    )

    assert with_key.content_text.tooltip == "fact_key: user.city"
    assert not without_key.content_text.tooltip


# ----------------------------------------------------------- memory: new memory
def _memory_view_with_dialog(mock_page, mock_api_client) -> MemoryView:
    view = MemoryView(mock_page, mock_api_client)
    view.on_new_click(None)
    return view


@pytest.mark.asyncio
async def test_new_memory_dialog_creates_an_active_memory_and_reloads(
    mock_page, mock_api_client
):
    view = _memory_view_with_dialog(mock_page, mock_api_client)
    mock_page.show_dialog.assert_called_once_with(view.new_dialog)
    mock_api_client.create_memory = AsyncMock(
        return_value=Memory(id="m9", content="x", status="active", importance=7)
    )
    view.new_content_field.value = "  Предпочитам кратки отговори.  "
    view.new_importance.value = "7"

    with patch("views.memory.show_snackbar") as snackbar:
        await view.on_new_save(None)

    mock_api_client.create_memory.assert_awaited_once_with(
        content="Предпочитам кратки отговори.", status="active", importance=7
    )
    assert view.new_dialog.open is False
    # The table is re-read, so the status filter decides what is shown.
    mock_api_client.list_memories.assert_awaited_once()
    snackbar.assert_called_once()
    assert view._creating is False


def test_new_memory_dialog_starts_empty_with_the_default_importance(
    mock_page, mock_api_client
):
    view = MemoryView(mock_page, mock_api_client)
    view.new_content_field.value = "left over"
    view.new_importance.value = "9"

    view.on_new_click(None)

    assert view.new_content_field.value == ""
    assert view.new_importance.value == "5"


@pytest.mark.asyncio
async def test_new_memory_needs_some_text(mock_page, mock_api_client):
    view = _memory_view_with_dialog(mock_page, mock_api_client)
    view.new_content_field.value = "   "

    await view.on_new_save(None)

    mock_api_client.create_memory.assert_not_called()
    assert view.new_content_field.error
    assert view.new_dialog.open is True


@pytest.mark.parametrize(
    ("text", "is_sent"),
    [
        ("я" * 16000, True),  # 32000 bytes: exactly the limit
        ("a" * 32000, True),
        ("я" * 16000 + "a", False),  # one byte over
        ("я" * 20000, False),  # 20000 letters, but 40000 bytes
        ("a" * 32001, False),
    ],
    ids=[
        "cyrillic-at-limit",
        "latin-at-limit",
        "one-byte-over",
        "cyrillic-over",
        "latin-over",
    ],
)
@pytest.mark.asyncio
async def test_new_memory_is_checked_against_the_backend_byte_limit(
    mock_page, mock_api_client, text, is_sent
):
    view = _memory_view_with_dialog(mock_page, mock_api_client)
    mock_api_client.create_memory = AsyncMock(
        return_value=Memory(id="m9", content="x", status="active", importance=5)
    )
    view.new_content_field.value = text

    with patch("views.memory.show_snackbar"):
        await view.on_new_save(None)

    if is_sent:
        mock_api_client.create_memory.assert_awaited_once()
        assert view.new_dialog.open is False
    else:
        # The dialog says what is wrong instead of sending a doomed request.
        mock_api_client.create_memory.assert_not_called()
        assert view.new_dialog.open is True
        assert "байта" in view.new_content_field.error
        assert str(len(text.encode("utf-8"))) in view.new_content_field.error
    assert view._creating is False
    assert view.new_save_btn.disabled is False


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (APIError(409, '{"id":"m1"}'), "Такъв спомен вече съществува."),
        (
            APIError(400, "content must be at most 32000 characters"),
            "content must be at most 32000 characters",
        ),
        (httpx.ConnectError("refused"), "Бекендът не е достъпен."),
        (RuntimeError("boom"), "Грешка при запазване на спомена."),
    ],
    ids=["duplicate", "rejected", "unreachable", "unexpected"],
)
@pytest.mark.asyncio
async def test_new_memory_failure_keeps_the_dialog_open(
    mock_page, mock_api_client, error, expected
):
    view = _memory_view_with_dialog(mock_page, mock_api_client)
    mock_api_client.create_memory = AsyncMock(side_effect=error)
    view.new_content_field.value = "a fact"

    await view.on_new_save(None)

    assert view.new_content_field.error == expected
    assert view.new_dialog.open is True
    mock_api_client.list_memories.assert_not_called()
    # The user can fix the text and try again.
    assert view._creating is False
    assert view.new_save_btn.disabled is False


# -------------------------------------------------------------------- helpers
def test_safe_update_skips_detached_and_unmounted_controls():
    from views.ui_utils import safe_update

    detached = ft.Container()
    detached.update = MagicMock()
    safe_update(detached)  # no page -> silently ignored
    detached.update.assert_not_called()

    child = ft.Text("x")
    child.update = MagicMock()
    with mounted(ft.Container):
        attached = ft.Container()
        attached.update = MagicMock()

        safe_update(attached, child)  # the child never reached the page
        child.update.assert_not_called()
        attached.update.assert_not_called()

        safe_update(attached)
        attached.update.assert_called_once_with()


@pytest.mark.asyncio
async def test_health_checks_notify_only_on_change(monkeypatch):
    import main as main_module

    results = [True, True, False, False]
    calls = []

    async def probe():
        return results.pop(0)

    async def fake_sleep(_seconds):
        if not results:
            raise asyncio.CancelledError

    monkeypatch.setattr(main_module.asyncio, "sleep", fake_sleep)

    with pytest.raises(asyncio.CancelledError):
        await main_module.run_health_checks(probe, calls.append, interval=0)

    assert calls == [True, False]
