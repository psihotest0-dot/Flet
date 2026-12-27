"""The badges of the menu: what is counted, and when the backend is asked."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from helpers import menu_of, select_tab, tab_view

import main as main_module
import views.badges as badges_module
from api.client import APIClient
from api.errors import APIError
from api.models import (
    Bill,
    Bills,
    IngestedFile,
    Memory,
    Proposal,
    Reminder,
    StatusCheck,
    SystemStatus,
)
from views.badges import (
    Badge,
    BadgeWatch,
    bills_badges,
    files_badges,
    reminders_badges,
    status_badges,
    waiting_badges,
)

DAY = date(2026, 12, 22)


def bill(id: int, days: int | None, unpaid: bool = True) -> Bill:
    due = None if days is None else DAY + timedelta(days)
    return Bill(id=id, amount="1,00 €", amount_cents=100, unpaid=unpaid, due_date=due)


# ------------------------------------------------------------------ what is counted
def test_the_late_bills_and_the_nearly_due_ones_are_counted():
    data = Bills(
        bills=[bill(1, -1), bill(2, 0), bill(3, 3), bill(4, 4), bill(5, None)]
        + [bill(6, -9, unpaid=False)]
    )
    assert bills_badges(data, DAY) == {
        "Сметки": Badge(3, "просрочени: 1 · с близък падеж: 2", urgent=True)
    }
    # None is late: nothing red.
    assert bills_badges(Bills(bills=[bill(2, 0)]), DAY) == {
        "Сметки": Badge(1, "с близък падеж: 1")
    }
    assert bills_badges(Bills(bills=[bill(4, 4)]), DAY) == {"Сметки": None}


def test_only_the_reminders_of_today_are_counted():
    noon = datetime(2026, 12, 22, 12).astimezone().astimezone(UTC)
    data = [
        Reminder(id=1, next_at=noon),
        Reminder(id=2, next_at=noon + timedelta(days=1)),
        Reminder(id=3),
    ]
    assert reminders_badges(data, DAY) == {"Напомняния": Badge(1, "за днес: 1")}


def test_what_lili_asks_goes_to_the_tab_that_shows_it():
    proposals = [
        Proposal(id=1, kind="save_global_rule"),
        Proposal(id=2, kind="write_file"),
        Proposal(id=3, kind="write_file"),
    ]
    memories = [Memory(id="m", content="x", status="candidate", importance=5)]

    assert waiting_badges((proposals, memories)) == {
        "Памет": Badge(2, "предложения: 1 · спомени, които чакат активиране: 1"),
        "Файлове на Лили": Badge(2, "предложения: 2"),
    }
    assert waiting_badges(([], [])) == {"Памет": None, "Файлове на Лили": None}


def test_the_files_being_read_and_the_problems_are_counted():
    files = [
        IngestedFile(id=str(i), status=status)
        for i, status in enumerate(["pending", "processing", "completed", "failed"])
    ]
    assert files_badges(files) == {"Файлове": Badge(2, "обработват се: 2")}

    checks = [StatusCheck(state=state) for state in ("ok", "off", "problem")]
    assert status_badges(SystemStatus(checks=checks)) == {
        "Състояние": Badge(1, "проблеми: 1", urgent=True)
    }


def test_every_badge_is_of_a_tab_the_menu_has():
    labels = {tab.label for tab in main_module.TABS}
    counted = (
        bills_badges(Bills(), DAY)
        | reminders_badges([], DAY)
        | waiting_badges(([], []))
        | files_badges([])
        | status_badges(SystemStatus())
    )
    assert set(counted) <= labels


# ------------------------------------------------------------- when they are read
@pytest.fixture
def client() -> MagicMock:
    client = MagicMock(spec=APIClient)
    client.list_bills = AsyncMock(return_value=Bills(bills=[bill(1, -3000)]))
    client.list_reminders = AsyncMock(return_value=[])
    client.list_proposals = AsyncMock(return_value=[])
    client.list_memories = AsyncMock(return_value=[])
    client.list_files = AsyncMock(return_value=[])
    client.system_status = AsyncMock(return_value=SystemStatus())
    return client


class Running:
    """A ``BadgeWatch`` whose loop runs for the length of the block."""

    def __init__(self, client, online=True):
        self.shown: dict[str, Badge | None] = {}
        self.online = online
        self.watch = BadgeWatch(client, self.shown.__setitem__, lambda: self.online)

    async def __aenter__(self):
        self.task = asyncio.create_task(self.watch.run())
        await asyncio.sleep(0.02)
        return self

    async def __aexit__(self, *_exc):
        assert not self.task.done(), "the loop never ends by itself"
        self.task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await self.task


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(badges_module, "SETTLE_DELAY", 0.0)


@pytest.mark.asyncio
async def test_everything_is_read_once_and_a_write_reads_all_but_the_state(client):
    async with Running(client) as run:
        assert run.shown["Сметки"].urgent is True
        assert run.shown["Състояние"] is None
        assert client.list_bills.await_count == 1

        run.watch.ask()
        run.watch.ask()
        await asyncio.sleep(0.02)

        assert client.list_bills.await_count == 2, "two writes, one reading"
        assert client.list_proposals.await_count == 2
        # Its checks take the backend seconds, and a write does not change them.
        assert client.system_status.await_count == 1


@pytest.mark.asyncio
async def test_without_a_connection_nothing_is_asked(client):
    async with Running(client, online=False) as run:
        client.list_bills.assert_not_awaited()

        run.online = True
        run.watch.start_over()
        await asyncio.sleep(0.02)

        client.list_bills.assert_awaited_once()
        client.system_status.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_lists_are_read_again_after_a_while(client, monkeypatch):
    monkeypatch.setattr(badges_module, "READ_EVERY", 0.03)
    async with Running(client):
        await asyncio.sleep(0.1)
        assert client.list_bills.await_count >= 2
        assert client.system_status.await_count >= 2


@pytest.mark.asyncio
async def test_files_being_read_are_asked_about_more_often(client, monkeypatch):
    monkeypatch.setattr(badges_module, "READ_EVERY_WHILE_BUSY", 0.03)
    client.list_files.return_value = [IngestedFile(id="f", status="processing")]
    async with Running(client) as run:
        client.list_files.return_value = [IngestedFile(id="f", status="completed")]
        await asyncio.sleep(0.1)

        assert run.shown["Файлове"] is None
        assert client.list_files.await_count == 2, "nothing is left to wait for"
        assert client.list_bills.await_count == 1


@pytest.mark.asyncio
async def test_a_list_that_fails_keeps_its_badge_and_the_others_go_on(client, caplog):
    async with Running(client) as run:
        client.list_bills.side_effect = httpx.ConnectError("gone")
        client.list_reminders.side_effect = ValueError("a bug")
        client.list_proposals.return_value = [Proposal(id=1, kind="save_global_rule")]
        run.watch.ask()
        await asyncio.sleep(0.02)

    assert run.shown["Сметки"].count == 1
    assert run.shown["Памет"].count == 1
    by_name = {r.getMessage().split(" was")[0]: r for r in caplog.records}
    assert not by_name["The badge of the bills"].exc_info
    assert by_name["The badge of the reminders"].exc_info, "a bug has its trace"


@pytest.mark.asyncio
async def test_a_list_the_backend_does_not_give_is_not_asked_for_again(client, caplog):
    client.list_bills.side_effect = APIError(404, "not found")
    caplog.set_level(logging.INFO, logger="views.badges")
    async with Running(client) as run:
        run.watch.ask()
        await asyncio.sleep(0.02)
        assert client.list_bills.await_count == 1
        assert "Сметки" not in run.shown

        # Another backend, or this one with new code.
        run.watch.start_over()
        await asyncio.sleep(0.02)
        assert client.list_bills.await_count == 2


# ------------------------------------------------------------------ what tells it
@respx.mock
@pytest.mark.asyncio
async def test_the_client_tells_of_an_accepted_write_and_of_the_end_of_an_answer():
    told = []
    base = "http://localhost:8080"
    respx.get(f"{base}/rules").mock(return_value=httpx.Response(200, json=[]))
    respx.delete(f"{base}/rules/1").mock(return_value=httpx.Response(204))
    respx.delete(f"{base}/rules/2").mock(return_value=httpx.Response(404, text="no"))
    respx.post(f"{base}/chat/stream").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text='data: {"content": "да"}\n\ndata: [DONE]\n\n',
        )
    )
    async with APIClient(base, "u") as client:
        client.on_write = lambda: told.append(1)
        await client.list_rules()
        assert told == [], "reading changes nothing"

        await client.delete_rule(1)
        assert told == [1]

        with pytest.raises(APIError):
            await client.delete_rule(2)
        assert told == [1], "a refused write changed nothing"

        async for _event in client.stream_chat("s", "здравей"):
            assert told == [1], "Lili is still writing"
        assert told == [1, 1]

        # "Спри": the stream is closed after its first event.
        events = client.stream_chat("s", "здравей")
        await anext(events)
        await events.aclose()
        assert told == [1, 1, 1], "what was kept before that counts too"


@pytest.fixture
def app(monkeypatch, mock_page):
    monkeypatch.setattr(main_module, "setup_logging", lambda: None)
    main_module.main(mock_page)
    return mock_page.add.call_args.args[0]


@pytest.mark.asyncio
async def test_a_tab_that_read_its_list_sets_its_badge(app):
    select_tab(app, "Сметки")
    view = tab_view(app, "Сметки")
    view.api_client = MagicMock(
        list_bills=AsyncMock(return_value=Bills(bills=[bill(1, -3000)]))
    )

    await view.load()

    assert menu_of(app).badges["Сметки"].count == 1


@pytest.mark.asyncio
async def test_a_tab_without_a_count_of_its_own_changes_no_badge(app):
    select_tab(app, "Дневникът на Лили")
    tab_view(app, "Дневникът на Лили").on_loaded([])

    assert menu_of(app).badges == {}


def test_a_write_and_a_connection_that_is_back_ask_for_the_badges(app, mock_page):
    # run_task(run_health_checks, probe, on_change), then run_task(watch.run).
    health, badges = mock_page.run_task.call_args_list[:2]
    watch = badges.args[0].__self__
    assert isinstance(watch, BadgeWatch)
    assert watch.online() is False, "nobody has answered yet"

    tab_view(app, "Чат").api_client.on_write()
    assert watch._asked.is_set()

    watch._asked.clear()
    health.args[2](True)
    assert watch._asked.is_set() and watch.online() is True
