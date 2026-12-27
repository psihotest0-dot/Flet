"""The tabs of the backend's P102: the bills, the reminders and the state of the system."""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock

import flet as ft
import httpx
import pytest
import respx

from api.client import APIClient
from api.errors import APIError
from api.models import (
    Bill,
    Bills,
    Reminder,
    StandingBill,
    StandingReminderResult,
    StatusCheck,
    SystemStatus,
)
from views import bills as bills_module
from views import reminders as reminders_module
from views import theme
from views import ui_utils as ui_utils_module
from views.bills import (
    EMPTY_TEXT as BILLS_EMPTY,
)
from views.bills import (
    GONE_TEXT,
    NOT_UNPAID_TEXT,
    PAY_LABEL,
    SWITCH_LABEL,
    TRUNCATED_TEXT,
    BillsView,
    bill_card,
    count_line,
    dates_line,
    due_note,
    euro_total,
    is_overdue,
    money,
    pay_text,
    to_pay,
)
from views.bills import (
    OLD_BACKEND_TEXT as BILLS_OLD,
)
from views.reminders import (
    CANCELLED_TEXT,
    NOT_RESTORED_TEXT,
    REMOVED_ABOUT,
    RESTORED_TEXT,
    RemindersView,
    reminders_label,
    when_line,
)
from views.reminders import (
    EMPTY_TEXT as REMINDERS_EMPTY,
)
from views.system_status import (
    ALL_OK_TEXT,
    SystemStatusView,
    started_line,
    state_icon,
)
from views.system_status import (
    OLD_BACKEND_TEXT as STATUS_OLD,
)
from views.system_status import (
    count_line as status_count_line,
)

USER_ID = "123e4567-e89b-12d3-a456-426614174000"
BASE = "http://localhost:8080"

UNPAID_LATER = {
    "id": 1,
    "issuer": "Стадтверке",
    "kind": "electricity",
    "kind_name": "ток",
    "amount_cents": 4718,
    "currency": "EUR",
    "amount": "47,18 €",
    "due_date": "2026-12-15",
    "invoice_date": "2026-12-01",
    "payment": "transfer",
    "payment_name": "плащаш с превод",
    "repeat": "monthly",
    "repeat_name": "всеки месец",
    "summary": "ток за ноември",
    "file_name": "bill.pdf",
    "unpaid": True,
}
UNPAID_SOONER = {
    **UNPAID_LATER,
    "id": 2,
    "issuer": "Зъболекар",
    "due_date": "2026-12-08",
}
UNPAID_NO_DAY = {**UNPAID_LATER, "id": 3, "issuer": "Без падеж", "due_date": None}
DEBIT = {
    **UNPAID_LATER,
    "id": 4,
    "issuer": "Телеком",
    "payment": "direct_debit",
    "payment_name": "тегли се от сметката",
    "unpaid": False,
}
STANDING = {
    "id": 9,
    "issuer": "Нетфликс",
    "kind": "subscription",
    "kind_name": "абонаменти",
    "amount_cents": 1399,
    "currency": "EUR",
    "amount": "13,99 €",
    "when": "всеки месец на 28-о число",
    "payment": "direct_debit",
    "payment_name": "тегли се от сметката",
    "summary": "",
}
REMINDER = {
    "id": 7,
    "session_id": "app-chat",
    "text": "да платя тока",
    "next_at": "2026-11-25T08:00:00Z",
    "next": "утре, сряда, 25.11.2026, в 09:00",
    "repeat": "",
    "early": False,
}
STATUS = {
    "started_at": "2026-12-06T08:12:19Z",
    "checked_at": "2026-12-06T08:40:00Z",
    "checks": [
        {"name": "База данни", "state": "ok", "detail": "отговаря (2 ms)"},
        {"name": "Telegram", "state": "off", "detail": "изключен"},
        {"name": "Автоматичен бекъп", "state": "problem", "detail": "няма бекъп"},
    ],
}


@pytest.fixture
def client():
    return APIClient(base_url=BASE, user_id=USER_ID)


# --------------------------------------------------------------------- client
@respx.mock
@pytest.mark.asyncio
async def test_the_bills_are_read_with_the_user_and_parsed(client):
    route = respx.get(f"{BASE}/v1/bills").mock(
        return_value=httpx.Response(
            200,
            json={
                "bills": [UNPAID_LATER, DEBIT],
                "truncated": True,
                "standing": [STANDING],
            },
        )
    )

    out = await client.list_bills()

    assert route.calls.last.request.headers["X-User-ID"] == USER_ID
    assert [b.issuer for b in out.bills] == ["Стадтверке", "Телеком"]
    assert out.bills[0].due_date == date(2026, 12, 15)
    assert out.bills[0].paid_date is None
    assert out.truncated is True
    assert out.standing[0].when == "всеки месец на 28-о число"


