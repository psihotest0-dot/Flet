"""One turn of the conversation: sending a message, asking again, stopping (P33).

``ChatTurnsMixin`` is the part of ``ChatView`` that talks to the backend about the
answer: it sends the message, reads the stream of events (``api.stream``) into the
message that is being written, asks for the last answer again, and stops it ("Спри").
An answer is read by a task of its own, so that "Спри" cancels exactly that.

It is a part of ``ChatView`` and not a class of its own: it works on the state that
``ChatView.__init__`` creates - ``api_client``, ``session_id``, ``page_ref``,
``chat_list``, ``input_field`` and ``_set_input``, ``add_message``, ``scroll_to_bottom``
and ``_follow_stream``, ``_set_streaming_ui``, ``_chat_options``, ``load_history`` and the
flags ``_is_streaming``, ``_stop_generation``, ``_stream_task``, ``_reload_after_turn``,
``_last_assistant_msg`` and ``_last_assistant_row``, ``_checking_turn`` and
``_tail_id`` (``views.chat_paired``).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from enum import Enum, auto

import flet as ft
import httpx

from api.errors import APIError, StreamError
from api.limits import MESSAGE_TOKEN_LIMIT
from api.stream import (
    AwaitsYes,
    ModelUsed,
    Noted,
    Proposals,
    Queued,
    Replace,
    Sources,
    Status,
    TextChunk,
    Working,
)
from views.attachments import estimate_message_tokens
from views.chat_paired import EMPTY_TAIL
from views.timeline import now
from views.ui_utils import describe_error, is_unexpected, safe_update, show_snackbar

logger = logging.getLogger(__name__)

# Upper bound of control updates per second while a response is streaming.
# Each flush is a diff of the message plus a patch sent to the Flutter client.
STREAM_FLUSH_INTERVAL = 0.12
# How long nothing may change on screen before the wheel is shown (again).
ACTIVITY_INDICATOR_DELAY = 1.0
# What the wheel says. While frames keep coming (the model's hidden reasoning) the
# backend is plainly alive: "thinking". While nothing comes at all - the model is
# waiting for a tool, or for its first word, or is stuck - it says "working" and,
# from ACTIVITY_SECONDS_FROM on, for how long nothing has come.
ACTIVITY_THINKING_TEXT = "Лили мисли…"
ACTIVITY_WORKING_TEXT = "Лили работи…"
ACTIVITY_SECONDS_FROM = 5
# The conversation is shared with Telegram and another reply in it is still being written:
# the request waits for its turn (``event: queued``). Until the first real frame this is
# what the wheel says, however long it takes.
ACTIVITY_QUEUED_TEXT = "Чакам друг отговор в този разговор…"
# "Опитай отново" under a message that failed: the backend is asked what it has of it.
ACTIVITY_CHECKING_TEXT = "Проверявам дали съобщението е стигнало…"
# How many of the newest messages that question reads: the message and its answer, and
# a few that may have come after them (from Telegram, the report of a task).
CHECK_PAGE_SIZE = 10


@dataclass(frozen=True)
class FailedTurn:
    """What was sent in a turn that ended with an error or with "Спри".

    Kept on the answer that failed (``ChatMessage.failed_turn``): the screen does not
    know whether the backend has the message, so "Опитай отново" needs all of it.
    """

    text: str
    options: dict
    # What goes back into the field when the message does not arrive ("" for a button).
    fallback: str
    # The line of the chat with the message itself, above the failed answer.
    question_row: ft.Row
    # The id of the last stored message before this turn (``EMPTY_TAIL``: there was
    # none, ``None``: not known).
    before: str | None


class Stored(Enum):
    """What the backend has of a turn that failed."""

    NOTHING = auto()
    QUESTION = auto()
    ANSWER = auto()


def stored_part(page: list, turn: FailedTurn) -> Stored:
    """What of ``turn`` is in ``page``, the newest messages of the conversation.

    Only what came after ``turn.before`` can be of this turn: the same words may have
    been asked, and answered, earlier. When that is not known, only a question without
    an answer at the very end is taken for it - regenerating it replaces nothing.
    """
    ids = [message.id for message in page]
    if turn.before == EMPTY_TAIL:
        rest = page
    elif turn.before is not None and turn.before in ids:
        rest = page[ids.index(turn.before) + 1 :]
    else:
        rest = page[-1:]
    for position, message in enumerate(rest):
        if message.role == "user" and (
            (message.content or "").strip() == turn.text.strip()
        ):
            last = position == len(rest) - 1
            return Stored.QUESTION if last else Stored.ANSWER
    return Stored.NOTHING


def activity_label(silent_for: float) -> str:
    """The text beside the wheel, ``silent_for`` seconds after the last frame."""
    if silent_for < ACTIVITY_INDICATOR_DELAY:
        return ACTIVITY_THINKING_TEXT
    seconds = int(silent_for)
    if seconds < ACTIVITY_SECONDS_FROM:
        return ACTIVITY_WORKING_TEXT
    return f"{ACTIVITY_WORKING_TEXT} {seconds} s"


def status_label(status: str, lasted: float) -> str:
    """The text beside the wheel while the backend says what the reply is doing.

    ``status`` is its words (``event: status``, "Търся в книгите…"), ``lasted`` how long
    ago it said them: from ACTIVITY_SECONDS_FROM on, the seconds follow.
    """
    seconds = int(lasted)
    if seconds < ACTIVITY_SECONDS_FROM:
        return status
    return f"{status} {seconds} s"


class ChatTurnsMixin:
    """Sending, regenerating and stopping an answer of ``ChatView``."""

    async def _stream_response(self, chat_message, stream_coro, fallback_user_text=""):
        """Consume the SSE stream and paint it with as few updates as possible.

        Text chunks are buffered locally and flushed at most once per
        STREAM_FLUSH_INTERVAL; the view is updated once when the stream ends
        (instead of once per chunk, which used to walk and re-send the whole
        chat tree dozens of times per second).

        Returns the user-facing error text when the stream failed (it is also
        shown under the message), ``None`` when it finished or was stopped.
        """
        error_text = None
        stream_open = True
        # The last frame of any kind, and the last one that changed what is on
        # screen (a frame with nothing to show is a frame, but not a change).
        last_frame_time = last_visible_time = time.monotonic()
        # True from "queued" until the first frame that is not one: the request waits.
        queued = False
        # What the backend last said the reply is doing (``event: status``), and when; the
        # text of the answer takes its place, as on the backend.
        status = ""
        status_since = last_frame_time
        # The answer waits for "да" or "не" (``event: awaits_yes``): the buttons come
        # once it has ended well, not under an answer that failed or was stopped.
        awaits_yes = False

        def label(now_: float) -> str:
            if queued:
                return ACTIVITY_QUEUED_TEXT
            if status:
                return status_label(status, now_ - status_since)
            return activity_label(now_ - last_frame_time)

        async def show_activity_after_delay():
            try:
                while stream_open:
                    await asyncio.sleep(0.25)
                    now_ = time.monotonic()
                    if stream_open and now_ - last_visible_time >= (
                        ACTIVITY_INDICATOR_DELAY
                    ):
                        chat_message.show_activity_indicator(label(now_))
            except asyncio.CancelledError:
                pass

        activity_task = None
        if self.page_ref is not None:
            activity_task = self.page_ref.run_task(show_activity_after_delay)

        pending_text = ""

        def flush_text():
            nonlocal pending_text
            if pending_text:
                chat_message.append_text(pending_text)
                pending_text = ""
                self._follow_stream()

        async def read_stream():
            nonlocal pending_text, last_frame_time, last_visible_time, queued
            nonlocal status, status_since, awaits_yes
            last_flush_time = time.monotonic()
            try:
                async for event in stream_coro:
                    last_frame_time = time.monotonic()
                    if isinstance(event, Queued):
                        # Say so at once; the wheel keeps saying it until the turn begins.
                        queued = True
                        chat_message.show_activity_indicator(ACTIVITY_QUEUED_TEXT)
                        continue
                    queued = False
                    if isinstance(event, Status):
                        # Said at once, and kept beside the wheel until text comes.
                        status, status_since = event.text, last_frame_time
                        last_visible_time = last_frame_time
                        chat_message.show_activity_indicator(status)
                        continue
                    if not isinstance(event, Working):
                        last_visible_time = last_frame_time
                        chat_message.hide_activity_indicator()

                    if self._stop_generation:
                        break

                    match event:
                        case Sources(items):
                            chat_message.add_sources(items)
                            continue
                        case Proposals(items):
                            chat_message.add_proposals(items)
                            continue
                        case ModelUsed(who):
                            chat_message.set_model(who)
                            continue
                        case Noted(text):
                            chat_message.set_noted(text)
                            continue
                        case Replace(text):
                            # The answer as it is stored, in place of all the text of the
                            # turn (the first answer of a turn asked again is not in it).
                            pending_text = ""
                            chat_message.replace_text(text)
                            self._follow_stream()
                            continue
                        case AwaitsYes():
                            awaits_yes = True
                            continue
                        case TextChunk(text):
                            pending_text += text
                            status = ""
                        # Working: nothing to show, so the wheel stays; it only
                        # changes what it says (see activity_label).

                    current_time = time.monotonic()
                    if current_time - last_flush_time >= STREAM_FLUSH_INTERVAL:
                        flush_text()
                        last_flush_time = current_time

                flush_text()
            finally:
                # A stream left half read (the reader stopped) closes its connection
                # now, not whenever the garbage collector gets to it: that is what
                # tells the backend to stop writing the answer.
                close = getattr(stream_coro, "aclose", None)
                if close is not None:
                    await close()

        # The answer is read by a task of its own, so that "Спри" cancels exactly
        # that and nothing else; cancelling the task of this handler could not be
        # told from the window going away.
        self._stream_task = asyncio.ensure_future(read_stream())
        try:
            await self._stream_task
        except asyncio.CancelledError:
            flush_text()
            if asyncio.current_task().cancelling():
                # Not "Спри": this very handler is being cancelled.
                raise
        except Exception as ex:
            if isinstance(ex, (StreamError, APIError, httpx.TransportError)):
                logger.error("Chat request failed: %r", ex)
            else:
                logger.exception("Unexpected streaming error")
            flush_text()
            error_text = describe_error(ex)
            chat_message.finalize_with_error(error_text)
            # After a StreamError the backend already has the user's turn, so
            # putting it back in the input would only invite a duplicate. What was
            # typed while the answer was awaited is not written over: the message that
            # failed stands on the screen with its "Опитай отново".
            if (
                fallback_user_text
                and not isinstance(ex, StreamError)
                and not (self.input_field.value or "").strip()
            ):
                self._set_input(fallback_user_text)
        else:
            if awaits_yes and not self._stop_generation:
                chat_message.show_yes_buttons()
        finally:
            self._stream_task = None
            stream_open = False
            chat_message.hide_activity_indicator()
            if activity_task:
                activity_task.cancel()
            # Exactly one full-view update for the finished message.
            safe_update(self)
            if self.page_ref is not None:
                self.page_ref.run_task(self._scroll_after_layout)
        return error_text

    async def send_message_click(self, e):
        """Send what is in the field, in the mode chosen for it.

        Nothing is sent while an answer is written or when the field is empty; for a
        text over the limit of the backend a file is offered instead.
        """
        if self._is_streaming or self._emptying == self.session_id:
            # A response is already being streamed - ignore double submits. Or the
            # conversation is on its way to the archive: the text waits in the field.
            return

        text = (self.input_field.value or "").strip()
        if not text:
            return
        if estimate_message_tokens(text) > MESSAGE_TOKEN_LIMIT:
            # The backend would refuse it; a file is what a text this long should be.
            await self._offer_file_instead_of_message(text)
            return

        # Only the length: what the user writes does not belong in the log.
        logger.info(
            "Chat %s: message sent (%d characters).", self.session_id[:8], len(text)
        )
        self._set_input("")
        # The mode is for this one message (views.chat_modes).
        options = {**self._chat_options(), **self._mode_options()}
        self.clear_mode()
        safe_update(self, self.input_field)
        self._focus_input()
        await self._send_turn(text, options, fallback_user_text=text)

    async def send_answer(self, message, word: str) -> None:
        """A button under the last answer: ``word`` is the next message.

        "Да" / "Не" under an answer that waits for one of them (Ф1), "още" under one
        from the books (Ф4, "Още от книгата"). The field keeps what the person was
        writing, and a mode chosen for the next message stays for it: the button is an
        answer, not that message. A button under an answer that is no longer the last
        one only goes away - the question it answered is over.
        """
        if self._is_streaming or self._emptying == self.session_id:
            return
        if message is not self._last_assistant_msg:
            message.hide_yes_buttons()
            message.set_regenerate_visible(False)
            return
        # Which button, not what the person wrote: the words are the code's own.
        logger.info(
            "Chat %s: the word of a button sent (%s).", self.session_id[:8], word
        )
        await self._send_turn(word, self._chat_options())

    def _known_end(self) -> str | None:
        """The id of the last message the backend is known to have; ``None``: not known."""
        if self._tail_id is not None:
            return self._tail_id
        last = self._last_assistant_msg
        if last is None:
            return None
        return last.failed_turn.before if last.failed_turn else last.message_id

    async def _send_turn(
        self,
        text: str,
        options: dict,
        fallback_user_text="",
        before: str | None = None,
    ):
        """Send ``text`` as the person's next message and stream the answer under it.

        ``fallback_user_text`` goes back into the field when the message did not reach
        the backend; a button leaves the field alone. ``before`` is the last stored
        message, when the caller knows it better than the screen (a message sent again).
        """
        self._is_streaming = True
        self._stop_generation = False
        session_id = self.session_id
        if before is None:
            before = self._known_end()
        self._set_streaming_ui(True)

        if self._last_assistant_msg:
            self._last_assistant_msg.set_regenerate_visible(False)
            self._last_assistant_msg.hide_yes_buttons()

        question = self.add_message("user", text, notify=False, created_at=now())
        chat_message = self.add_message("assistant", "", notify=False, created_at=now())
        safe_update(self)
        self.scroll_to_bottom()

        stopped = False
        error = None
        try:
            # The answer is about the code as it is now (views.chat_project).
            await self._read_project_again(session_id)
            if self._stop_generation:
                # "Спри", or another chat was opened, while the code was read: nothing
                # was sent, and nothing is.
                stopped = True
                if session_id != self.session_id and fallback_user_text:
                    self._keep_unsent(session_id, fallback_user_text)
                return
            error = await self._stream_response(
                chat_message,
                self.api_client.stream_chat(
                    session_id=session_id, content=text, **options
                ),
                fallback_user_text,
            )
            stopped = error is None and self._stop_generation
        finally:
            self._is_streaming = False
            self._stop_generation = False
            self._set_streaming_ui(False)
            if session_id == self.session_id:
                self._last_assistant_msg = chat_message
                self._last_assistant_row = chat_message.row
                chat_message.set_regenerate_visible(True)
                if stopped:
                    # The backend never stores a half-written answer.
                    chat_message.show_stopped_note()
                if stopped or error is not None:
                    # The backend may not have the message: "Опитай отново" asks first.
                    chat_message.failed_turn = FailedTurn(
                        text, options, fallback_user_text, question.row, before
                    )
                # The turn added messages the screen has no ids for (views.chat_paired).
                self._forget_tail(text)
                # A "да" may have started a task of the server (views.chat_task).
                self._start_task_watch()
                # "Закачи книгата …" pins a book by words (views.chat_book).
                self._refresh_book()
            # Also when another chat was opened meanwhile: its history may have come
            # while this answer was still being closed.
            self._reload_if_waiting()
        if error is None and not stopped and session_id == self.session_id:
            await self._learn_answer_id(chat_message, session_id, text)

    async def _learn_answer_id(
        self, chat_message, session_id: str, question: str | None
    ) -> None:
        """The id of the answer just stored, for its 👍/👎 (P167).

        The stream does not say it: it is the newest message of the conversation, read
        right after the turn, when the one before it is the question just sent (a turn
        from Telegram in between, or an answer that was not stored, leaves the thumbs
        off rather than on the wrong answer). ``question`` is ``None`` for a
        regenerated answer, whose question was stored before.
        """
        try:
            page = await self.api_client.get_messages(session_id, limit=2)
        except Exception as e:
            logger.warning(
                "Chat %s: the id of the new answer was not read: %s",
                session_id[:8],
                e,
                exc_info=is_unexpected(e),
            )
            return
        if session_id != self.session_id or not page:
            return
        answer = page[-1]
        if answer.role != "assistant" or not answer.id:
            return
        before = page[-2] if len(page) > 1 else None
        if before is None or before.role != "user":
            return
        if question is not None and (before.content or "") != question:
            return
        chat_message.set_message_id(answer.id)
        if question is None:
            self._know_regenerated(answer.id)

    async def regenerate_last(self, *_args):
        """ "Опитай отново" under the last answer: write it again.

        Under a message that failed or was stopped the backend is asked first what it
        has of it (``_failed_turn_is_stored``): the regeneration answers the last stored
        message, and when this one never arrived that is the one before it, whose good
        answer would be replaced.
        """
        if self._is_streaming or self._checking_turn:
            return
        if self._emptying == self.session_id:
            return
        if not self._last_assistant_msg or not self._last_assistant_row:
            return
        if self._last_assistant_row not in self.chat_list.controls:
            return
        if self._last_assistant_msg.failed_turn is not None:
            if not await self._failed_turn_is_stored(self._last_assistant_msg):
                return

        self._is_streaming = True
        self._stop_generation = False
        session_id = self.session_id
        logger.info("Chat %s: the last answer is regenerated.", session_id[:8])

        previous_msg = self._last_assistant_msg
        previous_row = self._last_assistant_row
        position = self.chat_list.controls.index(previous_row)

        previous_msg.set_regenerate_visible(False)
        # The new answer says for itself whether it waits for "да"; the old one gets its
        # buttons back with itself, when the backend keeps it (a failed regeneration).
        previous_awaits_yes = previous_msg.awaits_yes
        previous_msg.hide_yes_buttons()
        self.chat_list.controls.remove(previous_row)
        self._last_assistant_msg = None
        self._last_assistant_row = None

        chat_message = None
        error = None
        try:
            self._set_streaming_ui(True)
            chat_message = self.add_message(
                "assistant", "", notify=False, created_at=now()
            )
            safe_update(self)
            self.scroll_to_bottom()
            error = await self._stream_response(
                chat_message,
                self.api_client.regenerate_chat(
                    session_id=session_id, **self._chat_options()
                ),
            )
        finally:
            # "Стоп" ends the stream without an error, but the backend replaces
            # the stored answer only after a complete new one - an interrupted
            # regeneration leaves the old one in the history.
            stopped = self._stop_generation
            self._is_streaming = False
            self._stop_generation = False
            self._set_streaming_ui(False)
            if session_id == self.session_id:
                if error is not None or stopped or chat_message is None:
                    # The backend kept the old answer, and its id.
                    self._restore_previous_answer(
                        chat_message, previous_msg, previous_row, position
                    )
                    if previous_awaits_yes:
                        previous_msg.show_yes_buttons()
                    if error is not None:
                        show_snackbar(self.page_ref, error)
                    elif stopped:
                        show_snackbar(
                            self.page_ref,
                            "Регенерацията е спряна — предишният отговор е запазен.",
                            success=True,
                        )
                else:
                    # A new answer has a new id (views.chat_paired).
                    self._forget_tail()
                    self._last_assistant_msg = chat_message
                    self._last_assistant_row = chat_message.row
                    chat_message.set_regenerate_visible(True)
            self._reload_if_waiting()
        if (
            error is None
            and not stopped
            and chat_message is not None
            and session_id == self.session_id
        ):
            await self._learn_answer_id(chat_message, session_id, None)

    async def _failed_turn_is_stored(self, failed) -> bool:
        """``True`` when the message of a failed turn is stored and has no answer.

        Only then is there something to regenerate. In the other cases what is needed is
        done here: a message the backend does not have is sent again, an answer that was
        written after all is drawn. When the backend does not answer the question,
        everything stays as it is.
        """
        turn: FailedTurn = failed.failed_turn
        session_id = self.session_id
        self._checking_turn = True
        failed.set_regenerate_visible(False)
        failed.show_activity_indicator(ACTIVITY_CHECKING_TEXT)
        try:
            page = await self.api_client.get_messages(session_id, limit=CHECK_PAGE_SIZE)
        except Exception as ex:
            logger.error(
                "Chat %s: could not check whether the message was stored: %s",
                session_id[:8],
                ex,
                exc_info=is_unexpected(ex),
            )
            if failed is self._last_assistant_msg and not self._is_streaming:
                failed.set_regenerate_visible(True)
                show_snackbar(self.page_ref, describe_error(ex))
            return False
        finally:
            self._checking_turn = False
            failed.hide_activity_indicator()
        # Another chat was opened or another message sent while the backend answered.
        if failed is not self._last_assistant_msg or self._is_streaming:
            return False

        stored = stored_part(page, turn)
        logger.info(
            "Chat %s: the message that failed is sent again; the backend has: %s.",
            session_id[:8],
            stored.name.lower(),
        )
        if turn.fallback and (self.input_field.value or "").strip() == turn.text:
            # The failure put it back into the field; from here on it would be sent twice.
            self._set_input("")
            safe_update(self, self.input_field)
        if stored is Stored.QUESTION:
            return True
        if stored is Stored.ANSWER:
            await self.load_history()
            if failed is self._last_assistant_msg:
                # The history did not come: the button is still the way to it.
                failed.set_regenerate_visible(True)
            return False
        await self._send_again(failed, turn)
        return False

    def _unsent_message(self, messages: list):
        """The failed message on the screen that ``messages`` of the backend lack.

        It is nowhere else, so a history that is drawn keeps it (``_keep_on_screen``).
        ``None``: there is none, or the backend has it after all.
        """
        last = self._last_assistant_msg
        if last is None or last.failed_turn is None:
            return None
        stored = stored_part(messages, last.failed_turn)
        return last if stored is Stored.NOTHING else None

    def _keep_on_screen(self, failed) -> None:
        """Leave "Опитай отново" with a message that was not sent, below the history."""
        if self._last_assistant_msg is not None:
            self._last_assistant_msg.set_regenerate_visible(False)
        self._last_assistant_msg = failed
        self._last_assistant_row = failed.row
        failed.set_regenerate_visible(True)

    async def _send_again(self, failed, turn: FailedTurn) -> None:
        """Send a message the backend never got, in the place of the attempt that failed."""
        for row in (turn.question_row, failed.row):
            if row in self.chat_list.controls:
                self.chat_list.controls.remove(row)
        self._last_assistant_msg = None
        self._last_assistant_row = None
        # The mode belongs to the message; the model is what the conversation has now.
        options = {k: v for k, v in turn.options.items() if k != "use_paid"}
        await self._send_turn(
            turn.text,
            {**options, **self._chat_options()},
            fallback_user_text=turn.fallback,
            before=turn.before,
        )

    def _reload_if_waiting(self) -> None:
        """Read the history again if one came while the answer was written (``load_history``)."""
        if self._reload_after_turn and self.page_ref is not None:
            self._reload_after_turn = False
            self._load_task = self.page_ref.run_task(self.load_history)

    def _restore_previous_answer(
        self, failed_message, previous_msg, previous_row, position
    ):
        """Put the replaced answer back after a failed regeneration.

        The backend swaps the stored answer only once a complete new one exists,
        so after a failure the previous reply is still the one in the history.
        """
        if failed_message is not None and failed_message.row in self.chat_list.controls:
            self.chat_list.controls.remove(failed_message.row)
        if previous_row not in self.chat_list.controls:
            self.chat_list.controls.insert(
                min(position, len(self.chat_list.controls)), previous_row
            )
        self._last_assistant_msg = previous_msg
        self._last_assistant_row = previous_row
        previous_msg.set_regenerate_visible(True)
        safe_update(self)

    async def stop_generation_click(self, e):
        """ "Спри": stop reading the answer that is being written."""
        logger.info("Chat %s: generation stopped by the user.", self.session_id[:8])
        self._stop_generation = True
        self._cancel_stream()
        self.stop_btn.disabled = True
        safe_update(self, self.stop_btn)
