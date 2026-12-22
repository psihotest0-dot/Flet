"""A conversation written to from elsewhere: the Telegram chats, older messages, new ones (task 4).

``ChatPairedMixin`` is the part of ``ChatView`` that began with the conversations the bot
writes to (``tg-<chat id>``). The app opens them as chats of its own, so one conversation
is read in two places: it adds the Telegram chats to the list (``load_paired_sessions``),
reads a long one backwards ("Зареди по-стари съобщения", ``on_load_older_click``) and
draws what was written to the open one meanwhile (``refresh_open_chat``). The last is for
every chat: the backend writes reminders and reports into the ordinary ones too. When to
look is known in ``views.chat_news``.

It is a part of ``ChatView`` and not a class of its own: it works on the state that
``ChatView.__init__`` creates - ``api_client``, ``settings``, ``session_id``, ``chat_list``,
``page_ref``, ``_is_streaming``, ``_last_assistant_msg`` and the four of its own:
``_oldest_id`` (the first message on the screen), ``_tail_id`` (the last one),
``_unseen_turns`` (the turns of the app since the last one was known) and ``_older_row``.
"""

from __future__ import annotations

import asyncio
import logging

import flet as ft

from api.errors import APIError
from state.chat_sessions import (
    ensure_paired_sessions,
    is_paired_session,
    normalize_chat_sessions,
)
from state.settings import save_settings
from views.chat_scroll import SCROLL_SETTLE_DELAY
from views.ui_utils import (
    SETTINGS_NOT_SAVED_TEXT,
    describe_error,
    is_mounted,
    is_unexpected,
    safe_update,
    show_snackbar,
)

logger = logging.getLogger(__name__)

# The chat list builds every row at once (see ``build_controls_on_demand`` in ChatView),
# so a very long history would mean hundreds of markdown widgets. A page is this many.
HISTORY_PAGE_SIZE = 100
# One message more than is shown: its presence is how the view knows that older messages
# exist (the backend returns the newest N, oldest first).
HISTORY_REQUEST_LIMIT = HISTORY_PAGE_SIZE + 1

# The first message that was on the screen before older ones were put above it: the
# list is scrolled back to it, so the reader keeps their place.
OLDER_ANCHOR_KEY = "older-anchor"
# The client lays out only the rows near the visible ones, and cannot scroll to one it has
# not laid out. While the reader is brought back it is told to keep this many pixels
# around the visible part, which is the whole list.
WHOLE_LIST_EXTENT = 1_000_000
OLDER_BUTTON_TEXT = "Зареди по-стари съобщения"
OLDER_HINT = f"Показани са последните {HISTORY_PAGE_SIZE} съобщения."
# ``_tail_id`` of a conversation known to be empty; ``None`` is "not known yet".
EMPTY_TAIL = ""