@respx.mock
@pytest.mark.asyncio
async def test_the_reminders_are_read_and_one_is_cancelled_by_its_id(client, caplog):
    respx.get(f"{BASE}/v1/reminders").mock(
        return_value=httpx.Response(200, json=[REMINDER])
    )
    route = respx.delete(f"{BASE}/v1/reminders/7").mock(
        return_value=httpx.Response(204)
    )
    caplog.set_level(logging.INFO, logger="api.client")

    reminders = await client.list_reminders()
    await client.cancel_reminder(7)

    assert reminders[0].next_at == datetime(2026, 11, 25, 8, 0, tzinfo=UTC)
    assert route.calls.last.request.headers["X-User-ID"] == USER_ID
    assert "Reminder 7 cancelled" in caplog.text
    assert "да платя тока" not in caplog.text, "the text is the user's own"


@respx.mock
@pytest.mark.asyncio
async def test_a_reminder_id_is_a_number(client):
    with pytest.raises((ValueError, TypeError)):
        await client.cancel_reminder("../diary/1")  # type: ignore[arg-type]
    with pytest.raises((ValueError, TypeError)):
        await client.restore_reminder("../diary/1")  # type: ignore[arg-type]
    with pytest.raises((ValueError, TypeError)):
        await client.set_standing_reminder("../x", True)  # type: ignore[arg-type]


@respx.mock
@pytest.mark.asyncio
async def test_the_removed_reminders_are_read_and_one_comes_back(client, caplog):
    respx.get(f"{BASE}/v1/reminders/removed").mock(
        return_value=httpx.Response(200, json=[REMINDER])
    )
    route = respx.post(f"{BASE}/v1/reminders/7/restore").mock(
        return_value=httpx.Response(204)
    )
    caplog.set_level(logging.INFO, logger="api.client")

    removed = await client.list_removed_reminders()
    await client.restore_reminder(7)

    assert [r.id for r in removed] == [7]
    assert route.calls.last.request.headers["X-User-ID"] == USER_ID
    assert "Reminder 7 restored" in caplog.text


@respx.mock
@pytest.mark.asyncio
async def test_the_switch_of_a_standing_bill_sends_on_or_off(client, caplog):
    route = respx.post(f"{BASE}/v1/bills/standing/9/reminder").mock(
        return_value=httpx.Response(
            200, json={"message": "Нетфликс вече е без напомняне.", "changed": True}
        )
    )
    caplog.set_level(logging.INFO, logger="api.client")

    result = await client.set_standing_reminder(9, False)

    assert json.loads(route.calls.last.request.content) == {"on": False}
    assert route.calls.last.request.headers["X-User-ID"] == USER_ID
    assert result.changed is True
    assert result.message == "Нетфликс вече е без напомняне."
    assert "Standing bill 9 reminder off" in caplog.text
    assert "Нетфликс" not in caplog.text, "the name is the user's own"


@respx.mock
@pytest.mark.asyncio
async def test_the_state_of_the_system_is_read(client):
    respx.get(f"{BASE}/system/status").mock(
        return_value=httpx.Response(200, json=STATUS)
    )

    status = await client.system_status()

    assert [c.state for c in status.checks] == ["ok", "off", "problem"]
    assert status.started_at == datetime(2026, 12, 6, 8, 12, 19, tzinfo=UTC)


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["list_bills", "list_reminders", "system_status"])
async def test_a_backend_without_the_list_answers_404(client, method):
    respx.get(url__regex=rf"{BASE}/.*").mock(
        return_value=httpx.Response(404, text="404 page not found")
    )

    with pytest.raises(APIError) as exc_info:
        await getattr(client, method)()

    assert exc_info.value.status == 404


# -------------------------------------------------------------------- helpers
def test_what_is_to_pay_comes_nearest_due_day_first():
    bills = [Bill(**b) for b in (UNPAID_LATER, DEBIT, UNPAID_NO_DAY, UNPAID_SOONER)]

    assert [b.issuer for b in to_pay(bills)] == ["Зъболекар", "Стадтверке", "Без падеж"]


def test_the_days_of_a_bill():
    assert dates_line(Bill(**UNPAID_LATER)) == "падеж 15.12.2026 · фактура 01.12.2026"
    assert dates_line(Bill(id=1, paid_date="2026-10-02")) == "платена 02.10.2026"
    assert dates_line(Bill(id=1)) == ""


TODAY = date(2026, 12, 10)


