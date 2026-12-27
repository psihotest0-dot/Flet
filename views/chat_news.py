"""What is written to the conversations meanwhile: reminders, reports, Telegram.

The backend writes messages nobody waits for: a reminder whose hour has come, the report
of a task or of the bills, the news of the morning, a talk that goes on in Telegram. Each
goes into the conversation it belongs to, which is seldom the open one.

``ChatNewsMixin`` is the part of ``ChatView`` that notices them. Every few seconds one
small request asks for the newest message of all conversations (``look_for_news``); only
when it is a new one is a page read. What came to the open chat is drawn there
(``ChatPairedMixin.refresh_open_chat``). What came to a chat that is not before the user's
eyes is counted: a line under the list of the chats leads to it, the list marks it, and
``on_unread`` tells ``main`` how many there are (the badge of "Чат" in the menu). Opening
the chat takes the marks away. ``on_message`` says that something came at all, and
``online`` whether there is a connection: nothing is asked without one.

What is counted is kept between the runs (``state.seen``): a reminder that came while the
window was closed is pointed at when it opens.

It is a part of ``ChatView`` and not a class of its own: it works on ``api_client``,
``settings``, ``session_id``, ``page_ref``, ``session_dropdown``, ``_is_streaming`` and
``_load_task``, and on its own ``_tab_active`` (the chat tab is the visible one),
``_news_task``, ``_news_asked``, ``_seen``, ``_on_screen`` (the chats that were before the
user's eyes since the last look), ``_open_stale`` (the open one has something that is not
drawn yet) and ``_unread_shown``.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import UTC, datetime

import flet as ft

from api.models import Message
from state.chat_sessions import is_paired_session, normalize_chat_sessions
from state.seen import save_seen
from views import theme
from views.ui_utils import is_unexpected, safe_update

logger = logging.getLogger(__name__)

# How often the backend is asked, and how far a failing one pushes that (it doubles
# after every failure).
NEWS_INTERVAL = 10.0
NEWS_MAX_INTERVAL = 60.0
# How many messages are read when there is something new. More than that came only after
# days with the app closed, and then the number is a little less than the truth.
NEWS_PAGE_SIZE = 50
# Beside the name of a chat with something new, in the open list and on the line.
NEWS_ICON = ft.Icons.MARK_CHAT_UNREAD
# How many chats the line names; the list marks them all.
NEWS_BAR_CHATS = 3
# For a message that does not say when it was written.
LONG_AGO = datetime.min.replace(tzinfo=UTC)


def written_at(message: Message) -> datetime:
    """When a message was written; one that does not say is older than any other."""
    return message.created_at.astimezone() if message.created_at else LONG_AGO


def arrivals(page: list[Message], until: datetime) -> Counter[str]:
    """How many messages of Lili came after ``until``, for each conversation of ``page``.

    An answer to what was asked in Telegram was read there, where it was asked: it is not
    counted. What came to the same conversation by itself (a reminder) is.
    """
    came: Counter[str] = Counter()
    last_role: dict[str, str | None] = {}
    for message in page:
        session_id = message.session_id or ""
        answers = last_role.get(session_id) == "user"
        last_role[session_id] = message.role
        if message.role != "assistant" or written_at(message) <= until:
            continue
        if not (answers and is_paired_session(session_id)):
            came[session_id] += 1
    return came


class ChatNewsMixin:
    """New messages in all the chats: the open one is drawn, the others are marked."""

    def _build_news_bar(self) -> ft.Row:
        """The line "Ново в …" under the list of the chats, hidden for now."""
        return ft.Row(spacing=4, run_spacing=0, wrap=True, visible=False)

    # ---------------------------------------------------------------- the watch
    def set_active(self, active: bool) -> None:
        """The main screen says whether the chat tab is the visible one.

        The open chat is before the user's eyes only then: what comes to it meanwhile
        is counted like what comes to the others, and drawn on the return.
        """
        self._tab_active = active
        self._note_in_view()

    def _start_news_watch(self) -> None:
        """Begin to look for news, unless that goes on already."""
        if self._news_task is None and self.page_ref is not None:
            self._news_task = self.page_ref.run_task(self._watch_news)

    def _stop_news_watch(self) -> None:
        """The window closes."""
        if self._news_task is not None:
            self._news_task.cancel()
            self._news_task = None

    def _ask_for_news(self) -> None:
        """Look now, not when the pause is over."""
        self._news_asked.set()

    async def _watch_news(self, *_args) -> None:
        """Look every ``NEWS_INTERVAL``; while it fails, ever more rarely
        (``NEWS_MAX_INTERVAL``) and with one line in the log.
        """
        delay = NEWS_INTERVAL
        failed = False
        while True:
            try:
                # Without a connection each look would only be a few lines in the log;
                # ``ChatView.read_again`` asks for one when it is back.
                if self.online():
                    await self.look_for_news()
                    await self._draw_news()
            except Exception as ex:
                # One line when it starts to fail, not one per try while the backend is down.
                if not failed:
                    logger.warning(
                        "Could not look for new messages: %s",
                        ex,
                        exc_info=is_unexpected(ex),
                    )
                    failed = True
                delay = min(delay * 2, NEWS_MAX_INTERVAL)
            else:
                failed = False
                delay = NEWS_INTERVAL
            try:
                await asyncio.wait_for(self._news_asked.wait(), delay)
            except TimeoutError:
                pass
            self._news_asked.clear()

    # ----------------------------------------------------------------- one look
    def _in_view(self) -> set[str]:
        """The chat before the user's eyes now, if any."""
        return {self.session_id} if self._tab_active else set()

    async def look_for_news(self) -> None:
        """Ask what was written since the last look, and count what the user has not seen.

        A chat that was in view at any time since the last look is seen, also when
        another one was opened meanwhile: its last answer is not news.
        """
        in_view = self._on_screen | self._in_view()
        self._on_screen = self._in_view()
        try:
            page = await self._read_news()
        except Exception:
            self._on_screen |= in_view
            raise
        until = self._seen.until
        newest = max(map(written_at, page), default=LONG_AGO)
        if newest <= (until or LONG_AGO):
            return
        self._seen.until = newest
        if until is None:
            # The very first look: everything there is was there before.
            save_seen(self._seen)
            return
        in_view |= self._on_screen

        self._open_stale |= any(
            self._is_open(message.session_id) and written_at(message) > until
            for message in page
        )
        chats = {chat.id for chat in normalize_chat_sessions(self.settings)}
        came = {
            session_id: count
            for session_id, count in arrivals(page, until).items()
            if session_id in chats
        }
        for session_id, count in came.items():
            if session_id not in in_view:
                self._seen.unread[session_id] = (
                    self._seen.unread.get(session_id, 0) + count
                )
        save_seen(self._seen)
        self._show_unread()
        if came:
            logger.info(
                "%d new message(s) in %d chat(s).", sum(came.values()), len(came)
            )
            if self.on_message is not None:
                self.on_message()

    async def _read_news(self) -> list[Message]:
        """The newest messages, or only the last one when that is all that is needed."""
        latest = await self.api_client.get_recent_messages(1)
        until = self._seen.until
        if until is None or not latest or written_at(latest[-1]) <= until:
            return latest
        return await self.api_client.get_recent_messages(NEWS_PAGE_SIZE)

    def _may_draw_news(self) -> bool:
        """Whether the open chat is in view and quiet: nothing is written or read now."""
        loading = self._load_task is not None and not self._load_task.done()
        return self._tab_active and not self._is_streaming and not loading

    async def _draw_news(self) -> None:
        """Draw what came to the open chat; what cannot be drawn now waits for the next
        look."""
        if not self._open_stale or not self._may_draw_news():
            return
        self._open_stale = False
        try:
            await self.refresh_open_chat()
        except Exception:
            self._open_stale = True
            raise
        if self._unseen_turns is not None and not self._failed_on_screen():
            # The app's own turn is not recognised yet (views.chat_paired).
            self._open_stale = True

    # --------------------------------------------------------------- the marks
    def _note_in_view(self) -> None:
        """Another chat was opened, or the tab was: what waited in it is seen now."""
        self._on_screen |= self._in_view()
        if self._tab_active and self._seen.unread.pop(self.session_id, None):
            save_seen(self._seen)
        self._show_unread()
        self._ask_for_news()

    def _unread(self) -> list[tuple[str, str, int]]:
        """``(session id, name, how many)`` of the chats with something new, as listed."""
        return [
            (chat.id, chat.name, self._seen.unread[chat.id])
            for chat in normalize_chat_sessions(self.settings)
            if chat.id in self._seen.unread
        ]

    def _show_unread(self) -> None:
        """Bring the line, the marks in the list and the badge up to what waits now."""
        unread = self._unread()
        if unread == self._unread_shown:
            return
        self._unread_shown = unread
        # The open one can only wait while another tab is open: it needs no way to it.
        others = [chat for chat in unread if not self._is_open(chat[0])]
        self.news_bar.controls = [
            ft.TextButton(
                f"Ново в „{name}“" + (f" ({count})" if count > 1 else ""),
                icon=NEWS_ICON,
                icon_color=theme.ACCENT,
                tooltip="Отвори чата",
                on_click=lambda e, session_id=session_id: self._open_found_chat(
                    session_id
                ),
            )
            for session_id, name, count in others[:NEWS_BAR_CHATS]
        ]
        self.news_bar.visible = bool(others)
        self._mark_chats()
        safe_update(self, self.news_bar)
        if self.on_unread is not None:
            self.on_unread(sum(count for _id, _name, count in unread))