class ChatPairedMixin:
    """Telegram conversations, older messages and what is new in the open chat."""

    # ------------------------------------------------------------------ the chats
    async def load_paired_sessions(self, *_args) -> None:
        """Add the Telegram conversations the backend lists to the chats of the dropdown.

        A failure is not the user's business (the chats they have still work): it is
        in the log, and a backend without the endpoint (404) is only "no Telegram".
        """
        try:
            sessions = await self.api_client.list_telegram_sessions()
        except APIError as ex:
            if ex.status == 404:
                logger.info("The backend lists no Telegram conversations (404).")
            else:
                logger.warning("Could not list the Telegram conversations: %s", ex)
            return
        except Exception as ex:
            logger.warning(
                "Could not list the Telegram conversations: %s",
                ex,
                exc_info=is_unexpected(ex),
            )
            return

        settings = self.settings
        snapshot = settings.snapshot()
        added = ensure_paired_sessions(
            settings, [(item.session_id, item.name) for item in sessions]
        )
        if not added:
            return
        if not save_settings(settings):
            # The dropdown stays as it is, so the settings stay as they were.
            settings.restore(snapshot)
            show_snackbar(self.page_ref, SETTINGS_NOT_SAVED_TEXT)
            return
        logger.info("%d Telegram conversation(s) were added to the chats.", len(added))
        self._apply_session_options(normalize_chat_sessions(settings), self.session_id)

    # ------------------------------------------------------------ older messages
    def _make_older_row(self) -> ft.Control:
        """The row above the oldest message on the screen, with the button for older ones."""
        self._older_button = ft.TextButton(
            OLDER_BUTTON_TEXT,
            icon=ft.Icons.EXPAND_LESS,
            tooltip=OLDER_HINT,
            on_click=self.on_load_older_click,
        )
        self._older_row = ft.Row(
            [self._older_button], alignment=ft.MainAxisAlignment.CENTER
        )
        return self._older_row

    def _note_history(self, shown: list) -> None:
        """Remember where the messages on the screen begin and end (their ids).

        The screen now shows the conversation as the backend has it, so no turn of the
        app is waiting to be recognised any more (``_forget_tail``).
        """
        self._oldest_id = shown[0].id if shown else None
        self._tail_id = shown[-1].id if shown else EMPTY_TAIL
        self._unseen_turns = None

    async def on_load_older_click(self, e=None) -> None:
        """Put the messages older than the oldest shown above it, without moving the reader."""
        if self._loading_older or not self._oldest_id or self._older_row is None:
            return
        session_id = self.session_id
        self._loading_older = True
        self._older_button.disabled = True
        safe_update(self, self._older_button)
        try:
            older = await self.api_client.get_messages(
                session_id, limit=HISTORY_REQUEST_LIMIT, before=self._oldest_id
            )
        except Exception as ex:
            logger.error(
                "Could not load older messages of chat %s: %s",
                session_id[:8],
                ex,
                exc_info=is_unexpected(ex),
            )
            self._loading_older = False
            if session_id != self.session_id:
                return
            self._older_button.disabled = False
            safe_update(self, self._older_button)
            show_snackbar(
                self.page_ref,
                f"По-старите съобщения не се заредиха. {describe_error(ex)}",
            )
            return
        self._loading_older = False
        if session_id != self.session_id:
            return

        more = len(older) > HISTORY_PAGE_SIZE
        shown = older[-HISTORY_PAGE_SIZE:] if more else older
        controls = self.chat_list.controls
        if shown and self._older_row in controls:
            first = controls.index(self._older_row) + 1
            anchor = controls[first] if first < len(controls) else None
            if anchor is not None:
                # A ``ScrollKey``: the client finds no control by a plain one.
                anchor.key = ft.ScrollKey(OLDER_ANCHOR_KEY)
                self.chat_list.cache_extent = WHOLE_LIST_EXTENT
            for offset, msg in enumerate(shown):
                self.add_message(
                    msg.role or "user",
                    msg.content or "",
                    sources=msg.sources,
                    notify=False,
                    created_at=msg.created_at,
                    index=first + offset,
                    remembered=msg.remembered,
                    message_id=msg.id,
                    rating=msg.rating,
                    noted=msg.noted,
                )
            self._oldest_id = shown[0].id
            # The reader is up in the old text, not at the end of the conversation.
            self._follow_bottom = False
            self._show_to_bottom_button(True)
            self._history_truncated = more
            if anchor is not None and self.page_ref is not None:
                self.page_ref.run_task(self._keep_place, anchor)
        if not more:
            # The start of the conversation is on the screen: nothing more to ask for.
            if self._older_row in controls:
                controls.remove(self._older_row)
            self._older_row = None
            self._history_truncated = False
        else:
            self._older_button.disabled = False
        safe_update(self)

    async def _keep_place(self, anchor: ft.Control) -> None:
        """Scroll back to the message the reader was at, once the new rows are laid out.

        The whole list is laid out for that moment (``WHOLE_LIST_EXTENT``), and no longer.
        """
        await asyncio.sleep(SCROLL_SETTLE_DELAY)
        try:
            if is_mounted(self.chat_list):
                await self.chat_list.scroll_to(scroll_key=OLDER_ANCHOR_KEY, duration=0)
        except Exception as ex:  # noqa: BLE001
            logger.debug("The chat was not scrolled back to its place: %s", ex)
        finally:
            anchor.key = None
            self.chat_list.cache_extent = None
            safe_update(self, self.chat_list)

    # ------------------------------------------- what is new in the open chat
    async def refresh_open_chat(self) -> bool:
        """Draw what was written to the open conversation since the screen was made.

        One small request asks for the newest message; only when its id is not the one the
        screen ends with is a page fetched, and only the messages after the known one are
        added. If the known one is not in the page (the conversation was emptied, or more
        than a page was written), the conversation is read again from the start. After a
        turn of the app its own messages are recognised first (``_learn_tail``); a first
        look without any such turn only learns where the conversation stands. Returns
        whether something was drawn.
        """
        if self._tail_id is None and self._unseen_turns is not None:
            return await self._learn_tail()
        session_id = self.session_id
        latest = await self.api_client.get_messages(session_id, limit=1)
        if session_id != self.session_id or self._is_streaming or not latest:
            return False
        latest_id = latest[0].id
        if latest_id is None:
            return False
        if self._tail_id is None:
            self._tail_id = latest_id
            return False
        if latest_id == self._tail_id:
            return False

        page = await self.api_client.get_messages(
            session_id, limit=HISTORY_REQUEST_LIMIT
        )
        if session_id != self.session_id or self._is_streaming or not page:
            return False
        ids = [message.id for message in page]
        if self._tail_id in ids:
            new = page[ids.index(self._tail_id) + 1 :]
            if new:
                self._append_new(new)
            return bool(new)
        return await self._draw_again()

    def _failed_on_screen(self) -> bool:
        """Whether the last thing on the screen is a message with "Опитай отново"."""
        last = self._last_assistant_msg
        return last is not None and last.failed_turn is not None

    async def _draw_again(self) -> bool:
        """Read the whole history again, unless that would take a message away.

        One that did not reach the backend is only on the screen, with its "Опитай
        отново": it stays until the user has dealt with it. Returns whether it was read.
        """
        if self._failed_on_screen():
            return False
        await self.load_history()
        return True

    def _append_new(self, new: list) -> None:
        """Add messages the app did not write itself at the end of the screen.

        What Lili wrote by herself (a reminder) answers nothing: "Опитай отново" stays
        with the answer before it, or with the message that failed. The backend does the
        same - a new answer leaves the reminder where it is.
        """
        on_screen = self._messages_on_screen()
        asked = any(message.role == "user" for message in new)
        answers = asked or (bool(on_screen) and on_screen[-1].role == "user")
        if self._last_assistant_msg is not None:
            # Its question was answered in Telegram, or a new turn began there; after a
            # reminder "да" is said to the reminder.
            self._last_assistant_msg.hide_yes_buttons()
            if answers:
                self._last_assistant_msg.set_regenerate_visible(False)
        drawn = [
            self.add_message(
                msg.role or "user",
                msg.content or "",
                sources=msg.sources,
                notify=False,
                created_at=msg.created_at,
                remembered=msg.remembered,
                message_id=msg.id,
                rating=msg.rating,
                noted=msg.noted,
            )
            for msg in new
        ]
        self._tail_id = new[-1].id
        self._show_empty_state(False)
        safe_update(self)
        # Only when the reader is at the end: scrolling up to re-read is not undone.
        self._follow_stream()
        if answers:
            self._offer_again(drawn, last_answer(new) if asked else 0)
        # "/pin" in Telegram pins the book of this very conversation (views.chat_book).
        self._refresh_book()

    def _offer_again(self, drawn: list, position: int | None) -> None:
        """Put "Опитай отново" under the message at ``position``; ``None``: under none."""
        answer = None if position is None else drawn[position]
        self._last_assistant_msg = answer
        self._last_assistant_row = answer.row if answer is not None else None
        if answer is not None:
            answer.set_regenerate_visible(True)

    def _forget_tail(self, sent: str | None = None) -> None:
        """After a turn of the app: what the conversation ends with is not known any more.

        The turn added messages the screen has no ids for. ``sent`` is the text of the
        message it sent (``None``: a regeneration, which replaced an answer). The end the
        screen had before the first such turn and the texts are kept in ``_unseen_turns``,
        so that the next look (``_learn_tail``, at once in a conversation shared with
        Telegram) can tell these messages, which it must not draw a second time, from what
        was written from Telegram meanwhile, which it must draw.
        """
        paired = is_paired_session(self.session_id)
        if self._unseen_turns is None:
            self._unseen_turns = (self._tail_id, [])
        turns = self._unseen_turns[1]
        # In a chat of the app alone the answer that was replaced is the one of the last
        # of these turns, and the turn stays as it was: a question and an answer.
        if sent is not None or paired or not turns:
            turns.append(sent)
        self._tail_id = None
        if paired and self.page_ref is not None:
            self.page_ref.run_task(self._learn_tail)

    def _know_regenerated(self, answer_id: str) -> None:
        """A regenerated answer got its id: the conversation ends with it.

        Not in one shared with Telegram: there the answer may be to something the screen
        does not show yet.
        """
        if self._unseen_turns is None or is_paired_session(self.session_id):
            return
        if self._unseen_turns[1] == [None]:
            self._unseen_turns = None
            self._tail_id = answer_id

    async def _learn_tail(self, *_args) -> bool:
        """Learn the end of the conversation after turns of the app; ``True`` if it drew.

        The messages of the app's own turns are taken as seen and whatever follows them
        is drawn. When they cannot be told apart (a regeneration, a message the backend
        does not have followed by others, a known end that is gone, or more than a page
        since) the history is read again, or, with a message on the screen that did not
        reach the backend, nothing is drawn until that is over (``_draw_again``).
        Without a turn of the app to recognise, the newest message is the end.
        """
        session_id = self.session_id
        try:
            page = await self.api_client.get_messages(
                session_id, limit=HISTORY_REQUEST_LIMIT
            )
        except Exception as ex:  # noqa: BLE001
            logger.debug("The end of the conversation was not learned: %s", ex)
            return False
        # Another chat, a look that already learned it, or a turn that has begun (its
        # end calls this again with one more turn to recognise).
        if session_id != self.session_id or self._tail_id is not None:
            return False
        if self._is_streaming or not page or page[-1].id is None:
            return False
        unseen, self._unseen_turns = self._unseen_turns, None
        if unseen is None:
            self._tail_id = page[-1].id
            return False
        new = after_own_turns(page, *unseen)
        if new is None:
            if await self._draw_again():
                return True
            self._unseen_turns = unseen
            return False
        if new:
            self._append_new(new)
            return True
        self._tail_id = page[-1].id
        return False