@pytest.mark.parametrize(
    ("due", "words", "color"),
    [
        (date(2026, 12, 7), "просрочена с 3 дни", theme.PROBLEM),
        (date(2026, 12, 9), "просрочена с 1 ден", theme.PROBLEM),
        (TODAY, "падежът е днес", theme.ATTENTION),
        (date(2026, 12, 11), "падежът е утре", theme.ATTENTION),
        (date(2026, 12, 13), "остават 3 дни", theme.ATTENTION),
    ],
)
def test_a_bill_that_is_late_or_nearly_due_says_so(due, words, color):
    bill = Bill(id=1, unpaid=True, due_date=due)

    assert due_note(bill, TODAY) == (words, color)
    assert is_overdue(bill, TODAY) is (due < TODAY)


@pytest.mark.parametrize(
    "bill",
    [
        Bill(id=1, unpaid=True, due_date=date(2026, 12, 14)),
        Bill(id=1, unpaid=True),
        # Paid, or taken from the account: its day may be long past.
        Bill(id=1, unpaid=False, due_date=date(2026, 11, 1)),
    ],
    ids=["there-is-time", "no-due-day", "not-to-pay"],
)
def test_the_others_say_nothing(bill):
    assert due_note(bill, TODAY) is None
    assert is_overdue(bill, TODAY) is False


def test_the_sum_is_made_as_the_backend_makes_it():
    bills = [
        Bill(id=1, amount_cents=4718, currency="EUR"),
        Bill(id=2, amount_cents=100),
        # 195,58 лв at the fixed rate.
        Bill(id=3, amount_cents=19558, currency="BGN"),
        Bill(id=4, amount_cents=999900, currency="USD"),
    ]

    assert euro_total(bills) == (4718 + 100 + 10000, 1)
    assert euro_total([]) == (0, 0)


def test_a_sum_is_written_as_the_chat_writes_it():
    assert money(4718) == "47,18 €"
    assert money(5) == "0,05 €"
    assert money(123450) == "1 234,50 €"
    assert money(123456789) == "1 234 567,89 €"


def test_the_count_of_the_bills():
    data = Bills(bills=[Bill(**UNPAID_LATER), Bill(**DEBIT)], standing=[STANDING])
    assert count_line(data) == "сметки: 2 · за плащане: 1 · постоянни: 1"
    assert count_line(Bills(bills=[Bill(**DEBIT)])) == "сметки: 1 · за плащане: 0"


def test_when_a_reminder_comes():
    assert when_line(Reminder(**REMINDER)) == (
        "Следващото: утре, сряда, 25.11.2026, в 09:00"
    )
    daily = Reminder(**{**REMINDER, "repeat": "всеки ден"})
    assert when_line(daily).endswith(" · всеки ден")
    # The backend says the early sending in "next" itself: it is shown once, as it is (Ф6;
    # before, "(седмица преди 12.12) (ден преди деня)").
    early = Reminder(
        **{
            **REMINDER,
            "early": True,
            "next": "петък, 05.12.2026, в 09:00 (седмица преди 12.12)",
            "repeat": "всяка година на 12 декември",
        }
    )
    assert when_line(early) == (
        "Следващото: петък, 05.12.2026, в 09:00 (седмица преди 12.12)"
        " · всяка година на 12 декември"
    )
    assert "ден преди деня" not in when_line(early)
    assert reminders_label(1) == "1 напомняне"
    assert reminders_label(3) == "3 напомняния"


def test_the_icon_of_each_state():
    ok, ok_color = state_icon(StatusCheck(state="ok"))
    off, _ = state_icon(StatusCheck(state="off"))
    bad, bad_color = state_icon(StatusCheck(state="problem"))
    odd, _ = state_icon(StatusCheck(state="нещо ново"))
    assert ok == ft.Icons.CHECK_CIRCLE
    assert off == ft.Icons.PAUSE_CIRCLE
    assert bad == odd == ft.Icons.ERROR, "an unknown state is a problem"
    assert ok_color != bad_color


def test_the_count_line_of_the_state():
    status = SystemStatus(**STATUS)
    assert status_count_line(status).startswith("1 проблем · проверено в ")
    status.checks = status.checks[:2]
    assert status_count_line(status).startswith(ALL_OK_TEXT)


# --------------------------------------------------------------------- the views
def texts(control: ft.Control) -> list[str]:
    """Every text under a control, in order."""
    out = []
    if isinstance(control, ft.Text) and control.value:
        out.append(control.value)
    for attr in ("content", "controls"):
        child = getattr(control, attr, None)
        if isinstance(child, list):
            for c in child:
                out.extend(texts(c))
        elif isinstance(child, ft.Control):
            out.extend(texts(child))
    return out


def all_texts(view) -> list[str]:
    return [t for c in view.list_column.controls for t in texts(c)]


def bills_api(data: dict):
    api_client = MagicMock(spec=APIClient)
    api_client.list_bills = AsyncMock(return_value=Bills(**data))
    return api_client


