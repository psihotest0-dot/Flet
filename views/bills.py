"""The tab "Сметки": the bills the backend keeps (the backend's P102, ``GET /v1/bills``).

A bill is read from its PDF or picture in the chat (the menu "Сметка"), kept with the
user's "да" and marked paid with "платих …"; here the bills are read: what is still
to pay (the nearest due day first), the standing bills and the rest, newest first.
Over them stands how much is to pay in all, and how much of it is past its due day; such
a bill is red. The sums are made as the backend makes them for the chat, so that the tab
and Lili say the same number: in euro, the lev at its fixed rate, another currency left
out and said so.

"Платих" on a bill still to pay opens the chat with "платих сметка № 2 (…)" ready in the
field: the sending of it is the yes (``pay_text``).

A standing bill has a switch for its reminder (Ф2, ``POST /v1/bills/standing/{id}/
reminder``): what "<име> без напомняне" does in the chat after the yes; the switch is
the yes, and turning it back undoes it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date

import flet as ft

from api.errors import APIError
from api.models import Bill, Bills, StandingBill
from views import theme
from views.read_tab import ReadTab, card, muted, section
from views.ui_utils import error_detail, is_unexpected, show_notice, show_snackbar

logger = logging.getLogger(__name__)

TITLE = "Сметки"
ABOUT_TEXT = (
    "Записаните сметки: какво остава за плащане, постоянните и всички останали. "
    "Сметка се добавя от менюто „Сметка“ в чата, а „платих …“ я отбелязва. "
    "Напомнянето за постоянна сметка се пуска и спира с бутона до нея."
)
EMPTY_TEXT = (
    "Още няма записани сметки. Качи PDF или снимка от менюто „Сметка“ в чата и кажи "
    "„да“, за да я запазя."
)
OLD_BACKEND_TEXT = "Бекендът не дава сметките: по-стар е — рестартирай го с новия код."
TRUNCATED_TEXT = "Показани са най-новите 200 сметки; за сбор от всички питай в чата."
TOTAL_LABEL = "Общо за плащане"
# Bulgaria took the euro at it on 2026-01-01 (``bgnPerEuro`` of the backend).
BGN_PER_EURO = 1.95583
# This many days before its due day a bill starts to say how much time is left.
SOON_DAYS = 3
SWITCH_LABEL = "Напомняне"
GONE_TEXT = "Тази постоянна сметка я няма вече."
PAY_LABEL = "Платих"
PAY_TOOLTIP = "Отваря чата с готово съобщение; изпрати го и сметката е отбелязана"
NOT_UNPAID_TEXT = "Тази сметка вече не чака плащане."
# The number of a bill the backend reads in a message has up to two digits.
MAX_PAY_NUMBER = 99
MAX_PAY_NAME_CHARS = 40


def day_label(day: date | None) -> str:
    """A day as the chat says it: "15.11.2026"."""
    return f"{day:%d.%m.%Y}" if day else ""


def dates_line(bill: Bill) -> str:
    """The days of a bill: "падеж 15.11.2026 · фактура 01.11.2026"."""
    parts = []
    if bill.due_date:
        parts.append(f"падеж {day_label(bill.due_date)}")
    if bill.invoice_date:
        parts.append(f"фактура {day_label(bill.invoice_date)}")
    if bill.paid_date:
        parts.append(f"платена {day_label(bill.paid_date)}")
    return " · ".join(parts)


def today() -> date:
    """The day here, on this computer."""
    return date.today()


def days_label(count: int) -> str:
    """ "1 ден", "3 дни"."""
    return "1 ден" if count == 1 else f"{count} дни"


def bills_label(count: int) -> str:
    """ "1 сметка", "3 сметки"."""
    return "1 сметка" if count == 1 else f"{count} сметки"


def is_overdue(bill: Bill, day: date) -> bool:
    """Whether the bill is still to pay and its due day has passed."""
    return bill.unpaid and bill.due_date is not None and bill.due_date < day


def due_note(bill: Bill, day: date) -> tuple[str, str] | None:
    """``(words, colour)`` for a bill that is late or nearly due, else ``None``."""
    if not bill.unpaid or bill.due_date is None:
        return None
    left = (bill.due_date - day).days
    if left < 0:
        return f"просрочена с {days_label(-left)}", theme.PROBLEM
    if left == 0:
        return "падежът е днес", theme.ATTENTION
    if left == 1:
        return "падежът е утре", theme.ATTENTION
    if left <= SOON_DAYS:
        return f"остават {days_label(left)}", theme.ATTENTION
    return None


def euro_cents(bill: Bill) -> int | None:
    """The amount in euro cents; ``None`` for a currency with no fixed rate to it."""
    currency = bill.currency.strip().upper()
    if currency in ("", "EUR", "€"):
        return bill.amount_cents
    if currency == "BGN":
        return int(bill.amount_cents / BGN_PER_EURO + 0.5)
    return None


def euro_total(bills: list[Bill]) -> tuple[int, int]:
    """The sum in euro cents, and how many bills it leaves out (another currency)."""
    cents = [euro_cents(bill) for bill in bills]
    return sum(c for c in cents if c is not None), cents.count(None)


def money(cents: int) -> str:
    """A sum as the chat says it: "47,18 €", "1 234,50 €"."""
    whole = f"{cents // 100:,}".replace(",", " ")
    return f"{whole},{cents % 100:02d} €"


def total_card(unpaid: list[Bill], day: date) -> ft.Container:
    """How much is to pay in all, and how much of it is late."""
    cents, left_out = euro_total(unpaid)
    lines: list[ft.Control] = [
        ft.Row(
            [
                ft.Text(TOTAL_LABEL, weight=ft.FontWeight.BOLD, expand=True),
                ft.Text(
                    money(cents), size=20, weight=ft.FontWeight.BOLD, selectable=True
                ),
            ]
        )
    ]
    late = [bill for bill in unpaid if is_overdue(bill, day)]
    if late:
        late_cents, _left_out = euro_total(late)
        lines.append(
            ft.Text(
                f"Просрочени: {bills_label(len(late))}, {money(late_cents)}",
                color=theme.PROBLEM,
                selectable=True,
            )
        )
    if left_out:
        lines.append(muted(f"Без {bills_label(left_out)} в друга валута."))
    return card(*lines)


def how_line(payment_name: str, repeat_name: str = "") -> str:
    """How a bill is paid and how often it comes."""
    return " · ".join(part for part in (payment_name, repeat_name) if part)


def heading(
    issuer: str, kind_name: str, amount: str, amount_color: str | None = None
) -> ft.Row:
    """The first line of a card: who the bill is from and what for, and the amount."""
    name = " · ".join(part for part in (issuer, kind_name) if part)
    return ft.Row(
        [
            ft.Text(name, weight=ft.FontWeight.BOLD, expand=True, selectable=True),
            ft.Text(
                amount, weight=ft.FontWeight.BOLD, color=amount_color, selectable=True
            ),
        ]
    )


def pay_text(bills: list[Bill], bill_id: int) -> str | None:
    """The message that marks the bill paid in the chat; ``None``: it is not to be paid.

    The backend finds the bill by its number: its place among the unpaid ones, counted
    from the end of its own list (``Service.Unpaid`` of the backend; ``bills`` is that
    list, as it was just read). The name in the brackets is for the user.
    """
    unpaid = [bill for bill in reversed(bills) if bill.unpaid]
    for number, bill in enumerate(unpaid, start=1):
        if bill.id == bill_id:
            name = (bill.issuer or bill.kind_name)[:MAX_PAY_NAME_CHARS].strip()
            if number > MAX_PAY_NUMBER:
                return f"платих {name}"
            return f"платих сметка № {number}" + (f" ({name})" if name else "")
    return None


def bill_card(
    bill: Bill, day: date, on_pay: Callable[[Bill], None] | None = None
) -> ft.Container:
    """The card of a bill on the day ``day``; one past its due day has a red frame.

    With ``on_pay`` a bill still to pay has the button "Платих", which calls it.
    """
    late = is_overdue(bill, day)
    lines: list[ft.Control] = [
        heading(
            bill.issuer, bill.kind_name, bill.amount, theme.PROBLEM if late else None
        )
    ]
    note = due_note(bill, day)
    if note:
        words, color = note
        lines.append(ft.Text(words, size=12, color=color, weight=ft.FontWeight.BOLD))
    for text in (dates_line(bill), how_line(bill.payment_name, bill.repeat_name)):
        if text:
            lines.append(muted(text))
    if bill.summary:
        lines.append(ft.Text(bill.summary, selectable=True))
    if on_pay is not None and bill.unpaid:
        lines.append(
            ft.Row(
                [
                    ft.TextButton(
                        PAY_LABEL,
                        icon=ft.Icons.CHECK,
                        tooltip=PAY_TOOLTIP,
                        on_click=lambda e: on_pay(bill),
                    )
                ],
                alignment=ft.MainAxisAlignment.END,
            )
        )
    shown = card(*lines)
    if late:
        shown.border = ft.Border.all(1, theme.PROBLEM)
    return shown


def standing_card(
    standing: StandingBill,
    on_switch: Callable[[StandingBill, bool], None] | None = None,
) -> ft.Container:
    """The card of a standing bill; with ``on_switch`` it has the switch of its
    reminder, which calls ``on_switch(standing, on)``."""
    lines: list[ft.Control] = [
        heading(standing.issuer, standing.kind_name, standing.amount),
        muted(how_line(standing.payment_name, standing.when)),
    ]
    if standing.summary:
        lines.append(ft.Text(standing.summary, selectable=True))
    if on_switch is not None:
        lines.append(
            ft.Row(
                [
                    ft.Switch(
                        label=SWITCH_LABEL,
                        value=standing.reminds,
                        on_change=lambda e, s=standing: on_switch(
                            s, bool(e.control.value)
                        ),
                    ),
                    muted(standing.remind_when if standing.reminds else ""),
                ]
            )
        )
    return card(*lines)


def to_pay(bills: list[Bill]) -> list[Bill]:
    """The bills still to pay, the nearest due day first (one without a day last)."""
    unpaid = [b for b in bills if b.unpaid]
    return sorted(unpaid, key=lambda b: (b.due_date is None, b.due_date or date.min))


def count_line(data: Bills) -> str:
    """The line under the title: "сметки: 5 · за плащане: 2 · постоянни: 1"."""
    unpaid = sum(1 for b in data.bills if b.unpaid)
    parts = [f"сметки: {len(data.bills)}", f"за плащане: {unpaid}"]
    if data.standing:
        parts.append(f"постоянни: {len(data.standing)}")
    return " · ".join(parts)


class BillsView(ReadTab):
    """The tab with the bills; the reminder of a standing bill is switched here."""

    TITLE = TITLE
    ABOUT = ABOUT_TEXT
    WHAT = "на сметките"
    OLD_BACKEND_TEXT = OLD_BACKEND_TEXT
    # Told the message that marks a bill paid (``main`` opens the chat with it).
    on_pay: Callable[[str], None] | None = None

    async def fetch(self) -> Bills:
        """The bills and the standing ones."""
        return await self.api_client.list_bills()

    def render(self, data: Bills) -> tuple[str, list[ft.Control]]:
        """The sum, then the bills by part: to pay, standing, paid. A part with nothing
        in it is not shown.
        """
        if not data.bills and not data.standing:
            return "", [ft.Text(EMPTY_TEXT, color=theme.MUTED)]
        controls: list[ft.Control] = []
        day = today()
        unpaid = to_pay(data.bills)
        if unpaid:
            controls.append(total_card(unpaid, day))
            controls.append(section(f"За плащане ({len(unpaid)})"))
            controls.extend(bill_card(b, day, self.on_pay_click) for b in unpaid)
        if data.standing:
            controls.append(section(f"Постоянни ({len(data.standing)})"))
            controls.extend(standing_card(s, self.on_switch) for s in data.standing)
        rest = [b for b in data.bills if not b.unpaid]
        if rest:
            controls.append(section(f"Платени и автоматични ({len(rest)})"))
            controls.extend(bill_card(b, day) for b in rest)
        if data.truncated:
            controls.append(ft.Text(TRUNCATED_TEXT, color=theme.MUTED))
        return count_line(data), controls

    def on_pay_click(self, bill: Bill) -> None:
        """The button "Платих" of a bill."""
        self.page_ref.run_task(self.pay, bill)

    async def pay(self, bill: Bill) -> None:
        """Hand over the message that marks ``bill`` paid.

        The list is read again first: the number of the bill is its place in it, and a
        bill paid meanwhile (from Telegram) moves the others.
        """
        try:
            data = await self.api_client.list_bills()
        except Exception as ex:
            logger.error(
                "Failed to read the bills for bill %s: %s",
                bill.id,
                ex,
                exc_info=is_unexpected(ex),
            )
            show_snackbar(
                self.page_ref, f"Грешка при отбелязването: {error_detail(ex)}"
            )
            return
        text = pay_text(data.bills, bill.id)
        if text is None:
            show_notice(self.page_ref, NOT_UNPAID_TEXT)
            await self.load()
        elif self.on_pay is not None:
            self.on_pay(text)

    def on_switch(self, standing: StandingBill, on: bool) -> None:
        """The switch of a standing bill was moved: tell the backend."""
        self.page_ref.run_task(self.set_reminder, standing, on)

    async def set_reminder(self, standing: StandingBill, on: bool):
        """Turn the reminder on or off; the list is read again either way, so the
        switch shows what the backend has."""
        try:
            result = await self.api_client.set_standing_reminder(standing.id, on)
        except APIError as ex:
            if ex.status == 404:
                show_snackbar(self.page_ref, GONE_TEXT)
            else:
                logger.error("Failed to switch standing bill %s: %s", standing.id, ex)
                show_snackbar(
                    self.page_ref, f"Грешка при напомнянето: {error_detail(ex)}"
                )
        except Exception as ex:
            logger.error(
                "Failed to switch standing bill %s: %s",
                standing.id,
                ex,
                exc_info=is_unexpected(ex),
            )
            show_snackbar(self.page_ref, f"Грешка при напомнянето: {error_detail(ex)}")
        else:
            show_snackbar(self.page_ref, result.message, success=True)
        await self.load()