def last_answer(messages: list) -> int | None:
    """Where the answer to the last question is: right after it. ``None``: there is none.

    What stands after the answer Lili wrote by herself (a reminder, a report).
    """
    for position in range(len(messages) - 1, -1, -1):
        if messages[position].role == "user":
            return position + 1 if position + 1 < len(messages) else None
    return None


def after_own_turns(page: list, before: str | None, sent: list) -> list | None:
    """What of ``page`` came after the app's own turns: the messages to draw.

    ``before`` is the id the screen ended with before the turns (``EMPTY_TAIL``: an
    empty conversation), ``sent`` the text each turn sent (``None``: a regeneration).
    Each turn is its user message with exactly that text and, if there is one, the answer
    right after it. ``None`` when the page cannot be matched to the turns: the caller then
    reads the whole history again rather than draw a message twice or not at all. Two
    answers in a row are such a page: one is the report of a task (``views.chat_task``),
    and nothing says which. A page with no message of the user has nothing of the turns
    (an answer is not stored without its question): the backend never got them, and what
    is there it wrote itself.
    """
    ids = [message.id for message in page]
    if before == EMPTY_TAIL:
        rest = page
    elif before is not None and before in ids:
        rest = page[ids.index(before) + 1 :]
    else:
        return None
    if None in sent:
        return None
    if all(message.role != "user" for message in rest):
        return rest
    position = 0
    for text in sent:
        if position >= len(rest):
            # The last turns left nothing (the backend refused the message).
            break
        mine = rest[position]
        if mine.role != "user" or (mine.content or "").strip() != text.strip():
            return None
        position += 1
        if position < len(rest) and rest[position].role == "assistant":
            position += 1
            if position < len(rest) and rest[position].role == "assistant":
                return None
    return rest[position:]