@pytest.mark.asyncio
async def test_the_bills_tab_shows_what_to_pay_first(mock_page):
    view = BillsView(
        mock_page,
        bills_api(
            {
                "bills": [DEBIT, UNPAID_LATER, UNPAID_SOONER],
                "standing": [STANDING],
                "truncated": True,
            }
        ),
    )

    await view.load()

    shown = all_texts(view)
    headings = [t for t in shown if t.endswith(")")]
    assert headings == ["За плащане (2)", "Постоянни (1)", "Платени и автоматични (1)"]
    assert shown.index("Зъболекар · ток") < shown.index("Стадтверке · ток")
    assert shown.index("Стадтверке · ток") < shown.index("Нетфликс · абонаменти")
    assert shown.index("Нетфликс · абонаменти") < shown.index("Телеком · ток")
    assert "тегли се от сметката · всеки месец на 28-о число" in shown
    assert shown[-1] == TRUNCATED_TEXT
    assert view.count.value == "сметки: 3 · за плащане: 2 · постоянни: 1"
    assert view.progress.visible is False


@pytest.fixture
def on_the_tenth(monkeypatch):
    monkeypatch.setattr(bills_module, "today", lambda: TODAY)


@pytest.mark.asyncio
async def test_the_tab_says_how_much_is_to_pay_and_how_much_is_late(
    mock_page, on_the_tenth
):
    dollars = {**UNPAID_LATER, "id": 5, "currency": "USD", "amount": "10,00 USD"}
    view = BillsView(
        mock_page,
        bills_api({"bills": [UNPAID_LATER, UNPAID_SOONER, DEBIT, dollars]}),
    )

    await view.load()

    total = view.list_column.controls[0]
    assert texts(total) == [
        "Общо за плащане",
        "94,36 €",
        "Просрочени: 1 сметка, 47,18 €",
        "Без 1 сметка в друга валута.",
    ]


@pytest.mark.asyncio
async def test_only_a_late_bill_is_red(mock_page, on_the_tenth):
    view = BillsView(
        mock_page, bills_api({"bills": [UNPAID_LATER, UNPAID_SOONER, DEBIT]})
    )

    await view.load()

    cards = {
        texts(c)[0]: c for c in view.list_column.controls if isinstance(c, ft.Container)
    }
    late, later = cards["Зъболекар · ток"], cards["Стадтверке · ток"]
    assert late.border == ft.Border.all(1, theme.PROBLEM)
    assert "просрочена с 2 дни" in texts(late)
    amount = late.content.controls[0].controls[1]
    assert (amount.value, amount.color) == ("47,18 €", theme.PROBLEM)
    assert later.border is None
    assert later.content.controls[0].controls[1].color is None


@pytest.mark.asyncio
async def test_with_nothing_to_pay_there_is_no_sum(mock_page):
    view = BillsView(mock_page, bills_api({"bills": [DEBIT]}))

    await view.load()

    assert "Общо за плащане" not in all_texts(view)


@pytest.mark.asyncio
async def test_no_bills_says_how_to_add_one(mock_page):
    view = BillsView(mock_page, bills_api({}))

    await view.load()

    assert all_texts(view) == [BILLS_EMPTY]
    assert view.count.value == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 405])
async def test_a_backend_without_the_bills_says_why(mock_page, status):
    api_client = bills_api({})
    api_client.list_bills = AsyncMock(side_effect=APIError(status, "not found"))
    view = BillsView(mock_page, api_client)

    await view.load()

    assert view.notice.value == BILLS_OLD
    assert "рестартирай" in BILLS_OLD
    assert "BILLS_ENABLED" not in BILLS_OLD
    assert view.progress.visible is False


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [APIError(500, "boom"), httpx.ConnectError("x")])
async def test_a_failed_load_says_so_and_keeps_what_it_showed(mock_page, error):
    api_client = bills_api({"bills": [UNPAID_LATER]})
    view = BillsView(mock_page, api_client)
    await view.load()
    api_client.list_bills = AsyncMock(side_effect=error)

    await view.load()

    assert "Грешка при зареждане на сметките" in view.notice.value
    assert "Стадтверке · ток" in all_texts(view)


@pytest.mark.asyncio
async def test_a_load_that_was_overtaken_does_not_overwrite_the_newer_one(mock_page):
    view = BillsView(mock_page, bills_api({}))

    async def slow(*_a):
        view._load_seq += 1  # another load started while this one waited
        return Bills(bills=[Bill(**UNPAID_LATER)])

    view.api_client.list_bills = AsyncMock(side_effect=slow)

    await view.load()

    assert view.list_column.controls == []


