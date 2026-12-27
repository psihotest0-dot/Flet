"""The tab "Напомняния": the reminders the backend keeps (the backend's P102).

A reminder is made in the chat ("напомни ми …") and kept with the user's "да"; here
the kept ones are read (``GET /v1/reminders``, the next first) and one is cancelled
(``DELETE /v1/reminders/{id}``), as "махни напомнянето" in the chat does.

A removal can be undone (Ф2): the snackbar after it has "Отмени" for 10 seconds, and
under the list the ones taken away in the last 30 days whose time has not come
(``GET /v1/reminders/removed``) each have "Върни" (``POST /v1/reminders/{id}/restore``),
as "върни напомнянето" in the chat does. A backend without them shows no such list.
"""

from __future__ import annotations

import logging

import flet as ft

from api.errors import APIError
from api.models import Reminder
from views import theme
from views.read_tab import ReadTab, card, muted, section
from views.ui_utils import (
    confirm_dialog,
    delete_on_backend,
    error_detail,
    is_unexpected,
    open_dialog,
    safe_update,
    show_snackbar,
)

logger = logging.getLogger(__name__)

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
    "Бекендът не дава напомнянията: по-стар е — рестартирай го с новия код."
)
REMOVED_ABOUT = (
    "Махнатите през последните 30 дни, чието време не е дошло; „Върни“ ги пуска пак."
)
CANCELLED_TEXT = "Напомнянето е махнато."
UNDO_LABEL = "Отмени"
UNDO_SECONDS = 10
RESTORED_TEXT = "Напомнянето е върнато."
NOT_RESTORED_TEXT = "Не мога да го върна: времето му мина или вече е сменено."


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
    """The tab with the reminders: read them, cancel one and bring one back."""

    TITLE = TITLE
    ABOUT = ABOUT_TEXT
    WHAT = "на напомнянията"
    OLD_BACKEND_TEXT = OLD_BACKEND_TEXT

    async def fetch(self) -> list[Reminder]:
        """The reminders, the next one first."""
        return await self.api_client.list_reminders()

    async def after_load(self, sequence: int) -> None:
        """The ones taken away, under the list; a backend without them adds nothing."""
        try:
            removed = await self.api_client.list_removed_reminders()
        except APIError as ex:
            if ex.status not in (404, 405):
                logger.warning("Failed to load the removed reminders: %s", ex)
            return
        except Exception as ex:
            logger.warning(
                "Failed to load the removed reminders: %s",
                ex,
                exc_info=is_unexpected(ex),
            )
            return
        if sequence != self._load_seq or not removed:
            return
        self.list_column.controls.extend(
            [
                section(f"Махнати ({len(removed)})"),
                muted(REMOVED_ABOUT),
                *(self._removed_card(r) for r in removed),
            ]
        )
        safe_update(self, self.list_column)

    def render(self, data: list[Reminder]) -> tuple[str, list[ft.Control]]:
        """A card for each; without any, an example of how one is made."""
        if not data:
            return "", [ft.Text(EMPTY_TEXT, color=theme.MUTED)]
        return reminders_label(len(data)), [self._card(r) for r in data]

    def _card(self, reminder: Reminder) -> ft.Container:
        """The text, when it comes and the button that takes it away."""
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

    def _removed_card(self, reminder: Reminder) -> ft.Container:
        """One that was taken away, with the button "Върни"."""
        return card(
            ft.Row(
                [
                    ft.Text(reminder.text, expand=True, selectable=True),
                    ft.TextButton(
                        "Върни",
                        icon=ft.Icons.RESTORE,
                        tooltip="Върни напомнянето",
                        on_click=lambda e, r=reminder: self.page_ref.run_task(
                            self.restore_reminder, r
                        ),
                    ),
                ]
            ),
            muted(when_line(reminder)),
        )

    def _undo_snackbar(self, reminder: Reminder) -> ft.SnackBar:
        """The snackbar after a removal, with "Отмени" for 10 seconds."""
        return ft.SnackBar(
            content=ft.Text(CANCELLED_TEXT, color=ft.Colors.WHITE),
            bgcolor=theme.TOAST_OK,
            duration=ft.Duration(seconds=UNDO_SECONDS),
            action=ft.SnackBarAction(
                label=UNDO_LABEL,
                on_click=lambda e: self.page_ref.run_task(
                    self.restore_reminder, reminder
                ),
            ),
        )

    async def restore_reminder(self, reminder: Reminder):
        """Bring it back; the list is read again either way."""
        try:
            await self.api_client.restore_reminder(reminder.id)
        except APIError as ex:
            if ex.status == 404:
                show_snackbar(self.page_ref, NOT_RESTORED_TEXT)
            else:
                logger.error("Failed to restore reminder %s: %s", reminder.id, ex)
                show_snackbar(
                    self.page_ref,
                    f"Грешка при връщане на напомнянето: {error_detail(ex)}",
                )
        except Exception as ex:
            logger.error(
                "Failed to restore reminder %s: %s",
                reminder.id,
                ex,
                exc_info=is_unexpected(ex),
            )
            show_snackbar(
                self.page_ref, f"Грешка при връщане на напомнянето: {error_detail(ex)}"
            )
        else:
            show_snackbar(self.page_ref, RESTORED_TEXT, success=True)
        await self.load()

    async def cancel_reminder(self, reminder: Reminder):
        """Take a reminder away, after a yes; the snackbar then has "Отмени"."""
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
        open_dialog(self.page_ref, self._undo_snackbar(reminder))
        await self.load()
