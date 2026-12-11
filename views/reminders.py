"""The tab "Напомняния": the reminders the backend keeps (the backend's P102).

A reminder is made in the chat ("напомни ми …") and kept with the user's "да"; here
the kept ones are read (``GET /v1/reminders``, the next first) and one is cancelled
(``DELETE /v1/reminders/{id}``), as "махни напомнянето" in the chat does.
"""

from __future__ import annotations

import flet as ft

from api.models import Reminder
from views import theme
from views.read_tab import ReadTab, card, muted
from views.ui_utils import confirm_dialog, delete_on_backend, show_snackbar

TITLE = "Напомняния"
ABOUT_TEXT = (
    "Записаните напомняния, първо следващото. Ново се прави в чата: „напомни ми "
    "утре в 9 да платя тока“; ненужно махни с бутона до него."
)
EMPTY_TEXT = (
    "Няма записани напомняния. Кажи в чата например „напомни ми в петък в 18:00 "
    "да се обадя на мама“ и потвърди с „да“."
)
OLD_BACKEND_TEXT = (
    "Бекендът не дава напомнянията: или е по-стар (рестартирай го с новия код), "
    "или напомнянията са изключени (REMINDERS_ENABLED)."
)


def when_line(reminder: Reminder) -> str:
    """When it comes: "Следващото: утре, сряда, 25.11.2026, в 09:00 · всеки ден".

    An early sending is in ``next`` already ("… (седмица преди 12.12)", the backend's
    NextText); a label of the client's own showed it twice, and wrong (Ф6).
    """
    line = f"Следващото: {reminder.next}" if reminder.next else ""
    if reminder.repeat:
        line = f"{line} · {reminder.repeat}" if line else reminder.repeat
    return line


def reminders_label(count: int) -> str:
    """How many: "1 напомняне", "3 напомняния"."""
    return "1 напомняне" if count == 1 else f"{count} напомняния"


class RemindersView(ReadTab):
    """The tab with the reminders: read them and cancel one."""

    TITLE = TITLE
    ABOUT = ABOUT_TEXT
    WHAT = "на напомнянията"
    OLD_BACKEND_TEXT = OLD_BACKEND_TEXT

    async def fetch(self) -> list[Reminder]:
        return await self.api_client.list_reminders()

    def render(self, data: list[Reminder]) -> tuple[str, list[ft.Control]]:
        if not data:
            return "", [ft.Text(EMPTY_TEXT, color=theme.MUTED)]
        return reminders_label(len(data)), [self._card(r) for r in data]

    def _card(self, reminder: Reminder) -> ft.Container:
        return card(
            ft.Row(
                [
                    ft.Text(
                        reminder.text,
                        weight=ft.FontWeight.BOLD,
                        expand=True,
                        selectable=True,
                    ),
                    ft.IconButton(
                        icon=ft.Icons.ALARM_OFF,
                        tooltip="Махни напомнянето",
                        on_click=lambda e, r=reminder: self.page_ref.run_task(
                            self.cancel_reminder, r
                        ),
                    ),
                ]
            ),
            muted(when_line(reminder)),
        )

    async def cancel_reminder(self, reminder: Reminder):
        confirmed = await confirm_dialog(
            self.page_ref,
            "Махане на напомняне",
            f"Да махна ли напомнянето „{reminder.text}“? Няма да дойде повече.",
        )
        if not confirmed:
            return
        # A 404 counts as done: it was cancelled or sent for the last time already.
        if not await delete_on_backend(
            self.page_ref,
            lambda: self.api_client.cancel_reminder(reminder.id),
            "напомнянето",
            f"reminder {reminder.id}",
        ):
            return
        show_snackbar(self.page_ref, "Напомнянето е махнато.", success=True)
        await self.load()