def switch_of(view) -> ft.Switch:
    """The switch of the first standing bill shown."""
    found = []

    def walk(control):
        if isinstance(control, ft.Switch):
            found.append(control)
        for attr in ("content", "controls"):
            child = getattr(control, attr, None)
            for c in child if isinstance(child, list) else [child]:
                if isinstance(c, ft.Control):
                    walk(c)

    for control in view.list_column.controls:
        walk(control)
    return found[0]


REMINDING = {
    **STANDING,
    "reminds": True,
    "remind_when": "напомням в 09:00 ден преди всяко плащане",
}


@pytest.mark.asyncio
async def test_a_standing_bill_shows_its_reminder_on_a_switch(mock_page):
    view = BillsView(mock_page, bills_api({"standing": [REMINDING]}))
    await view.load()

    switch = switch_of(view)
    assert switch.label == SWITCH_LABEL
    assert switch.value is True
    assert "напомням в 09:00 ден преди всяко плащане" in all_texts(view)

    switch.on_change(MagicMock(control=MagicMock(value=False)))

    task, standing, on = mock_page.run_task.call_args.args
    assert task == view.set_reminder
    assert (standing.id, on) == (9, False)


@pytest.mark.asyncio
async def test_a_switch_that_is_off_says_no_time(mock_page):
    off = {**REMINDING, "reminds": False}  # a stale time is not shown
    view = BillsView(mock_page, bills_api({"standing": [off]}))
    await view.load()

    assert switch_of(view).value is False
    assert not any(t.startswith("напомням") for t in all_texts(view))


@pytest.fixture
def bill_snackbars(monkeypatch):
    shown = MagicMock()
    monkeypatch.setattr(bills_module, "show_snackbar", shown)
    return shown


@pytest.mark.asyncio
async def test_switching_says_what_was_done_and_loads_again(mock_page, bill_snackbars):
    api_client = bills_api({"standing": [STANDING]})
    api_client.set_standing_reminder = AsyncMock(
        return_value=StandingReminderResult(message="Готово.", changed=True)
    )
    view = BillsView(mock_page, api_client)

    await view.set_reminder(StandingBill(**STANDING), True)

    api_client.set_standing_reminder.assert_awaited_once_with(9, True)
    assert bill_snackbars.call_args.args[1] == "Готово."
    assert bill_snackbars.call_args.kwargs == {"success": True}
    api_client.list_bills.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "said"),
    [
        (APIError(404, "not found"), GONE_TEXT),
        (APIError(500, "boom"), "Грешка при напомнянето"),
        (httpx.ConnectError("x"), "Грешка при напомнянето"),
    ],
)
async def test_a_failed_switch_says_why_and_shows_what_the_backend_has(
    mock_page, bill_snackbars, error, said
):
    api_client = bills_api({"standing": [STANDING]})
    api_client.set_standing_reminder = AsyncMock(side_effect=error)
    view = BillsView(mock_page, api_client)

    await view.set_reminder(StandingBill(**STANDING), True)

    assert bill_snackbars.call_args.args[1].startswith(said)
    assert "success" not in bill_snackbars.call_args.kwargs
    # Read again, so the switch goes back to what is true.
    api_client.list_bills.assert_awaited_once()


def reminders_api(items=None, removed=None):
    api_client = MagicMock(spec=APIClient)
    api_client.list_reminders = AsyncMock(
        return_value=[Reminder(**r) for r in (items or [])]
    )
    api_client.cancel_reminder = AsyncMock()
    api_client.list_removed_reminders = AsyncMock(
        return_value=[Reminder(**r) for r in (removed or [])]
    )
    api_client.restore_reminder = AsyncMock()
    return api_client


@pytest.fixture
def snackbars(monkeypatch):
    shown = MagicMock()
    monkeypatch.setattr(reminders_module, "show_snackbar", shown)
    monkeypatch.setattr(ui_utils_module, "show_snackbar", shown)
    return shown


@pytest.mark.asyncio
async def test_the_reminders_tab_lists_them(mock_page):
    view = RemindersView(mock_page, reminders_api([REMINDER]))

    await view.load()

    assert all_texts(view) == [
        "да платя тока",
        "Следващото: утре, сряда, 25.11.2026, в 09:00",
    ]
    assert view.count.value == "1 напомняне"

    view.api_client.list_reminders = AsyncMock(return_value=[])
    await view.load()
    assert all_texts(view) == [REMINDERS_EMPTY]


@pytest.mark.asyncio
async def test_the_button_of_a_card_cancels_that_reminder(mock_page):
    view = RemindersView(
        mock_page, reminders_api([REMINDER, {**REMINDER, "id": 8, "text": "друго"}])
    )
    await view.load()

    row = view.list_column.controls[1].content.controls[0]
    row.controls[1].on_click(None)

    task, reminder = mock_page.run_task.call_args.args
    assert task == view.cancel_reminder
    assert reminder.id == 8


