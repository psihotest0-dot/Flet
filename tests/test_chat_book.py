"""The book pinned to the conversation (R4, 2026-11-29): the menu item, the list, the chip, the unpin."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft
import pytest

from api.errors import APIError
from api.models import IngestedFile, SessionBook
from api.stream import TextChunk
from state.settings import Settings, save_settings
from views.chat import ChatView
from views.chat_book import (
    BOOK_LIST_LIMIT,
    PIN_BOOK_LABEL,
    books_matching,
    searchable_books,
)

CHAT_1 = "11111111-1111-1111-1111-111111111111"
CHAT_2 = "22222222-2222-2222-2222-222222222222"
SENECA = SessionBook(file_id="f-1", file_name="Сенека - Писма.pdf")


def seed() -> None:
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


def make_view(mock_page, mock_api_client) -> ChatView:
    seed()
    view = ChatView(mock_page, mock_api_client)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()
    return view


def book_file(name: str, status: str = "completed", **kw) -> IngestedFile:
    return IngestedFile(id=f"id-{name}", file_name=name, status=status, **kw)


def snackbars():
    return patch("views.chat_book.show_snackbar")


def chip_text(view: ChatView) -> str | None:
    if not view.book_row.visible:
        return None
    return view.book_row.controls[0].label.value


def opened_dialog(mock_page) -> ft.AlertDialog:
    dialogs = [
        c.args[0]
        for c in mock_page.show_dialog.call_args_list
        if isinstance(c.args[0], ft.AlertDialog)
    ]
    assert dialogs, "a dialog was opened"
    return dialogs[-1]


def listed(dialog: ft.AlertDialog) -> list[str]:
    listing = dialog.content.content.controls[3]
    return [tile.title.value for tile in listing.controls]


def test_only_processed_books_with_passages_are_offered_by_name():
    files = [
        book_file("Сенека - Писма.pdf"),
        book_file("Нова.pdf", status="pending"),
        book_file("Празна.pdf", has_embeddings=False),
        book_file("Дао дъ дзин.pdf", has_embeddings=True),
        IngestedFile(id=None, file_name="Без id.pdf", status="completed"),
    ]
    assert [b.file_name for b in searchable_books(files)] == [
        "Дао дъ дзин.pdf",
        "Сенека - Писма.pdf",
    ]


def test_the_search_box_needs_every_word_in_any_case():
    books = [book_file("Python Cookbook.pdf"), book_file("Python Crash Course.pdf")]
    assert [b.file_name for b in books_matching(books, "python COOK")] == [
        "Python Cookbook.pdf"
    ]
    assert len(books_matching(books, "")) == 2
    assert books_matching(books, "сенека") == []


@pytest.mark.asyncio
async def test_the_pinned_book_is_shown_and_none_hides_the_chip(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    assert view.book_row.visible is False

    mock_api_client.get_session_book = AsyncMock(return_value=SENECA)
    await view.load_book()
    assert chip_text(view) == "📌 Сенека - Писма.pdf"
    mock_api_client.get_session_book.assert_awaited_with(CHAT_1)

    mock_api_client.get_session_book = AsyncMock(return_value=None)
    await view.load_book()
    assert chip_text(view) is None


@pytest.mark.asyncio
async def test_an_answer_for_another_chat_or_a_failure_changes_nothing(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)

    async def switched(_session):
        view.session_id = CHAT_2
        return SENECA

    mock_api_client.get_session_book = AsyncMock(side_effect=switched)
    await view.load_book()
    assert chip_text(view) is None, "the answer was for the chat that was left"

    view.session_id = CHAT_1
    mock_api_client.get_session_book = AsyncMock(side_effect=APIError(404, "no"))
    await view.load_book()
    assert chip_text(view) is None


@pytest.mark.asyncio
async def test_the_cross_unpins_the_book(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    view.pinned_book = SENECA
    view._render_book()
    mock_api_client.unpin_session_book = AsyncMock()

    with snackbars() as snack:
        await view.on_book_unpin(None)

    mock_api_client.unpin_session_book.assert_awaited_once_with(CHAT_1)
    assert chip_text(view) is None
    assert "цялата библиотека" in snack.call_args.args[1]


@pytest.mark.asyncio
async def test_a_failed_unpin_keeps_the_chip(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    view.pinned_book = SENECA
    view._render_book()
    mock_api_client.unpin_session_book = AsyncMock(side_effect=APIError(500, "грешка"))

    with snackbars() as snack:
        await view.on_book_unpin(None)

    assert chip_text(view) == "📌 Сенека - Писма.pdf"
    assert "не беше откачена" in snack.call_args.args[1]


def test_the_menu_item_opens_the_list(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    item = view.mode_menu.items[-1]
    assert item.content == PIN_BOOK_LABEL

    item.on_click(None)

    assert mock_page.run_task.call_args.args[0] == view.open_book_picker


@pytest.mark.asyncio
async def test_the_list_offers_the_books_and_a_click_pins_one(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.list_files = AsyncMock(
        return_value=[
            book_file("Сенека - Писма.pdf"),
            book_file("Python Cookbook.pdf"),
            book_file("Нова.pdf", status="pending"),
        ]
    )
    mock_api_client.pin_session_book = AsyncMock(
        return_value=SessionBook(
            file_id="id-Python Cookbook.pdf", file_name="Python Cookbook.pdf"
        )
    )

    await view.open_book_picker()

    dialog = opened_dialog(mock_page)
    assert dialog.open
    assert listed(dialog) == ["Python Cookbook.pdf", "Сенека - Писма.pdf"]

    field = dialog.content.content.controls[1]
    field.value = "сен"
    field.on_change(None)
    assert listed(dialog) == ["Сенека - Писма.pdf"]
    field.value = "марк"
    field.on_change(None)
    assert listed(dialog) == []
    assert dialog.content.content.controls[2].value == "Няма книга с това име."

    with snackbars() as snack:
        await view._pin_book(dialog, CHAT_1, book_file("Python Cookbook.pdf"))

    mock_api_client.pin_session_book.assert_awaited_once_with(
        CHAT_1, "id-Python Cookbook.pdf"
    )
    assert dialog.open is False
    assert chip_text(view) == "📌 Python Cookbook.pdf"
    assert "Закачих „Python Cookbook.pdf“" in snack.call_args.args[1]


@pytest.mark.asyncio
async def test_a_click_in_the_list_runs_the_pin(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.list_files = AsyncMock(return_value=[book_file("Сенека.pdf")])
    await view.open_book_picker()
    dialog = opened_dialog(mock_page)
    tile = dialog.content.content.controls[3].controls[0]

    tile.on_click(None)

    task = mock_page.run_task.call_args.args
    assert task[0] == view._pin_book
    assert task[1] is dialog
    assert task[2] == CHAT_1
    assert task[3].file_name == "Сенека.pdf"


@pytest.mark.asyncio
async def test_a_long_library_shows_a_part_and_says_how_much(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.list_files = AsyncMock(
        return_value=[
            book_file(f"Книга {i:03}.pdf") for i in range(BOOK_LIST_LIMIT + 5)
        ]
    )
    await view.open_book_picker()
    dialog = opened_dialog(mock_page)
    assert len(listed(dialog)) == BOOK_LIST_LIMIT
    assert dialog.content.content.controls[2].value == (
        f"{BOOK_LIST_LIMIT + 5} книги (показани {BOOK_LIST_LIMIT})"
    )


@pytest.mark.asyncio
async def test_a_book_gone_meanwhile_is_said_and_the_list_stays(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    dialog = ft.AlertDialog(open=True)
    mock_api_client.pin_session_book = AsyncMock(
        side_effect=APIError(404, "file not found")
    )

    with snackbars() as snack:
        await view._pin_book(dialog, CHAT_1, book_file("Сенека.pdf"))

    assert dialog.open is True
    assert chip_text(view) is None
    assert "вече я няма" in snack.call_args.args[1]


@pytest.mark.asyncio
async def test_a_pin_for_a_chat_that_was_left_does_not_draw_here(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)
    view.session_id = CHAT_2
    mock_api_client.pin_session_book = AsyncMock(return_value=SENECA)

    with snackbars():
        await view._pin_book(ft.AlertDialog(open=True), CHAT_1, book_file("Сенека.pdf"))

    mock_api_client.pin_session_book.assert_awaited_once_with(CHAT_1, "id-Сенека.pdf")
    assert chip_text(view) is None


@pytest.mark.asyncio
async def test_an_empty_library_or_a_failure_opens_no_list(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    for files in (
        AsyncMock(return_value=[book_file("Нова.pdf", status="pending")]),
        AsyncMock(side_effect=APIError(500, "грешка")),
    ):
        mock_api_client.list_files = files
        with snackbars() as snack:
            await view.open_book_picker()
        snack.assert_called_once()
    assert not [
        c
        for c in mock_page.show_dialog.call_args_list
        if isinstance(c.args[0], ft.AlertDialog)
    ]


@pytest.mark.asyncio
async def test_the_pin_is_read_again_after_a_turn_and_forgotten_in_another_chat(
    mock_page, mock_api_client
):
    view = make_view(mock_page, mock_api_client)

    async def stream(**_kwargs):
        yield TextChunk("📌 Закачих …")

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    view.input_field.value = "закачи книгата сенека"
    await view.send_message_click(None)
    assert view.load_book in [c.args[0] for c in mock_page.run_task.call_args_list]

    view.pinned_book = SENECA
    view._render_book()
    view._activate_session(CHAT_2)
    assert chip_text(view) is None
    assert view.load_book in [c.args[0] for c in mock_page.run_task.call_args_list[-3:]]
