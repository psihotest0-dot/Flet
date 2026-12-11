"""The archive of the conversations (P107): "Изтрий" keeps a conversation here.

``ChatArchiveMixin`` is the part of ``ChatView`` behind the button "Архив на разговорите":
a dialog with the archived conversations, newest first (``APIClient.list_archive``), where
each one can be read (its messages, read only) or deleted for good. Nothing here writes
into a conversation: the backend refuses new messages in an archived one.

It is a part of ``ChatView`` and not a class of its own: it works on ``api_client``,
``page_ref`` and ``display_name``, which ``ChatView.__init__`` creates.
"""

from __future__ import annotations

import logging

import flet as ft

from api.models import ArchivedConversation, Message
from state.settings import DEFAULT_DISPLAY_NAME
from views import theme
from views.ui_utils import (
    close_dialog,
    confirm_dialog,
    delete_on_backend,
    describe_error,
    is_unexpected,
    open_dialog,
    safe_update,
    show_snackbar,
)

logger = logging.getLogger(__name__)

# The keys of the answers to "Изтриване на чата" (views.chat.on_delete_chat_click).
TO_ARCHIVE = "archive"
DELETE_FOR_GOOD = "delete"

# The most messages of an archived conversation the reader shows (the backend's page).
ARCHIVE_READ_LIMIT = 200
ARCHIVE_EMPTY_TEXT = "Архивът е празен: тук отиват разговорите, изтрити с „В архива“."
UNNAMED_TEXT = "Без име"


def archive_title(conversation: ArchivedConversation) -> str:
    """The name of an archived conversation as the list shows it."""
    return conversation.name.strip() or UNNAMED_TEXT


def archive_subtitle(conversation: ArchivedConversation) -> str:
    """The line under the name: the day of the last message, how many, and how it began."""
    day = conversation.last_message_at.astimezone().strftime("%d.%m.%Y")
    count = conversation.messages
    line = f"{day} · {count} {'съобщение' if count == 1 else 'съобщения'}"
    first = " ".join(conversation.first_message.split())
    if first:
        line += f" · „{first}“"
    return line


def transcript(
    messages: list[Message], total: int, user_name: str = DEFAULT_DISPLAY_NAME
) -> str:
    """The messages of an archived conversation as plain text, oldest first.

    The person's messages are under ``user_name``, the name the chat shows them with
    (Ф7 а): an archived conversation reads as it did when it was open.
    """
    parts = []
    if total > len(messages):
        parts.append(f"(Показани са последните {len(messages)} от {total} съобщения.)")
    for m in messages:
        who = user_name if m.role == "user" else "Лили"
        parts.append(f"{who}: {(m.content or '').strip()}")
    return "\n\n".join(parts)


class ChatArchiveMixin:
    """The dialog of the archive and what its buttons do."""

    async def on_archive_click(self, e=None) -> None:
        """Open the archive: the archived conversations, newest first."""
        try:
            conversations = await self.api_client.list_archive()
        except Exception as ex:
            logger.error(
                "Failed to list the archive: %s", ex, exc_info=is_unexpected(ex)
            )
            show_snackbar(
                self.page_ref, f"Архивът не можа да се зареди. {describe_error(ex)}"
            )
            return

        rows = ft.ListView(spacing=4, height=420, width=560)
        empty = ft.Text(ARCHIVE_EMPTY_TEXT, visible=not conversations)
        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Архив на разговорите"),
            content=ft.Column([empty, rows], tight=True),
            actions=[
                ft.TextButton("Затвори", on_click=lambda ev: close_dialog(dialog))
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )

        def row_of(conversation: ArchivedConversation) -> ft.ListTile:
            tile = ft.ListTile(
                title=ft.Text(archive_title(conversation)),
                subtitle=ft.Text(
                    archive_subtitle(conversation),
                    max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                trailing=ft.Row(
                    [
                        ft.IconButton(
                            icon=ft.Icons.VISIBILITY_OUTLINED,
                            tooltip="Прочети",
                            on_click=lambda ev: self.page_ref.run_task(
                                self._read_archived, conversation
                            ),
                        ),
                        ft.IconButton(
                            icon=ft.Icons.DELETE_FOREVER,
                            icon_color=theme.PROBLEM,
                            tooltip="Изтрий завинаги",
                            on_click=lambda ev: self.page_ref.run_task(
                                delete, conversation, tile
                            ),
                        ),
                    ],
                    tight=True,
                    spacing=0,
                ),
            )
            return tile

        async def delete(conversation: ArchivedConversation, tile: ft.ListTile) -> None:
            if await self._delete_archived_on_backend(conversation):
                rows.controls.remove(tile)
                empty.visible = not rows.controls
                safe_update(dialog, rows, empty)

        rows.controls = [row_of(c) for c in conversations]
        open_dialog(self.page_ref, dialog)

    async def _delete_archived_on_backend(
        self, conversation: ArchivedConversation
    ) -> bool:
        """Ask, then delete one archived conversation for good; ``True`` when it is gone."""
        confirmed = await confirm_dialog(
            self.page_ref,
            "Изтриване завинаги",
            f"„{archive_title(conversation)}“ ще бъде изтрит завинаги: "
            f"{conversation.messages} съобщения и резюмето им. Спомените не се пипат.",
            confirm_text="Изтрий завинаги",
        )
        if not confirmed:
            return False
        gone = await delete_on_backend(
            self.page_ref,
            lambda: self.api_client.delete_session(conversation.archive_id),
            "разговора",
            f"archived session {conversation.archive_id[:17]}",
        )
        if gone:
            show_snackbar(self.page_ref, "Разговорът е изтрит завинаги.", success=True)
        return gone

    async def _read_archived(self, conversation: ArchivedConversation) -> None:
        """Show the messages of an archived conversation, read only."""
        try:
            messages = await self.api_client.get_messages(
                conversation.archive_id, limit=ARCHIVE_READ_LIMIT
            )
        except Exception as ex:
            logger.error(
                "Failed to read archived session %s: %s",
                conversation.archive_id[:17],
                ex,
                exc_info=is_unexpected(ex),
            )
            show_snackbar(
                self.page_ref, f"Разговорът не можа да се прочете. {describe_error(ex)}"
            )
            return
        reader = ft.AlertDialog(
            title=ft.Text(archive_title(conversation)),
            content=ft.Column(
                [
                    ft.Text(
                        transcript(
                            messages,
                            conversation.messages,
                            self.display_name,
                        ),
                        selectable=True,
                    )
                ],
                scroll=ft.ScrollMode.AUTO,
                height=480,
                width=600,
            ),
            actions=[
                ft.TextButton("Затвори", on_click=lambda ev: close_dialog(reader))
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        open_dialog(self.page_ref, reader)
