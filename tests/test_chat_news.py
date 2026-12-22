"""New messages in all the chats: drawn in the open one, marked in the others."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from helpers import mounted, real_session

from api.models import Message
from api.stream import TextChunk
from state.seen import Seen, load_seen, save_seen
from state.settings import Settings, save_settings
from views.chat import ChatView
from views.chat_drafts import DRAFT_ICON
from views.chat_news import (
    NEWS_BAR_CHATS,
    NEWS_ICON,
    NEWS_INTERVAL,
    NEWS_MAX_INTERVAL,
    NEWS_PAGE_SIZE,
    arrivals,
)

CHAT_1 = "11111111-1111-1111-1111-111111111111"
CHAT_2 = "22222222-2222-2222-2222-222222222222"
TG = "tg-1607252727"
START = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
CHATS = ((CHAT_1, "Чат 1"), (CHAT_2, "Сметки"), (TG, "Telegram"))


class Backend:
    """The messages of the backend, and the two ways to ask for them."""

    def __init__(self, api):
        self.messages: list[Message] = []
        api.get_recent_messages = AsyncMock(side_effect=self.recent)
        api.get_messages = AsyncMock(side_effect=self.of_chat)

    def write(self, session_id: str, role: str, content: str) -> Message:
        number = len(self.messages) + 1
        message = Message(
            id=f"m{number}",
            session_id=session_id,
            role=role,
            content=content,
            created_at=START + timedelta(minutes=number),
        )
        self.messages.append(message)
        return message

    async def recent(self, limit):
        return self.messages[-limit:]

    async def of_chat(self, session_id, limit=None, before=None):
        own = [m for m in self.messages if m.session_id == session_id]
        return own[-limit:] if limit else own


@pytest.fixture
def backend(mock_api_client):
    backend = Backend(mock_api_client)
    backend.write(CHAT_1, "user", "здравей")
    backend.write(CHAT_1, "assistant", "здравей и на теб")
    return backend


@pytest.fixture
def make_view(mock_page, mock_api_client, backend):
    def make(session_id: str = CHAT_1, chats=CHATS) -> ChatView:
        save_settings(
            Settings(
                user_id="user-1",
                session_id=session_id,
                chat_sessions=[{"id": id_, "name": name} for id_, name in chats],
            )
        )
        view = ChatView(
            mock_page, mock_api_client, on_unread=MagicMock(), on_message=MagicMock()
        )
        view.update = MagicMock()
        view.scroll_to_bottom = MagicMock()
        return view

    return make


@pytest.fixture
def view(make_view):
    """A view whose last look saw all there is."""
    save_seen(Seen(until=START + timedelta(minutes=2)))
    return make_view()


async def tick(view: ChatView) -> None:
    """One round of the watch."""
    with mounted(ChatView):
        await view.look_for_news()
        await view._draw_news()


def texts(view: ChatView) -> list[str]:
    return [message.md.value for message in view._messages_on_screen()]


def with_retry(view: ChatView) -> list[str]:
    """The messages that offer "Опитай отново"."""
    return [
        message.md.value
        for message in view._messages_on_screen()
        if message.role != "user" and message.regenerate_btn.visible
    ]


def buttons(view: ChatView) -> list[str]:
    assert view.news_bar.visible is bool(view.news_bar.controls)
    return [button.content for button in view.news_bar.controls]


def marked(view: ChatView) -> list[str]:
    options = view.session_dropdown.options
    assert {o.leading_icon for o in options} <= {None, NEWS_ICON}
    return [o.key for o in options if o.leading_icon]


# ================================================================== what is counted
def message(session_id, role, minute) -> Message:
    at = None if minute is None else START + timedelta(minutes=minute)
    return Message(session_id=session_id, role=role, created_at=at)


@pytest.mark.parametrize(
    ("page", "came"),
    [
        ([], {}),
        ([message(CHAT_1, "assistant", 0)], {}),
        ([message(CHAT_1, "assistant", 1)], {CHAT_1: 1}),
        ([message(CHAT_1, "assistant", None)], {}),
        ([message(CHAT_1, "user", 1), message(CHAT_1, "system", 2)], {}),
        # An answer in a chat of the app is news to whoever went to another tab.
        ([message(CHAT_1, "user", 1), message(CHAT_1, "assistant", 2)], {CHAT_1: 1}),
        # In Telegram the answer was read where the question was asked ...
        ([message(TG, "user", 1), message(TG, "assistant", 2)], {}),
        ([message(TG, "user", 0), message(TG, "assistant", 2)], {}),
        # ... and a reminder after it was not asked for.
        (
            [
                message(TG, "user", 1),
                message(TG, "assistant", 2),
                message(TG, "assistant", 3),
            ],
            {TG: 1},
        ),
        # The question before it is of another conversation.
        ([message(CHAT_1, "user", 1), message(TG, "assistant", 2)], {TG: 1}),
    ],
    ids=[
        "nothing",
        "known",
        "new",
        "no-time",
        "not-lili",
        "answer",
        "telegram-answer",
        "telegram-answer-to-a-known-question",
        "telegram-reminder",
        "two-chats",
    ],
)
def test_arrivals(page, came):
    assert arrivals(page, START) == came


# ===================================================================== one look
@pytest.mark.asyncio
async def test_when_nothing_is_new_one_small_request_is_all_it_costs(
    view, mock_api_client
):
    await tick(view)

    mock_api_client.get_recent_messages.assert_awaited_once_with(1)
    mock_api_client.get_messages.assert_not_awaited()
    view.on_message.assert_not_called()


@pytest.mark.asyncio
async def test_a_reminder_in_another_chat_is_pointed_at_until_it_is_opened(
    view, backend, mock_api_client
):
    backend.write(CHAT_2, "assistant", "⏰ Плати тока")

    await tick(view)

    assert mock_api_client.get_recent_messages.await_args.args == (NEWS_PAGE_SIZE,)
    assert buttons(view) == ["Ново в „Сметки“"]
    assert marked(view) == [CHAT_2]
    view.on_unread.assert_called_once_with(1)
    view.on_message.assert_called_once_with()

    backend.write(CHAT_2, "assistant", "⏰ Плати и водата")
    await tick(view)
    assert buttons(view) == ["Ново в „Сметки“ (2)"]

    with mounted(ChatView):
        await view.news_bar.controls[0].on_click(None)

    assert view.session_id == CHAT_2
    assert buttons(view) == []
    assert marked(view) == []
    assert view.on_unread.call_args.args == (0,)
    assert load_seen().unread == {}


@pytest.mark.asyncio
async def test_a_reminder_in_the_open_chat_is_drawn_by_itself(view, backend):
    with mounted(ChatView):
        await view.load_history()
    answer = view._last_assistant_msg
    backend.write(CHAT_1, "assistant", "⏰ Плати тока")

    await tick(view)
    await tick(view)

    assert texts(view) == ["здравей", "здравей и на теб", "⏰ Плати тока"]
    assert buttons(view) == []
    view.on_unread.assert_not_called()
    view.on_message.assert_called_once_with()
    # "Опитай отново" is for the answer; the reminder answers nothing.
    assert view._last_assistant_msg is answer
    assert with_retry(view) == ["здравей и на теб"]

    with mounted(ChatView):
        await view.load_history()
    assert with_retry(view) == ["здравей и на теб"], "read again it is the same"


@pytest.mark.asyncio
async def test_after_a_reminder_the_answer_before_it_can_be_written_again(
    view, backend, mock_api_client
):
    async def new_answer(**_kwargs):
        yield TextChunk("здрасти")

    with mounted(ChatView):
        await view.load_history()
    backend.write(CHAT_1, "assistant", "⏰ Плати тока")
    await tick(view)
    mock_api_client.regenerate_chat = MagicMock(side_effect=new_answer)

    with mounted(ChatView):
        await view.regenerate_last()

    # As the backend keeps it: the reminder stays, the new answer is after it.
    assert texts(view) == ["здравей", "⏰ Плати тока", "здрасти"]


@pytest.mark.asyncio
async def test_the_answer_to_a_question_from_telegram_gets_the_retry(
    make_view, backend
):
    save_seen(Seen(until=START + timedelta(minutes=2)))
    view = make_view(TG)
    backend.write(TG, "user", "кога е прегледът")
    with mounted(ChatView):
        await view.load_history()
    assert with_retry(view) == []

    backend.write(TG, "assistant", "в петък")
    backend.write(TG, "assistant", "⏰ Плати тока")
    await tick(view)
    assert with_retry(view) == ["в петък"]


@pytest.mark.asyncio
async def test_what_comes_while_another_tab_is_open_waits_for_the_return(view, backend):
    with mounted(ChatView):
        await view.load_history()
        view.set_active(False)
    await tick(view)
    backend.write(CHAT_1, "user", "колко дължа")
    backend.write(CHAT_1, "assistant", "10 евро")

    await tick(view)

    view.on_unread.assert_called_once_with(1)
    assert marked(view) == [CHAT_1]
    assert buttons(view) == [], "it is the open chat: there is nowhere to go"
    assert len(texts(view)) == 2, "the list is not touched while it is hidden"

    view.return_to_end = MagicMock()
    with mounted(ChatView):
        view.set_active(True)
    assert view.on_unread.call_args.args == (0,)
    assert view._news_asked.is_set(), "drawn at once, not after the pause"
    await tick(view)
    assert texts(view)[-2:] == ["колко дължа", "10 евро"]


@pytest.mark.asyncio
async def test_the_last_answer_of_the_chat_that_was_left_is_not_news(view, backend):
    backend.write(CHAT_1, "user", "и?")
    backend.write(CHAT_1, "assistant", "това е")

    view.session_dropdown.value = CHAT_2
    with mounted(ChatView):
        await view.on_session_change(None)
    await tick(view)

    view.on_unread.assert_not_called()
    assert load_seen().until == backend.messages[-1].created_at

    # What comes there from now on is.
    backend.write(CHAT_1, "assistant", "⏰ Плати тока")
    await tick(view)
    view.on_unread.assert_called_once_with(1)


@pytest.mark.asyncio
async def test_a_chat_opened_during_the_look_is_seen(view, backend, mock_api_client):
    backend.write(CHAT_2, "assistant", "⏰ Плати тока")

    async def meanwhile(limit):
        with mounted(ChatView):
            view._activate_session(CHAT_2)
        return await backend.recent(limit)

    mock_api_client.get_recent_messages = AsyncMock(side_effect=meanwhile)
    await tick(view)

    view.on_unread.assert_not_called()


@pytest.mark.asyncio
async def test_after_a_look_that_failed_the_chat_that_was_left_is_still_seen(
    view, backend, mock_api_client
):
    backend.write(CHAT_1, "assistant", "това е")
    mock_api_client.get_recent_messages = AsyncMock(
        side_effect=httpx.ConnectError("refused")
    )
    with mounted(ChatView):
        view._activate_session(CHAT_2)
    with pytest.raises(httpx.ConnectError):
        await tick(view)

    mock_api_client.get_recent_messages = AsyncMock(side_effect=backend.recent)
    await tick(view)

    view.on_unread.assert_not_called()


@pytest.mark.asyncio
async def test_the_very_first_look_only_learns_what_there_is(make_view, backend):
    view = make_view(CHAT_2)
    assert view._seen.until is None

    await tick(view)

    view.on_unread.assert_not_called()
    view.on_message.assert_not_called()
    assert load_seen().until == backend.messages[-1].created_at


@pytest.mark.asyncio
async def test_without_any_message_there_is_nothing_to_learn(make_view, backend):
    backend.messages.clear()
    view = make_view()

    await tick(view)

    assert load_seen() == Seen()


@pytest.mark.asyncio
async def test_what_came_while_the_window_was_closed_is_pointed_at(
    make_view, backend, mock_page
):
    save_seen(Seen(until=START + timedelta(minutes=2), unread={CHAT_2: 1}))
    backend.write(CHAT_2, "assistant", "⏰ Плати тока")
    view = make_view()

    with mounted(ChatView):
        view.did_mount()
    assert buttons(view) == ["Ново в „Сметки“"], "before the backend has answered"

    await tick(view)
    assert buttons(view) == ["Ново в „Сметки“ (2)"]


@pytest.mark.asyncio
async def test_a_chat_that_is_not_in_the_list_has_no_mark(view, backend):
    backend.write("archived:1", "assistant", "стар разговор")
    view._seen.unread["gone"] = 3

    await tick(view)

    assert buttons(view) == []
    assert marked(view) == []
    view.on_message.assert_not_called()


@pytest.mark.asyncio
async def test_the_line_names_a_few_chats_and_the_list_marks_them_all(
    make_view, backend
):
    save_seen(Seen(until=START + timedelta(minutes=2)))
    others = [(f"c-{n}", f"Чат {n}") for n in range(2, 7)]
    view = make_view(chats=(CHATS[0], *others))
    for session_id, _name in others:
        backend.write(session_id, "assistant", "⏰")

    await tick(view)

    assert len(buttons(view)) == NEWS_BAR_CHATS
    assert marked(view) == [session_id for session_id, _name in others]
    view.on_unread.assert_called_once_with(len(others))


@pytest.mark.asyncio
async def test_a_draft_and_something_new_are_two_marks(view, backend):
    view._drafts[CHAT_2] = "начатото"
    backend.write(CHAT_2, "assistant", "⏰ Плати тока")

    await tick(view)

    option = next(o for o in view.session_dropdown.options if o.key == CHAT_2)
    assert (option.leading_icon, option.trailing_icon) == (NEWS_ICON, DRAFT_ICON)


# ================================================== the turns of the app are its own
@pytest.mark.asyncio
async def test_the_turn_of_the_app_is_not_drawn_twice_and_what_follows_is(
    view, backend
):
    with mounted(ChatView):
        await view.load_history()
        view.add_message("user", "напомни ми", notify=False)
        view.add_message("assistant", "добре", notify=False)
    backend.write(CHAT_1, "user", "напомни ми")
    backend.write(CHAT_1, "assistant", "добре")
    view._forget_tail("напомни ми")

    await tick(view)
    assert len(texts(view)) == 4
    assert view._tail_id == "m4"

    backend.write(CHAT_1, "assistant", "⏰ Плати тока")
    await tick(view)
    assert texts(view)[2:] == ["напомни ми", "добре", "⏰ Плати тока"]


@pytest.mark.asyncio
async def test_while_an_answer_is_written_nothing_is_drawn_but_it_is_not_forgotten(
    view, backend
):
    with mounted(ChatView):
        await view.load_history()
    backend.write(CHAT_1, "assistant", "⏰ Плати тока")
    view._is_streaming = True

    await tick(view)
    assert len(texts(view)) == 2

    view._is_streaming = False
    await tick(view)
    assert texts(view)[-1] == "⏰ Плати тока"


@pytest.mark.asyncio
async def test_a_turn_that_was_not_recognised_is_looked_at_again(
    view, backend, mock_api_client
):
    with mounted(ChatView):
        await view.load_history()
    backend.write(CHAT_1, "user", "напомни ми")
    view._forget_tail("напомни ми")
    mock_api_client.get_messages = AsyncMock(side_effect=httpx.ConnectError("refused"))

    await tick(view)
    assert view._open_stale is True

    mock_api_client.get_messages = AsyncMock(side_effect=backend.of_chat)
    await tick(view)
    assert view._open_stale is False
    assert view._tail_id == "m3"


@pytest.mark.asyncio
async def test_a_failed_drawing_is_tried_again(view, backend, mock_api_client):
    with mounted(ChatView):
        await view.load_history()
    backend.write(CHAT_1, "assistant", "⏰ Плати тока")
    mock_api_client.get_messages = AsyncMock(side_effect=httpx.ConnectError("refused"))

    with pytest.raises(httpx.ConnectError):
        await tick(view)

    mock_api_client.get_messages = AsyncMock(side_effect=backend.of_chat)
    await tick(view)
    assert texts(view)[-1] == "⏰ Плати тока"


async def no_connection(**_kwargs):
    """A stream that breaks before its first word."""
    raise httpx.ConnectError("refused")
    yield


@pytest.mark.parametrize("known_end", [True, False], ids=["known-end", "no-history"])
@pytest.mark.asyncio
async def test_a_message_that_was_not_sent_stays_when_a_reminder_comes(
    view, backend, mock_api_client, known_end
):
    with mounted(ChatView):
        if known_end:
            await view.load_history()
        mock_api_client.stream_chat = MagicMock(side_effect=no_connection)
        view.input_field.value = "важно"
        await view.send_message_click(None)
    failed = view._last_assistant_msg
    assert failed.failed_turn is not None
    backend.write(CHAT_1, "assistant", "⏰ Плати тока")

    await tick(view)

    assert "важно" in texts(view)
    assert view._last_assistant_msg is failed
    assert failed.regenerate_btn.visible is True
    assert ("⏰ Плати тока" in texts(view)) is known_end


@pytest.mark.asyncio
async def test_a_regenerated_answer_is_known_without_drawing_the_history_again(
    view, backend, mock_api_client
):
    async def new_answer(**_kwargs):
        backend.messages.pop()
        backend.write(CHAT_1, "assistant", "здрасти")
        for event in ():
            yield event

    with mounted(ChatView):
        await view.load_history()
        mock_api_client.regenerate_chat = MagicMock(side_effect=new_answer)
        view.load_history = AsyncMock()
        await view.regenerate_last()
    assert view._unseen_turns is None
    assert view._tail_id == backend.messages[-1].id

    await tick(view)
    view.load_history.assert_not_awaited()


def test_an_answer_regenerated_right_after_it_came_is_still_one_turn(view):
    view._tail_id = "m2"
    view._forget_tail("напомни ми")
    view._forget_tail()

    assert view._unseen_turns == ("m2", ["напомни ми"])


# =============================================================== the watch itself
class StopAfter:
    """An ``asyncio.wait_for`` that records the pauses and ends the watch after some."""

    def __init__(self, count: int):
        self.count = count
        self.pauses: list[float] = []

    async def __call__(self, waiting, pause):
        waiting.close()
        self.pauses.append(pause)
        if len(self.pauses) >= self.count:
            raise asyncio.CancelledError
        raise TimeoutError


async def watch(view: ChatView, rounds: int) -> list[float]:
    waiter = StopAfter(rounds)
    with (
        patch("views.chat_news.asyncio.wait_for", waiter),
        pytest.raises(asyncio.CancelledError),
    ):
        await view._watch_news()
    return waiter.pauses


@pytest.mark.asyncio
async def test_the_watch_waits_longer_after_a_failure_and_goes_back_after_a_success(
    view, caplog
):
    view.look_for_news = AsyncMock(
        side_effect=[RuntimeError("down"), httpx.ConnectError("down"), None, None]
    )

    with caplog.at_level("WARNING"):
        pauses = await watch(view, 4)

    assert pauses == [NEWS_INTERVAL * 2, NEWS_INTERVAL * 4, NEWS_INTERVAL] + [
        NEWS_INTERVAL
    ]
    assert len(caplog.records) == 1, "one line when it starts to fail, not one per try"


@pytest.mark.asyncio
async def test_without_a_connection_nothing_is_asked(view, mock_api_client, caplog):
    view.online = lambda: False

    pauses = await watch(view, 3)

    assert pauses == [NEWS_INTERVAL] * 3
    mock_api_client.get_recent_messages.assert_not_awaited()
    assert caplog.records == []


@pytest.mark.asyncio
async def test_the_pause_after_failures_has_a_ceiling(view):
    view.look_for_news = AsyncMock(side_effect=RuntimeError("down"))

    pauses = await watch(view, 8)

    assert max(pauses) == pauses[-1] == NEWS_MAX_INTERVAL


@pytest.mark.asyncio
async def test_the_watch_looks_at_once_when_it_is_asked(view):
    looks = 0
    twice = asyncio.Event()

    async def look():
        nonlocal looks
        looks += 1
        if looks == 2:
            twice.set()

    view.look_for_news = look
    task = asyncio.ensure_future(view._watch_news())
    try:
        await asyncio.sleep(0)
        view._ask_for_news()
        await asyncio.wait_for(twice.wait(), 5)
    finally:
        task.cancel()


def test_the_watch_starts_once_and_stops(view, mock_page):
    mock_page.run_task.reset_mock()

    view._start_news_watch()
    view._start_news_watch()

    mock_page.run_task.assert_called_once_with(view._watch_news)
    task = view._news_task
    view._stop_news_watch()
    task.cancel.assert_called_once()
    assert view._news_task is None
    view._stop_news_watch()  # harmless twice


def test_the_connection_that_is_back_is_a_reason_to_look(view):
    view._news_asked.clear()

    view.read_again()

    assert view._news_asked.is_set()


@pytest.mark.parametrize(
    ("change", "wanted"),
    [
        ({}, True),
        ({"_tab_active": False}, False),
        ({"_is_streaming": True}, False),
        ({"_load_task": MagicMock(done=lambda: False)}, False),
        ({"_load_task": MagicMock(done=lambda: True)}, True),
    ],
    ids=["open", "other-tab", "answering", "loading", "loaded"],
)
def test_the_open_chat_is_drawn_in_only_when_it_is_quiet(view, change, wanted):
    for name, value in change.items():
        setattr(view, name, value)

    assert view._may_draw_news() is wanted


@pytest.mark.asyncio
async def test_on_a_real_page_the_marks_come_and_go(mock_api_client, backend):
    """Flet itself takes the new options of the list and the buttons of the line."""
    save_settings(
        Settings(
            user_id="user-1",
            session_id=CHAT_1,
            chat_sessions=[{"id": id_, "name": name} for id_, name in CHATS],
        )
    )
    save_seen(Seen(until=START + timedelta(minutes=2)))
    mock_api_client.list_telegram_sessions = AsyncMock(return_value=[])
    mock_api_client.list_attachments = AsyncMock(return_value=[])
    session, _connection = real_session()
    view = ChatView(session.page, mock_api_client)
    session.page.add(view)
    try:
        for count in (1, 2):
            backend.write(CHAT_2, "assistant", "⏰ Плати тока")
            await view.look_for_news()
            assert view._seen.unread == {CHAT_2: count}
        assert marked(view) == [CHAT_2]
        await view.news_bar.controls[0].on_click(None)
        assert marked(view) == []
        assert view.session_id == CHAT_2
    finally:
        view.will_unmount()
