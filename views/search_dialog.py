"""The dialog "Търсене в разговорите": the chats of the list and the archive.

The conversations are read once, when the dialog opens; after that each letter typed looks
in what was read (``views.conversation_search``), with nothing asked of the backend. A
click on a message shows it among the ones around it, over the list of what was found, so
the next one is a click away; a conversation of the list can be opened from there.

The words that are looked for and the texts found are the user's own: neither goes into
the log.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

import flet as ft

from api.client import APIClient
from state.chat_sessions import ChatSession
from views import theme
from views.chat_archive import archive_title
from views.conversation_search import (
    CONTEXT_MESSAGES,
    Conversation,
    Found,
    SearchedMessage,
    find_messages,
    is_query,
    marked,
    read_conversation,
    snippet,
)
from views.timeline import when_label
from views.ui_utils import (
    close_dialog,
    describe_error,
    is_mounted,
    is_unexpected,
    open_dialog,
    safe_update,
)

logger = logging.getLogger(__name__)

# How many conversations are read at a time.
READ_AT_ONCE = 4
# The most messages the list shows; the line above it says how many there are.
MAX_SHOWN = 50
DIALOG_WIDTH = 600
READING_TEXT = "Чета разговорите…"
FAILED_TEXT = "Разговорите не можаха да се прочетат."
# The found message in the reader, for the scroll to it (a ``ScrollKey``: the client finds
# no control by a plain one), and how long the client needs to lay the reader out first.
FOUND_KEY = "found-message"
READER_SETTLE_DELAY = 0.3


def counted(count: int, one: str, many: str) -> str:
    """ "1 разговор", "7 разговора"."""
    return f"{count} {one if count == 1 else many}"


def spans(pieces: list[tuple[str, bool]]) -> list[ft.TextSpan]:
    """The pieces of a text with what was looked for in bold and in the main colour."""
    found = ft.TextStyle(weight=ft.FontWeight.BOLD, color=theme.ACCENT)
    return [ft.TextSpan(text, style=found if hit else None) for text, hit in pieces]


class SearchDialog:
    """See the module. ``open_chat`` opens a chat of the list by its session id."""

    def __init__(
        self,
        page: ft.Page,
        api_client: APIClient,
        chats: list[ChatSession],
        user_name: str,
        open_chat: Callable[[str], Awaitable[None]],
    ):
        self.page = page
        self.api_client = api_client
        self.chats = chats
        self.user_name = user_name
        self._open_chat = open_chat
        self.conversations: list[Conversation] = []
        self._reading = True
        # Why something was not read (``None``: all of it was).
        self._failure: Exception | None = None
        self._task = None

        self.field = ft.TextField(
            label="Дума или няколко думи",
            prefix_icon=ft.Icons.SEARCH,
            autofocus=True,
            width=DIALOG_WIDTH,
            on_change=self._on_query_change,
        )
        self.ring = ft.ProgressRing(width=14, height=14, stroke_width=2)
        self.status = ft.Text("", size=12, color=theme.MUTED, expand=True)
        self.rows = ft.ListView(spacing=4, height=400, width=DIALOG_WIDTH)
        self.dialog = ft.AlertDialog(
            title=ft.Text("Търсене в разговорите"),
            content=ft.Column(
                [self.field, ft.Row([self.ring, self.status]), self.rows], tight=True
            ),
            actions=[
                ft.TextButton("Затвори", on_click=lambda e: close_dialog(self.dialog))
            ],
            actions_alignment=ft.MainAxisAlignment.END,
            on_dismiss=self._on_dismiss,
        )
        self._draw()

    def open(self) -> None:
        """Show the dialog and start reading the conversations."""
        open_dialog(self.page, self.dialog)
        self._task = self.page.run_task(self.read)

    def _on_dismiss(self, e=None) -> None:
        """Closed while it still reads: nobody waits for the rest."""
        if self._task is not None:
            self._task.cancel()

    # ------------------------------------------------------------------ reading
    async def read(self) -> None:
        """Read the chats of the list and the archive, a few at a time."""
        sources = [(chat.id, chat.name, False) for chat in self.chats]
        try:
            archive = await self.api_client.list_archive()
        except Exception as ex:
            logger.warning(
                "The search could not list the archive: %s",
                ex,
                exc_info=is_unexpected(ex),
            )
            self._failure = ex
        else:
            sources += [(c.archive_id, archive_title(c), True) for c in archive]

        gate = asyncio.Semaphore(READ_AT_ONCE)

        async def read_one(session_id: str, name: str, archived: bool):
            async with gate:
                try:
                    return await read_conversation(
                        self.api_client, session_id, name, archived
                    )
                except Exception as ex:
                    logger.warning(
                        "The search could not read conversation %s: %s",
                        session_id[:17],
                        ex,
                        exc_info=is_unexpected(ex),
                    )
                    self._failure = ex
                    return None

        read = await asyncio.gather(*(read_one(*source) for source in sources))
        self.conversations = [c for c in read if c is not None and c.messages]
        self._reading = False
        self._show()

    # -------------------------------------------------------------- the results
    def _on_query_change(self, e=None) -> None:
        """Each letter searches in what is read already, with no request."""
        self._show()

    def _show(self) -> None:
        """Draw what is found now and send it."""
        self._draw()
        safe_update(self.dialog, self.ring, self.status, self.rows)

    def _draw(self) -> None:
        """Put what is found for the typed words into the list (no update is sent)."""
        query = self.field.value or ""
        found = find_messages(self.conversations, query)
        self.rows.controls = [self._row(f, query) for f in found[:MAX_SHOWN]]
        self.ring.visible = self._reading
        self.status.value = self._status_text(query, len(found))
        self.status.color = theme.PROBLEM if self._nothing_read() else theme.MUTED

    def _nothing_read(self) -> bool:
        """Whether every conversation failed: then there is nothing to search in."""
        return (
            not self._reading and self._failure is not None and not self.conversations
        )

    def _status_text(self, query: str, found: int) -> str:
        """The line over the list: reading, how much is searched, how many found."""
        if self._reading:
            return READING_TEXT
        if self._nothing_read():
            return f"{FAILED_TEXT} {describe_error(self._failure)}"
        messages = sum(len(c.messages) for c in self.conversations)
        where = (
            f"{counted(messages, 'съобщение', 'съобщения')} от "
            f"{counted(len(self.conversations), 'разговор', 'разговора')}"
        )
        if not is_query(query):
            text = f"Търси се в {where}, заедно с архива."
        elif not found:
            text = f"Нищо не е намерено в {where}."
        elif found > MAX_SHOWN:
            text = f"Намерени: {found}. Показани са най-новите {MAX_SHOWN}."
        else:
            text = f"Намерени: {found}."
        if self._failure is not None:
            text += " Част от разговорите не можаха да се прочетат."
        if any(c.cut for c in self.conversations):
            text += " От най-дългите разговори се търси само в по-новата част."
        return text

    def _who_and_when(self, message: SearchedMessage) -> str:
        """ "Ти · вчера 14:05"."""
        who = self.user_name if message.by_user else "Лили"
        return f"{who} · {when_label(message.when)}" if message.when else who

    @staticmethod
    def _title(conversation: Conversation) -> str:
        """The name of the conversation, marked when it is in the archive."""
        return conversation.name + (" (архив)" if conversation.archived else "")

    def _row(self, found: Found, query: str) -> ft.ListTile:
        """One message that was found; a click shows it among the ones around it."""
        conversation = found.conversation
        return ft.ListTile(
            leading=ft.Icon(
                ft.Icons.INVENTORY_2_OUTLINED
                if conversation.archived
                else ft.Icons.CHAT_BUBBLE_OUTLINE,
                color=theme.MUTED,
            ),
            title=ft.Text(
                f"{self._title(conversation)} · {self._who_and_when(found.message)}",
                size=12,
                color=theme.MUTED,
            ),
            subtitle=ft.Text(
                spans=spans(snippet(found.message.text, query)),
                max_lines=3,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
            on_click=lambda e: self.show_found(found, query),
        )

    # --------------------------------------------------------- one that was found
    def _transcript(self, messages: tuple[SearchedMessage, ...]) -> str:
        """Messages as one text, to read and copy."""
        return "\n\n".join(f"{self._who_and_when(m)}\n{m.text}" for m in messages)

    def show_found(self, found: Found, query: str) -> None:
        """Show the message among the ones around it, scrolled to it."""
        conversation, index = found.conversation, found.index
        first = max(0, index - CONTEXT_MESSAGES)
        before = conversation.messages[first:index]
        after = conversation.messages[index + 1 : index + 1 + CONTEXT_MESSAGES]
        shown = len(before) + 1 + len(after)

        blocks: list[ft.Control] = []
        if shown < len(conversation.messages):
            blocks.append(
                ft.Text(
                    f"Показани са {shown} от {len(conversation.messages)} съобщения, "
                    "около намереното.",
                    size=12,
                    color=theme.MUTED,
                )
            )
        if before:
            blocks.append(ft.Text(self._transcript(before), selectable=True))
        blocks.append(
            ft.Container(
                ft.Text(
                    spans=[
                        ft.TextSpan(f"{self._who_and_when(found.message)}\n"),
                        *spans(marked(found.message.text, query)),
                    ],
                    selectable=True,
                ),
                key=ft.ScrollKey(FOUND_KEY),
                padding=10,
                border=ft.Border.all(1, theme.ACCENT),
                border_radius=8,
            )
        )
        if after:
            blocks.append(ft.Text(self._transcript(after), selectable=True))
        column = ft.Column(
            blocks,
            scroll=ft.ScrollMode.AUTO,
            height=460,
            width=DIALOG_WIDTH,
            spacing=14,
        )

        actions = [ft.TextButton("Обратно", on_click=lambda e: close_dialog(reader))]
        if not conversation.archived:
            actions.append(
                ft.TextButton(
                    "Отвори чата",
                    on_click=lambda e: self._leave_for(reader, conversation.session_id),
                )
            )
        reader = ft.AlertDialog(
            title=ft.Text(self._title(conversation)),
            content=column,
            actions=actions,
            actions_alignment=ft.MainAxisAlignment.END,
        )
        open_dialog(self.page, reader)
        self.page.run_task(self._scroll_to_found, column)

    async def _scroll_to_found(self, column: ft.Column) -> None:
        """Bring the message into view once the client has laid the text out."""
        await asyncio.sleep(READER_SETTLE_DELAY)
        if not is_mounted(column):
            return
        try:
            await column.scroll_to(scroll_key=FOUND_KEY, duration=0)
        except Exception as ex:  # noqa: BLE001
            logger.debug("The reader was not scrolled to the message: %s", ex)

    def _leave_for(self, reader: ft.AlertDialog, session_id: str) -> None:
        """Close both dialogs and open the chat."""
        close_dialog(reader)
        close_dialog(self.dialog)
        self.page.run_task(self._open_chat, session_id)
