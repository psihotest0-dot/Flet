"""The book the conversation is pinned to (plan item R4 of the backend, 2026-11-29).

While a book is pinned, the backend searches only that book of the library - for every
question of the conversation, not only when the message names it. The owner chose a button
and words: the menu of the modes has "Закачи книга" (a list of the books with a search box),
the chip "📌 <книга>" above the input says which one is pinned and its cross unpins it, and
the words of the chat ("закачи книгата …", "откачи книгата", ``/pin`` in Telegram) change
the same pin on the backend. So the view reads the pin again when a conversation opens,
after every turn and when the other channel wrote to the open conversation.

``ChatBookMixin`` is a part of ``ChatView``: it works on the state ``ChatView.__init__``
creates - ``session_id``, ``api_client``, ``page_ref``, ``book_row`` and ``pinned_book``.
"""

from __future__ import annotations

import logging

import flet as ft

from api.errors import APIError
from api.models import IngestedFile, SessionBook
from views import theme
from views.ui_utils import (
    close_dialog,
    describe_error,
    is_unexpected,
    open_dialog,
    safe_update,
    show_snackbar,
)

logger = logging.getLogger(__name__)

# The label of the item of the menu (views.chat_modes).
PIN_BOOK_LABEL = "Закачи книга"
# How many books the list shows at once: the search box narrows it.
BOOK_LIST_LIMIT = 200
BOOK_CHIP_TOOLTIP = (
    "Лили търси само в тази книга — за всеки въпрос в този разговор. "
    "Кръстчето я откача и търсенето е пак в цялата библиотека."
)


def searchable_books(files: list[IngestedFile]) -> list[IngestedFile]:
    """The files of the library a conversation can be pinned to, by name.

    Only the processed ones the search can find: the backend refuses any other, and a
    file processed into nothing ("has_embeddings" false) has no passage to search.
    """
    books = [
        f
        for f in files
        if f.id
        and f.file_name
        and f.status == "completed"
        and f.has_embeddings is not False
    ]
    return sorted(books, key=lambda f: (f.file_name or "").casefold())


def books_matching(books: list[IngestedFile], text: str) -> list[IngestedFile]:
    """The books whose name holds every word of ``text`` (any case)."""
    words = text.casefold().split()
    return [b for b in books if all(w in (b.file_name or "").casefold() for w in words)]