@pytest.mark.asyncio
async def test_cancelling_asks_first_and_then_loads_again(
    mock_page, snackbars, monkeypatch
):
    confirm = AsyncMock(return_value=True)
    monkeypatch.setattr(reminders_module, "confirm_dialog", confirm)
    api_client = reminders_api()
    view = RemindersView(mock_page, api_client)

    await view.cancel_reminder(Reminder(**REMINDER))

    assert "„да платя тока“" in confirm.call_args.args[2]
    api_client.cancel_reminder.assert_awaited_once_with(7)
    api_client.list_reminders.assert_awaited_once()
    assert_undo_offered(mock_page, view, 7)
    snackbars.assert_not_called()


def assert_undo_offered(mock_page, view, reminder_id):
    """The snackbar after a removal says so and offers "Отмени" for 10 seconds;
    "Отмени" brings that reminder back."""
    bar = mock_page.show_dialog.call_args.args[0]
    assert isinstance(bar, ft.SnackBar)
    assert bar.content.value == CANCELLED_TEXT
    assert bar.action.label == "Отмени"
    assert bar.duration == ft.Duration(seconds=10)

    mock_page.run_task.reset_mock()
    bar.action.on_click(None)
    task, reminder = mock_page.run_task.call_args.args
    assert task == view.restore_reminder
    assert reminder.id == reminder_id


@pytest.mark.asyncio
async def test_declining_cancels_nothing(mock_page, snackbars, monkeypatch):
    monkeypatch.setattr(
        reminders_module, "confirm_dialog", AsyncMock(return_value=False)
    )
    api_client = reminders_api()
    view = RemindersView(mock_page, api_client)

    await view.cancel_reminder(Reminder(**REMINDER))

    api_client.cancel_reminder.assert_not_awaited()
    snackbars.assert_not_called()


@pytest.mark.asyncio
async def test_a_failed_cancel_is_an_error_and_nothing_reloads(
    mock_page, snackbars, monkeypatch
):
    monkeypatch.setattr(
        reminders_module, "confirm_dialog", AsyncMock(return_value=True)
    )
    api_client = reminders_api()
    api_client.cancel_reminder = AsyncMock(side_effect=APIError(500, "boom"))
    view = RemindersView(mock_page, api_client)

    await view.cancel_reminder(Reminder(**REMINDER))

    snackbars.assert_called_once()
    assert "success" not in snackbars.call_args.kwargs
    api_client.list_reminders.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_reminder_gone_already_is_not_an_error(
    mock_page, snackbars, monkeypatch
):
    monkeypatch.setattr(
        reminders_module, "confirm_dialog", AsyncMock(return_value=True)
    )
    api_client = reminders_api()
    api_client.cancel_reminder = AsyncMock(side_effect=APIError(404, "not found"))
    view = RemindersView(mock_page, api_client)

    await view.cancel_reminder(Reminder(**REMINDER))

    api_client.list_reminders.assert_awaited_once()
    # Taken away from another place, it can still come back from here.
    assert_undo_offered(mock_page, view, 7)
    snackbars.assert_not_called()


@pytest.mark.asyncio
async def test_the_removed_ones_are_under_the_list_with_a_way_back(mock_page):
    removed = {**REMINDER, "id": 11, "text": "да се обадя"}
    view = RemindersView(mock_page, reminders_api([REMINDER], removed=[removed]))

    await view.load()

    assert all_texts(view) == [
        "да платя тока",
        "Следващото: утре, сряда, 25.11.2026, в 09:00",
        "Махнати (1)",
        REMOVED_ABOUT,
        "да се обадя",
        "Следващото: утре, сряда, 25.11.2026, в 09:00",
    ]
    assert view.count.value == "1 напомняне", "the removed ones are not counted"

    row = view.list_column.controls[-1].content.controls[0]
    row.controls[1].on_click(None)
    task, reminder = mock_page.run_task.call_args.args
    assert task == view.restore_reminder
    assert reminder.id == 11


@pytest.mark.asyncio
async def test_with_none_active_the_removed_ones_still_show(mock_page):
    view = RemindersView(mock_page, reminders_api([], removed=[REMINDER]))

    await view.load()

    assert all_texts(view)[:2] == [REMINDERS_EMPTY, "Махнати (1)"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [APIError(404, "not found"), APIError(500, "boom"), httpx.ConnectError("x")],
)
async def test_without_the_removed_list_the_tab_shows_the_rest(mock_page, error):
    api_client = reminders_api([REMINDER])
    api_client.list_removed_reminders = AsyncMock(side_effect=error)
    view = RemindersView(mock_page, api_client)

    await view.load()

    assert all_texts(view) == [
        "да платя тока",
        "Следващото: утре, сряда, 25.11.2026, в 09:00",
    ]
    assert view.notice.visible is False


