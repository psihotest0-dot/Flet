"""The tab "Сметки": the bills the backend keeps (the backend's P102, ``GET /v1/bills``).

A bill is read from its PDF or picture in the chat (the menu "Сметка"), kept with the
user's "да" and marked paid with "платих …"; here the bills are read: what is still
to pay (the nearest due day first), the standing bills and the rest, newest first.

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
from views.ui_utils import error_detail, is_unexpected, show_snackbar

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
OLD_BACKEND_TEXT = (
    "Бекендът не дава сметките: или е по-стар (рестартирай го с новия код), "
    "или сметките са изключени (BILLS_ENABLED)."
)
TRUNCATED_TEXT = "Показани са най-новите 200 сметки; за сбор от всички питай в чата."
SWITCH_LABEL = "Напомняне"
GONE_TEXT = "Тази постоянна сметка я няма вече."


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


def how_line(payment_name: str, repeat_name: str = "") -> str:
    """How a bill is paid and how often it comes."""
    return " · ".join(part for part in (payment_name, repeat_name) if part)


def heading(issuer: str, kind_name: str, amount: str) -> ft.Row:
    name = " · ".join(part for part in (issuer, kind_name) if part)
    return ft.Row(
        [
            ft.Text(name, weight=ft.FontWeight.BOLD, expand=True, selectable=True),
            ft.Text(amount, weight=ft.FontWeight.BOLD, selectable=True),
        ]
    )


def bill_card(bill: Bill) -> ft.Container:
    lines: list[ft.Control] = [heading(bill.issuer, bill.kind_name, bill.amount)]
    for text in (dates_line(bill), how_line(bill.payment_name, bill.repeat_name)):
        if text:
            lines.append(muted(text))
    if bill.summary:
        lines.append(ft.Text(bill.summary, selectable=True))
    return card(*lines)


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

    async def fetch(self) -> Bills:
        return await self.api_client.list_bills()

    def render(self, data: Bills) -> tuple[str, list[ft.Control]]:
        if not data.bills and not data.standing:
            return "", [ft.Text(EMPTY_TEXT, color=theme.MUTED)]
        controls: list[ft.Control] = []
        unpaid = to_pay(data.bills)
        if unpaid:
            controls.append(section(f"За плащане ({len(unpaid)})"))
            controls.extend(bill_card(b) for b in unpaid)
        if data.standing:
            controls.append(section(f"Постоянни ({len(data.standing)})"))
            controls.extend(standing_card(s, self.on_switch) for s in data.standing)
        rest = [b for b in data.bills if not b.unpaid]
        if rest:
            controls.append(section(f"Платени и автоматични ({len(rest)})"))
            controls.extend(bill_card(b) for b in rest)
        if data.truncated:
            controls.append(ft.Text(TRUNCATED_TEXT, color=theme.MUTED))
        return count_line(data), controls

    def on_switch(self, standing: StandingBill, on: bool) -> None:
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
