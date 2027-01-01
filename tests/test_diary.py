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
from helpers import select_tab, tab_view

import main as main_module
from api.client import APIClient
from api.errors import APIError
from api.models import DiaryEntry, Relation
from views import diary as diary_module
from views import ui_utils as ui_utils_module
from views.diary import (
    CLOSER_TITLE,
    CORRECTION_LABEL,
    EMPTY_TEXT,
    ENTRIES_TITLE,
    NO_THOUGHTS_TEXT,
    OLD_BACKEND_TEXT,
    PRAISE_LABEL,
    RELATION_TITLE,
    REPROACH_LABEL,
    RESET_LABEL,
    THOUGHTS_OFF_TEXT,
    THOUGHTS_TITLE,
    DiaryView,
    entries_label,
    entry_heading,
    kind_label,
    level_line,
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
    # A backend without the relationship: the entries alone (the tests below add it).
    api_client.get_relation = AsyncMock(side_effect=APIError(404, "404 page not found"))
    api_client.set_reproach = AsyncMock()
    api_client.reset_relation = AsyncMock()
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
    assert "Грешка при зареждане на дневника" in view.notice.value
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

    def start() -> ft.Row:
        main_module.main(mock_page)
        return mock_page.add.call_args.args[0]

    return start


def test_the_diary_is_a_tab_and_built_when_first_opened(start_app):
    tabs = start_app()

    assert tab_view(tabs, "Дневникът на Лили") is None

    select_tab(tabs, "Дневникът на Лили")

    assert isinstance(tab_view(tabs, "Дневникът на Лили"), DiaryView)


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


# ---------------------------------------------------------- the relationship (P163)
RELATION = {
    "enabled": True,
    "level": 2,
    "since": "2026-12-08",
    "reproach": False,
    "picture": {"made_on": "2026-12-19", "text": "I value his honesty."},
    "thoughts": [
        {"day": "2026-12-20", "text": "He trusted me with his worry."},
        {"day": "2026-12-19", "text": "I like how he laughs at himself."},
    ],
    "closer": [
        {"day": "2026-12-18", "words": "само на теб казвам", "why": "Той ми се довери."}
    ],
}


def texts_of(controls) -> list[str]:
    """Every text on the screen, in order (cards and rows opened)."""
    out = []
    for c in controls:
        if isinstance(c, ft.Text):
            out.append(c.value)
        elif isinstance(c, ft.Switch):
            out.append(f"switch:{c.label}:{c.value}")
        elif isinstance(c, ft.OutlinedButton):
            out.append(f"button:{c.content}")
        elif isinstance(c, ft.Container) and c.content is not None:
            out.extend(texts_of([c.content]))
        elif isinstance(c, (ft.Column, ft.Row)):
            out.extend(texts_of(c.controls))
    return out


def find(controls, kind):
    for c in controls:
        if isinstance(c, kind):
            return c
        inner = []
        if isinstance(c, ft.Container) and c.content is not None:
            inner = [c.content]
        elif isinstance(c, (ft.Column, ft.Row)):
            inner = c.controls
        if (found := find(inner, kind)) is not None:
            return found
    return None


@respx.mock
@pytest.mark.asyncio
async def test_the_relationship_is_read_switched_and_reset_with_the_user(client):
    respx.get(f"{BASE}/relation").mock(return_value=httpx.Response(200, json=RELATION))
    put = respx.put(f"{BASE}/relation/reproach").mock(return_value=httpx.Response(204))
    reset = respx.post(f"{BASE}/relation/reset").mock(return_value=httpx.Response(204))

    relation = await client.get_relation()
    await client.set_reproach(False)
    assert put.calls.last.request.content == b'{"on":false}'
    await client.set_reproach(True)
    await client.reset_relation()

    assert relation.level == 2
    assert relation.picture.text == "I value his honesty."
    assert [t.day.day for t in relation.thoughts] == [20, 19]
    assert put.calls.last.request.headers["X-User-ID"] == USER_ID
    assert put.calls.last.request.content == b'{"on":true}'
    assert reset.calls.last.request.headers["X-User-ID"] == USER_ID


def test_the_line_of_the_level():
    assert (
        level_line(Relation(**RELATION)) == "Ниво 2 — близка приятелка (от 08.12.2026)"
    )
    assert level_line(Relation()) == "Ниво 1 — нова приятелка"


@pytest.mark.asyncio
async def test_the_relationship_shows_above_the_entries(mock_page):

    api_client = make_api([CORRECTION])
    api_client.get_relation = AsyncMock(return_value=Relation(**RELATION))
    view = DiaryView(mock_page, api_client)

    await view.load()

    texts = texts_of(view.list_column.controls)
    assert texts[0] == RELATION_TITLE
    assert "Ниво 2 — близка приятелка (от 08.12.2026)" in texts
    assert f"switch:{REPROACH_LABEL}:False" in texts
    assert f"button:{RESET_LABEL}" in texts
    assert "I value his honesty." in texts
    c = texts.index(CLOSER_TITLE)
    assert texts[c + 1 : c + 4] == [
        "18.12.2026",
        "Ти: „само на теб казвам“",
        "Той ми се довери.",
    ], "the day, his words and her reason"
    i = texts.index(THOUGHTS_TITLE)
    assert texts[i + 1 : i + 5] == [
        "20.12.2026",
        "He trusted me with his worry.",
        "19.12.2026",
        "I like how he laughs at himself.",
    ], "in English, as she wrote them, the newest first"
    assert texts.index(ENTRIES_TITLE) > i
    assert "Ти: „не измисляй книги“" in texts
    assert THOUGHTS_OFF_TEXT not in texts
    assert view.count.value == "1 запис"


@pytest.mark.asyncio
async def test_no_thoughts_yet_and_the_thoughts_off(mock_page):

    api_client = make_api()
    api_client.get_relation = AsyncMock(return_value=Relation(enabled=False))
    view = DiaryView(mock_page, api_client)

    await view.load()

    texts = texts_of(view.list_column.controls)
    assert NO_THOUGHTS_TEXT in texts
    assert THOUGHTS_OFF_TEXT in texts
    assert CLOSER_TITLE not in texts, "no such day yet"
    assert EMPTY_TEXT in texts, "the empty diary is still said"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error", [APIError(404, "x"), APIError(500, "boom"), httpx.ConnectError("x")]
)
async def test_without_the_relationship_the_entries_stay(mock_page, error):
    api_client = make_api([CORRECTION])
    api_client.get_relation = AsyncMock(side_effect=error)
    view = DiaryView(mock_page, api_client)

    await view.load()

    assert len(card_texts(view)) == 1
    assert view.notice.visible is False


