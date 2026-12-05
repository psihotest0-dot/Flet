"""Lili's diary: the client, the helpers, the view and the tab."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import flet as ft
import httpx
import pytest
import respx
from helpers import tab_labels, tab_view

import main as main_module
from api.client import APIClient
from api.errors import APIError
from api.models import DiaryEntry
from views import diary as diary_module
from views import ui_utils as ui_utils_module
from views.diary import (
    CORRECTION_LABEL,
    EMPTY_TEXT,
    OLD_BACKEND_TEXT,
    PRAISE_LABEL,
    DiaryView,
    entries_label,
    entry_heading,
    kind_label,
)

USER_ID = "123e4567-e89b-12d3-a456-426614174000"
BASE = "http://localhost:8080"
ENTRY_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
CORRECTION = {
    "id": ENTRY_ID,
    "session_id": "s-1",
    "kind": "correction",
    "his_words": "не измисляй книги",
    "event": "Посочих книга, която я няма в библиотеката.",
    "lesson": "Да проверявам дали книгата я има, преди да я назова.",
    "created_at": "2026-12-05T12:05:00Z",
}
PRAISE = {
    "id": "5f3a9c1e-7b2d-4c8a-9e61-0d4b7a2c8f13",
    "session_id": "s-1",
    "kind": "praise",
    "his_words": "браво, точно така",
    "event": "Отговорих кратко и по същество.",
    "lesson": "Кратките отговори му харесват.",
    "created_at": "2026-12-04T09:00:00Z",
}


@pytest.fixture
def client():
    return APIClient(base_url=BASE, user_id=USER_ID)


# --------------------------------------------------------------------- client
@respx.mock
@pytest.mark.asyncio
async def test_the_diary_is_read_with_the_user_and_parsed(client):
    route = respx.get(f"{BASE}/diary").mock(
        return_value=httpx.Response(200, json=[CORRECTION, PRAISE])
    )

    entries = await client.list_diary()

    assert route.calls.last.request.headers["X-User-ID"] == USER_ID
    assert [e.kind for e in entries] == ["correction", "praise"]
    assert entries[0].his_words == "не измисляй книги"
    assert entries[0].created_at == datetime(2026, 12, 5, 12, 5, tzinfo=UTC)


@respx.mock
@pytest.mark.asyncio
async def test_an_older_backend_answers_404(client):
    respx.get(f"{BASE}/diary").mock(
        return_value=httpx.Response(404, text="404 page not found")
    )

    with pytest.raises(APIError) as exc_info:
        await client.list_diary()

    assert exc_info.value.status == 404


@respx.mock
@pytest.mark.asyncio
async def test_deleting_an_entry_sends_the_user_and_logs_the_id(client, caplog):
    route = respx.delete(f"{BASE}/diary/{ENTRY_ID}").mock(
        return_value=httpx.Response(204)
    )
    caplog.set_level(logging.INFO, logger="api.client")

    await client.delete_diary_entry(ENTRY_ID)

    assert route.calls.last.request.headers["X-User-ID"] == USER_ID
    assert ENTRY_ID in caplog.text


@respx.mock
@pytest.mark.asyncio
async def test_an_odd_id_cannot_make_another_path(client):
    route = respx.delete(url__regex=rf"{BASE}/diary/.*").mock(
        return_value=httpx.Response(404, text="diary entry not found")
    )

    with pytest.raises(APIError):
        await client.delete_diary_entry("../rules/4")

    assert route.calls.last.request.url.raw_path == b"/diary/..%2Frules%2F4"


# -------------------------------------------------------------------- helpers
def test_the_kind_of_an_entry_for_the_screen():
    assert kind_label(DiaryEntry(**CORRECTION)) == CORRECTION_LABEL
    assert kind_label(DiaryEntry(**PRAISE)) == PRAISE_LABEL
    assert kind_label(DiaryEntry(id="x", kind="нещо ново")) == PRAISE_LABEL


def test_the_heading_has_the_time_in_local_time_and_the_kind():
    entry = DiaryEntry(**CORRECTION)
    expected = entry.created_at.astimezone().strftime("%d.%m.%Y %H:%M")

    assert entry_heading(entry) == f"{expected} · {CORRECTION_LABEL}"
    assert entry_heading(DiaryEntry(id="x", kind="praise")) == PRAISE_LABEL


def test_the_count_of_entries_has_the_bulgarian_plural():
    assert entries_label(1) == "1 запис"
    assert entries_label(2) == "2 записа"
    assert entries_label(12) == "12 записа"


# --------------------------------------------------------------------- the view
def make_api(entries=None):
    api_client = MagicMock(spec=APIClient)
    api_client.list_diary = AsyncMock(
        return_value=[DiaryEntry(**e) for e in (entries or [])]
    )
    api_client.delete_diary_entry = AsyncMock()
    return api_client


@pytest.fixture
def snackbars(monkeypatch):
    shown = MagicMock()
    monkeypatch.setattr(diary_module, "show_snackbar", shown)
    # A failed delete is told by the shared helper (``delete_on_backend``).
    monkeypatch.setattr(ui_utils_module, "show_snackbar", shown)
    return shown


def card_texts(view: DiaryView) -> list[list[str]]:
    """The lines of each card, under its heading."""
    cards = []
    for card in view.list_column.controls:
        if isinstance(card, ft.Container):
            heading, *lines = card.content.controls
            cards.append([heading.controls[0].value, *(line.value for line in lines)])
    return cards


@pytest.mark.asyncio
async def test_loading_shows_each_entry_with_his_words_newest_first(mock_page):
    view = DiaryView(mock_page, make_api([CORRECTION, PRAISE]))

    await view.load()

    cards = card_texts(view)
    assert len(cards) == 2
    assert cards[0][0].endswith(CORRECTION_LABEL)
    assert cards[0][1:] == [
        "Ти: „не измисляй книги“",
        "Случка: Посочих книга, която я няма в библиотеката.",
        "Извод за мен: Да проверявам дали книгата я има, преди да я назова.",
    ]
    assert cards[1][0].endswith(PRAISE_LABEL)
    assert view.count.value == "2 записа"
    assert view.notice.visible is False
    assert view.progress.visible is False


@pytest.mark.asyncio
async def test_an_empty_diary_says_when_it_fills(mock_page):
    view = DiaryView(mock_page, make_api())

    await view.load()

    assert card_texts(view) == []
    assert view.list_column.controls[0].value == EMPTY_TEXT
    assert "DIARY_ENABLED" in EMPTY_TEXT
    assert view.count.value == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 405])
async def test_an_older_backend_says_to_restart_it(mock_page, status):
    api_client = make_api()
    api_client.list_diary = AsyncMock(side_effect=APIError(status, "not found"))
    view = DiaryView(mock_page, api_client)

    await view.load()

    assert view.notice.value == OLD_BACKEND_TEXT
    assert view.notice.visible is True
    assert view.progress.visible is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [APIError(500, "boom"), httpx.ConnectError("refused")],
)
async def test_a_failed_load_says_so_and_keeps_the_entries(mock_page, error):
    api_client = make_api([CORRECTION])
    view = DiaryView(mock_page, api_client)
    await view.load()
    api_client.list_diary = AsyncMock(side_effect=error)

    await view.load()

    assert view.notice.visible is True
    assert "Неуспешно зареждане на дневника" in view.notice.value
    assert len(card_texts(view)) == 1
    assert view.progress.visible is False


@pytest.mark.asyncio
async def test_a_load_that_was_overtaken_does_not_overwrite_the_newer_one(mock_page):
    view = DiaryView(mock_page, make_api())

    async def slow(*_a):
        view._load_seq += 1  # another load started while this one waited
        return [DiaryEntry(**PRAISE)]

    view.api_client.list_diary = AsyncMock(side_effect=slow)

    await view.load()

    assert card_texts(view) == [], "the answer of the older load is dropped"


@pytest.mark.asyncio
async def test_the_delete_button_of_a_card_deletes_that_entry(mock_page):
    view = DiaryView(mock_page, make_api([CORRECTION, PRAISE]))
    await view.load()

    button = view.list_column.controls[1].content.controls[0].controls[1]
    button.on_click(None)

    mock_page.run_task.assert_called_once()
    task, entry = mock_page.run_task.call_args.args
    assert task == view.delete_entry
    assert entry.id == PRAISE["id"]


# ------------------------------------------------------------------------ delete
@pytest.mark.asyncio
async def test_deleting_asks_first_and_then_loads_again(
    mock_page, snackbars, monkeypatch
):
    confirm = AsyncMock(return_value=True)
    monkeypatch.setattr(diary_module, "confirm_dialog", confirm)
    api_client = make_api()
    view = DiaryView(mock_page, api_client)

    await view.delete_entry(DiaryEntry(**CORRECTION))

    assert "„Да проверявам дали книгата я има" in confirm.call_args.args[2]
    api_client.delete_diary_entry.assert_awaited_once_with(ENTRY_ID)
    api_client.list_diary.assert_awaited_once()
    assert snackbars.call_args.kwargs == {"success": True}


@pytest.mark.asyncio
async def test_declining_deletes_nothing(mock_page, snackbars, monkeypatch):
    monkeypatch.setattr(diary_module, "confirm_dialog", AsyncMock(return_value=False))
    api_client = make_api()
    view = DiaryView(mock_page, api_client)

    await view.delete_entry(DiaryEntry(**CORRECTION))

    api_client.delete_diary_entry.assert_not_awaited()
    api_client.list_diary.assert_not_awaited()
    snackbars.assert_not_called()


@pytest.mark.asyncio
async def test_an_entry_that_is_already_gone_is_not_an_error(
    mock_page, snackbars, monkeypatch
):
    monkeypatch.setattr(diary_module, "confirm_dialog", AsyncMock(return_value=True))
    api_client = make_api()
    api_client.delete_diary_entry = AsyncMock(side_effect=APIError(404, "not found"))
    view = DiaryView(mock_page, api_client)

    await view.delete_entry(DiaryEntry(**CORRECTION))

    api_client.list_diary.assert_awaited_once()
    assert snackbars.call_args.kwargs == {"success": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [APIError(500, "boom"), httpx.ConnectError("x")])
async def test_a_failed_delete_is_an_error_and_nothing_reloads(
    mock_page, snackbars, monkeypatch, error
):
    monkeypatch.setattr(diary_module, "confirm_dialog", AsyncMock(return_value=True))
    api_client = make_api()
    api_client.delete_diary_entry = AsyncMock(side_effect=error)
    view = DiaryView(mock_page, api_client)

    await view.delete_entry(DiaryEntry(**CORRECTION))

    snackbars.assert_called_once()
    assert "success" not in snackbars.call_args.kwargs
    api_client.list_diary.assert_not_awaited()


# --------------------------------------------------------------------- lifecycle
def test_the_view_loads_itself_when_it_is_mounted_and_stops_when_it_is_not(mock_page):
    view = DiaryView(mock_page, make_api())

    view.did_mount()

    mock_page.run_task.assert_called_once_with(view.load)
    task = view._load_task
    view.will_unmount()
    task.cancel.assert_called_once()
    assert view._load_task is None


@pytest.mark.asyncio
async def test_refresh_and_the_refresh_button_load_again(mock_page):
    api_client = make_api()
    view = DiaryView(mock_page, api_client)

    await view.refresh()
    await view.on_refresh_click(None)

    assert api_client.list_diary.await_count == 2


# ------------------------------------------------------------------------ the tab
@pytest.fixture
def start_app(monkeypatch, mock_page):
    monkeypatch.setattr(main_module, "setup_logging", lambda: None)

    def start() -> ft.Tabs:
        main_module.main(mock_page)
        return mock_page.add.call_args.args[0]

    return start


def select_tab(tabs: ft.Tabs, index: int) -> None:
    tabs.on_change(SimpleNamespace(control=SimpleNamespace(selected_index=index)))


def test_the_diary_is_the_last_tab_and_built_when_first_opened(start_app):
    tabs = start_app()

    assert tab_labels(tabs)[-1] == "Дневникът на Лили"
    last = len(tab_labels(tabs)) - 1
    assert not isinstance(tab_view(tabs, last), DiaryView)

    select_tab(tabs, last)

    assert isinstance(tab_view(tabs, last), DiaryView)


# ------------------------------------------------------ with a real Flet session
@pytest.mark.asyncio
async def test_flet_accepts_the_view_and_its_cards():
    """The mocks cannot say whether Flet takes the controls; a real session can."""
    from helpers import real_session

    session, connection = real_session()
    page = session.page
    view = DiaryView(page, make_api([CORRECTION, PRAISE]))
    page.add(view)
    connection.sent.clear()

    await view.load()

    assert connection.sent, "loading changed nothing on the screen"
    assert len(card_texts(view)) == 2