@pytest.mark.asyncio
async def test_an_overtaken_load_adds_no_removed_ones(mock_page):
    api_client = reminders_api([REMINDER])
    view = RemindersView(mock_page, api_client)

    async def slow(*_a):
        view._load_seq += 1  # another load started while this one waited
        return [Reminder(**{**REMINDER, "id": 11})]

    api_client.list_removed_reminders = AsyncMock(side_effect=slow)

    await view.load()

    assert "Махнати (1)" not in all_texts(view)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 405])
async def test_a_backend_without_the_removed_list_is_not_a_warning(
    mock_page, caplog, status
):
    api_client = reminders_api([REMINDER])
    api_client.list_removed_reminders = AsyncMock(
        side_effect=APIError(status, "not found")
    )
    caplog.set_level(logging.WARNING, logger="views.reminders")

    await RemindersView(mock_page, api_client).load()

    assert caplog.records == []


@pytest.mark.asyncio
async def test_a_restore_says_so_and_loads_again(mock_page, snackbars):
    api_client = reminders_api()
    view = RemindersView(mock_page, api_client)

    await view.restore_reminder(Reminder(**REMINDER))

    api_client.restore_reminder.assert_awaited_once_with(7)
    assert snackbars.call_args.args[1] == RESTORED_TEXT
    assert snackbars.call_args.kwargs == {"success": True}
    api_client.list_reminders.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "said"),
    [
        (APIError(404, "not found"), NOT_RESTORED_TEXT),
        (APIError(500, "boom"), "Грешка при връщане на напомнянето"),
        (httpx.ConnectError("x"), "Грешка при връщане на напомнянето"),
    ],
)
async def test_a_reminder_that_cannot_come_back_says_why(
    mock_page, snackbars, error, said
):
    api_client = reminders_api()
    api_client.restore_reminder = AsyncMock(side_effect=error)
    view = RemindersView(mock_page, api_client)

    await view.restore_reminder(Reminder(**REMINDER))

    assert snackbars.call_args.args[1].startswith(said)
    assert "success" not in snackbars.call_args.kwargs
    api_client.list_reminders.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_state_tab_shows_each_check_and_when_the_server_started(mock_page):
    api_client = MagicMock(spec=APIClient)
    api_client.system_status = AsyncMock(return_value=SystemStatus(**STATUS))
    view = SystemStatusView(mock_page, api_client)

    await view.load()

    shown = all_texts(view)
    assert shown[:6] == [
        "База данни",
        "отговаря (2 ms)",
        "Telegram",
        "изключен",
        "Автоматичен бекъп",
        "няма бекъп",
    ]
    assert shown[-1].startswith("Сървърът работи от ")
    assert "код" not in shown[-1], "an older backend does not say its commit"
    assert view.count.value.startswith("1 проблем")


def test_the_state_tab_names_the_code_that_runs():
    code = {"commit": "0095ae1", "committed_at": "2026-12-27T12:41:56Z"}
    line = started_line(SystemStatus(**STATUS, code=code))
    assert line.startswith("Сървърът работи от 06.12.2026")
    assert " · код 0095ae1 от 27.12.2026 " in line
    assert "git" not in line

    changed = started_line(SystemStatus(**STATUS, code=code | {"uncommitted": True}))
    assert changed.endswith("и промени, които не са в git")
    assert started_line(SystemStatus()) == ""


@pytest.mark.asyncio
async def test_an_older_backend_has_no_state(mock_page):
    api_client = MagicMock(spec=APIClient)
    api_client.system_status = AsyncMock(side_effect=APIError(404, "not found"))
    view = SystemStatusView(mock_page, api_client)

    await view.load()

    assert view.notice.value == STATUS_OLD


def test_each_tab_loads_itself_when_mounted(mock_page):
    for view_class in (BillsView, RemindersView, SystemStatusView):
        mock_page.run_task.reset_mock()
        view = view_class(mock_page, MagicMock(spec=APIClient))
        view.did_mount()
        mock_page.run_task.assert_called_once_with(view.load)
        view.will_unmount()


def test_the_module_names_the_text_it_shows():
    # The bills module is what the tab reads its texts from; a rename shows here.
    assert bills_module.TITLE == "Сметки"