class ChatBookMixin:
    """The pinned book of ``ChatView``: its chip, the list to pick one, the unpin."""

    def _build_book_row(self) -> ft.Row:
        """The row of the chip of the pinned book (hidden while none is pinned)."""
        self.pinned_book: SessionBook | None = None
        return ft.Row(spacing=6, visible=False)

    async def load_book(self, *_args) -> None:
        """Read the book of the open conversation and show it."""
        session_id = self.session_id
        try:
            book = await self.api_client.get_session_book(session_id)
        except Exception as e:
            # Not worth a message: the chat works without the chip, and the next turn
            # reads the pin again. A backend without the endpoint says 404.
            logger.warning(
                "Failed to read the pinned book of chat %s: %s",
                session_id[:8],
                e,
                exc_info=is_unexpected(e),
            )
            return
        if not self._is_open(session_id):
            return
        self.pinned_book = book
        self._render_book()

    def _refresh_book(self) -> None:
        """Read the pin again in the background (the words of a turn may have changed it)."""
        if self.page_ref is not None:
            self.page_ref.run_task(self.load_book)

    def _forget_book(self) -> None:
        """Another conversation: its pin is read when it opens."""
        self.pinned_book = None
        self._render_book()

    def _render_book(self) -> None:
        """Draw the chip of the pinned book; no book, no row."""
        book = self.pinned_book
        if book is None:
            self.book_row.controls = []
        else:
            self.book_row.controls = [
                ft.Chip(
                    label=ft.Text(f"📌 {book.file_name}", size=12),
                    leading=ft.Icon(ft.Icons.PUSH_PIN, size=16, color=theme.ACCENT),
                    tooltip=BOOK_CHIP_TOOLTIP,
                    delete_icon_tooltip="Откачи книгата",
                    on_delete=self.on_book_unpin,
                )
            ]
        self.book_row.visible = book is not None
        safe_update(self, self.book_row)

    async def on_book_unpin(self, e=None) -> None:
        """The cross of the chip: the search is in the whole library again."""
        session_id = self.session_id
        try:
            await self.api_client.unpin_session_book(session_id)
        except Exception as ex:
            logger.error(
                "Failed to unpin the book of chat %s: %s",
                session_id[:8],
                ex,
                exc_info=is_unexpected(ex),
            )
            show_snackbar(
                self.page_ref, f"Книгата не беше откачена. {describe_error(ex)}"
            )
            return
        if self._is_open(session_id):
            self.pinned_book = None
            self._render_book()
        show_snackbar(
            self.page_ref,
            "Книгата е откачена — търся в цялата библиотека.",
            success=True,
        )

    def on_pin_book_click(self, e=None) -> None:
        """The item of the menu: read the books and show the list."""
        if self.page_ref is not None:
            self.page_ref.run_task(self.open_book_picker)

    async def open_book_picker(self, *_args) -> None:
        """The list of the books of the library, with a search box; a click pins one."""
        try:
            books = searchable_books(await self.api_client.list_files())
        except Exception as ex:
            logger.error(
                "Failed to read the library for the pin: %s",
                ex,
                exc_info=is_unexpected(ex),
            )
            show_snackbar(
                self.page_ref, f"Списъкът с книгите не се прочете. {describe_error(ex)}"
            )
            return
        if not books:
            show_snackbar(
                self.page_ref,
                "В библиотеката още няма обработена книга (раздел „Файлове“).",
            )
            return
        session_id = self.session_id
        listing = ft.ListView(height=360, spacing=0)
        field = ft.TextField(
            label="Търси по име",
            autofocus=True,
            prefix_icon=ft.Icons.SEARCH,
        )
        count = ft.Text("", size=12, color=theme.MUTED)
        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Закачи книга към този разговор"),
            content=ft.Container(
                ft.Column(
                    [
                        ft.Text(
                            "Докато книгата е закачена, Лили търси само в нея — за всеки "
                            "въпрос. Откачаш я с кръстчето до името ѝ над полето за писане.",
                            size=12,
                        ),
                        field,
                        count,
                        listing,
                    ],
                    tight=True,
                    spacing=8,
                ),
                width=520,
            ),
            actions=[ft.TextButton("Отказ", on_click=lambda _: close_dialog(dialog))],
            actions_alignment=ft.MainAxisAlignment.END,
        )

        def show(_=None) -> None:
            found = books_matching(books, field.value or "")
            shown = found[:BOOK_LIST_LIMIT]
            pinned_id = self.pinned_book.file_id if self.pinned_book else None
            listing.controls = [
                ft.ListTile(
                    title=ft.Text(b.file_name or "", size=13),
                    leading=ft.Icon(
                        ft.Icons.PUSH_PIN if b.id == pinned_id else ft.Icons.MENU_BOOK,
                        size=18,
                    ),
                    dense=True,
                    data=b.id,
                    on_click=lambda e, b=b: self.page_ref.run_task(
                        self._pin_book, dialog, session_id, b
                    ),
                )
                for b in shown
            ]
            more = len(found) - len(shown)
            count.value = (
                f"{len(found)} книги" + (f" (показани {len(shown)})" if more else "")
                if found
                else "Няма книга с това име."
            )
            safe_update(dialog, listing, count)

        field.on_change = show
        show()
        open_dialog(self.page_ref, dialog)

    async def _pin_book(
        self, dialog: ft.AlertDialog, session_id: str, book: IngestedFile
    ) -> None:
        """Pin ``book`` to the conversation the list was opened for."""
        try:
            pinned = await self.api_client.pin_session_book(session_id, book.id or "")
        except Exception as ex:
            if isinstance(ex, APIError) and ex.status == 404:
                logger.warning("The book %s cannot be pinned any more.", book.id)
                message = "Книгата вече я няма или още не е обработена."
            else:
                logger.error(
                    "Failed to pin book %s: %s", book.id, ex, exc_info=is_unexpected(ex)
                )
                message = f"Книгата не беше закачена. {describe_error(ex)}"
            show_snackbar(self.page_ref, message)
            return
        close_dialog(dialog)
        if self._is_open(session_id):
            self.pinned_book = pinned
            self._render_book()
        show_snackbar(
            self.page_ref,
            f"📌 Закачих „{pinned.file_name}“ — търся само в нея.",
            success=True,
        )