@pytest.mark.asyncio
async def test_the_switch_turns_the_reproaches_and_reads_again(mock_page, snackbars):

    api_client = make_api()
    api_client.get_relation = AsyncMock(return_value=Relation(**RELATION))
    view = DiaryView(mock_page, api_client)
    await view.load()

    switch = find(view.list_column.controls, ft.Switch)
    for value in (True, False):
        switch.on_change(SimpleNamespace(control=SimpleNamespace(value=value)))
        task, on = mock_page.run_task.call_args.args
        assert task == view.set_reproach and on is value

    await view.set_reproach(True)
    api_client.set_reproach.assert_awaited_once_with(True)
    assert snackbars.call_args.kwargs == {"success": True}
    assert api_client.get_relation.await_count == 2, (
        "read again: the switch shows the backend"
    )

    api_client.set_reproach = AsyncMock(side_effect=APIError(500, "boom"))
    await view.set_reproach(False)
    assert "success" not in snackbars.call_args.kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize("yes", [True, False])
async def test_the_reset_asks_first(mock_page, snackbars, monkeypatch, yes):
    confirm = AsyncMock(return_value=yes)
    monkeypatch.setattr(diary_module, "confirm_dialog", confirm)
    api_client = make_api()
    view = DiaryView(mock_page, api_client)

    await view.reset_relation()

    assert "от ниво 1" in confirm.call_args.args[2]
    if yes:
        api_client.reset_relation.assert_awaited_once()
        api_client.list_diary.assert_awaited_once()
        assert snackbars.call_args.kwargs == {"success": True}
    else:
        api_client.reset_relation.assert_not_awaited()
        snackbars.assert_not_called()


@pytest.mark.asyncio
async def test_a_failed_reset_says_so_and_reads_nothing(
    mock_page, snackbars, monkeypatch
):
    monkeypatch.setattr(diary_module, "confirm_dialog", AsyncMock(return_value=True))
    api_client = make_api()
    api_client.reset_relation = AsyncMock(side_effect=APIError(500, "boom"))
    view = DiaryView(mock_page, api_client)

    await view.reset_relation()

    snackbars.assert_called_once()
    assert "success" not in snackbars.call_args.kwargs
    api_client.list_diary.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_overtaken_load_does_not_show_its_relationship(mock_page):
    api_client = make_api([CORRECTION])
    view = DiaryView(mock_page, api_client)

    async def slow(*_a):
        view._load_seq += 1  # another load started while this one waited
        return Relation(**RELATION)

    api_client.get_relation = AsyncMock(side_effect=slow)

    await view.load()

    assert view.relation is None
    assert RELATION_TITLE not in texts_of(view.list_column.controls)


@pytest.mark.asyncio
async def test_flet_accepts_the_relationship():
    from helpers import real_session

    session, connection = real_session()
    page = session.page
    api_client = make_api([CORRECTION])
    api_client.get_relation = AsyncMock(return_value=Relation(**RELATION))
    view = DiaryView(page, api_client)
    page.add(view)
    connection.sent.clear()

    await view.load()

    assert connection.sent
    assert find(view.list_column.controls, ft.Switch) is not None