# ------------------------------------------------------ with a real Flet session
@pytest.mark.asyncio
async def test_flet_accepts_the_three_tabs_and_their_cards():
    """The mocks cannot say whether Flet takes the controls; a real session can."""
    from helpers import real_session

    api_client = MagicMock(spec=APIClient)
    api_client.list_bills = AsyncMock(
        return_value=Bills(
            bills=[Bill(**UNPAID_LATER), Bill(**DEBIT)],
            standing=[STANDING, REMINDING],
            truncated=True,
        )
    )
    api_client.list_reminders = AsyncMock(return_value=[Reminder(**REMINDER)])
    api_client.list_removed_reminders = AsyncMock(
        return_value=[Reminder(**{**REMINDER, "id": 11})]
    )
    api_client.system_status = AsyncMock(return_value=SystemStatus(**STATUS))

    for view_class in (BillsView, RemindersView, SystemStatusView):
        session, connection = real_session()
        page = session.page
        view = view_class(page, api_client)
        page.add(view)
        connection.sent.clear()

        await view.load()

        assert connection.sent, f"{view_class.__name__}: loading changed nothing"
        assert view.list_column.controls
        assert view.notice.visible is False


# ================================================================== "Платих"
def paid_or_not(id_: int, unpaid: bool = True, issuer: str = "ЕВН", kind: str = ""):
    return Bill(id=id_, issuer=issuer, kind_name=kind, unpaid=unpaid)


def test_the_message_has_the_number_the_backend_counts():
    # The list of the backend is the newest first, and it counts from its end.
    listed = [
        paid_or_not(9, issuer="Вода"),
        paid_or_not(8, unpaid=False),
        paid_or_not(7, issuer="", kind="ток"),
        paid_or_not(6, issuer="", kind=""),
    ]

    assert pay_text(listed, 6) == "платих сметка № 1"
    assert pay_text(listed, 7) == "платих сметка № 2 (ток)"
    assert pay_text(listed, 9) == "платих сметка № 3 (Вода)"
    assert pay_text(listed, 8) is None, "paid meanwhile"
    assert pay_text(listed, 5) is None, "gone"


def test_a_long_name_and_a_long_list_still_make_a_message_the_backend_reads():
    listed = [paid_or_not(n, issuer="Дълго име " * 20) for n in range(120, 0, -1)]

    assert len(pay_text(listed, 1)) <= 100
    assert "№" not in pay_text(listed, 120), "a number has up to two digits there"
    assert "№ 99 " in pay_text(listed, 99)


def pay_buttons(card: ft.Container) -> list[ft.TextButton]:
    return [
        button
        for row in card.content.controls
        if isinstance(row, ft.Row)
        for button in row.controls
        if isinstance(button, ft.TextButton) and button.content == PAY_LABEL
    ]


def test_only_a_bill_still_to_pay_has_the_button():
    pressed = []
    day = date(2026, 12, 22)

    (button,) = pay_buttons(bill_card(paid_or_not(1), day, pressed.append))
    button.on_click(None)

    assert [bill.id for bill in pressed] == [1]
    assert pay_buttons(bill_card(paid_or_not(1, unpaid=False), day, print)) == []
    assert pay_buttons(bill_card(paid_or_not(1), day)) == []


@pytest.fixture
def paying(mock_page, mock_api_client):
    view = BillsView(mock_page, mock_api_client)
    view.on_pay = MagicMock()
    view.load = AsyncMock()
    return view


@pytest.mark.asyncio
async def test_the_number_is_of_the_list_as_it_is_now(paying, mock_api_client):
    mock_api_client.list_bills = AsyncMock(
        return_value=Bills(bills=[paid_or_not(2), paid_or_not(1, unpaid=False)])
    )

    paying.on_pay_click(paid_or_not(2))
    paying.page_ref.run_task.assert_called_once_with(paying.pay, paid_or_not(2))
    await paying.pay(paid_or_not(2))

    paying.on_pay.assert_called_once_with("платих сметка № 1 (ЕВН)")


@pytest.mark.asyncio
async def test_a_bill_paid_meanwhile_is_said_and_the_list_is_read_again(
    paying, mock_api_client, monkeypatch
):
    notices = []
    monkeypatch.setattr(
        bills_module, "show_notice", lambda _p, text: notices.append(text)
    )
    mock_api_client.list_bills = AsyncMock(
        return_value=Bills(bills=[paid_or_not(2, unpaid=False)])
    )

    await paying.pay(paid_or_not(2))

    assert notices == [NOT_UNPAID_TEXT]
    paying.load.assert_awaited_once()
    paying.on_pay.assert_not_called()


@pytest.mark.asyncio
async def test_without_the_list_no_number_is_guessed(
    paying, mock_api_client, monkeypatch, caplog
):
    said = []
    monkeypatch.setattr(
        bills_module, "show_snackbar", lambda _p, text: said.append(text)
    )
    mock_api_client.list_bills = AsyncMock(side_effect=httpx.ConnectError("refused"))

    await paying.pay(paid_or_not(2))

    assert len(said) == 1 and said[0].startswith("Грешка при отбелязването")
    assert "bill 2" in caplog.text
    paying.on_pay.assert_not_called()
