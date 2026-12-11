"""Lili's diary: what she learned about herself from the user's praise and corrections.

A job of the backend (the backend's P112, ``DIARY_ENABLED``) reads a conversation once it
has been quiet for about 20 minutes, and when a message of the user praised or corrected
her work, writes an entry: his words as he wrote them, what happened and what she
concluded about herself. The three newest entries are in her prompt. Here the user reads
them all and deletes a wrong one - an entry cannot be written or changed from the app.
"""

from __future__ import annotations

import logging

import flet as ft

from api.client import APIClient
from api.models import DIARY_CORRECTION, DiaryEntry
from views import theme
from views.read_tab import ReadTab
from views.timeline import full_label
from views.ui_utils import confirm_dialog, delete_on_backend, show_snackbar

logger = logging.getLogger(__name__)

TITLE = "Дневникът на Лили"
ABOUT_TEXT = (
    "Какво е научила Лили за себе си от твоите похвали и поправки. Трите най-нови "
    "записа са в нейните указания; грешен запис изтрий."
)
EMPTY_TEXT = (
    "Дневникът още е празен. Лили пише в него, когато я похвалиш или поправиш — "
    "след като разговорът утихне за около 20 минути (на бекенда: DIARY_ENABLED=true)."
)
OLD_BACKEND_TEXT = "Бекендът още няма дневник — рестартирай го с новия код."
PRAISE_LABEL = "👍 похвала"
CORRECTION_LABEL = "✏️ поправка"


def kind_label(entry: DiaryEntry) -> str:
    """The kind of an entry for the screen: a correction, else a praise."""
    return CORRECTION_LABEL if entry.kind == DIARY_CORRECTION else PRAISE_LABEL


def entry_heading(entry: DiaryEntry) -> str:
    """The line over an entry: "05.12.2026 14:05 · ✏️ поправка"."""
    when = full_label(entry.created_at) if entry.created_at else ""
    return " · ".join(part for part in (when, kind_label(entry)) if part)


def entries_label(count: int) -> str:
    """How many entries: "1 запис", "5 записа"."""
    return "1 запис" if count == 1 else f"{count} записа"


class DiaryView(ReadTab):
    """The tab with the entries of the diary, the newest first (loaded as ``ReadTab``)."""

    TITLE = TITLE
    ABOUT = ABOUT_TEXT
    WHAT = "на дневника"
    OLD_BACKEND_TEXT = OLD_BACKEND_TEXT

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__(page, api_client)
        self.data: list[DiaryEntry] = []

    @property
    def entries(self) -> list[DiaryEntry]:
        """The entries as last read, the newest first."""
        return self.data

    async def fetch(self) -> list[DiaryEntry]:
        return await self.api_client.list_diary()

    def render(self, data: list[DiaryEntry]) -> tuple[str, list[ft.Control]]:
        if not data:
            return "", [ft.Text(EMPTY_TEXT, color=theme.MUTED)]
        return entries_label(len(data)), [self._card(entry) for entry in data]

    def _card(self, entry: DiaryEntry) -> ft.Container:
        return ft.Container(
            padding=10,
            border_radius=8,
            bgcolor=theme.CARD,
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Text(
                                entry_heading(entry),
                                size=12,
                                color=theme.MUTED,
                                expand=True,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.DELETE_OUTLINE,
                                tooltip="Изтрий записа",
                                on_click=lambda e, entry=entry: self.page_ref.run_task(
                                    self.delete_entry, entry
                                ),
                            ),
                        ],
                    ),
                    ft.Text(f"Ти: „{entry.his_words}“", selectable=True, italic=True),
                    ft.Text(f"Случка: {entry.event}", selectable=True),
                    ft.Text(
                        f"Извод за мен: {entry.lesson}",
                        selectable=True,
                        weight=ft.FontWeight.BOLD,
                    ),
                ],
                spacing=4,
                tight=True,
            ),
        )

    # ------------------------------------------------------------- delete
    async def delete_entry(self, entry: DiaryEntry):
        confirmed = await confirm_dialog(
            self.page_ref,
            "Изтриване на запис",
            f"Да изтрия ли записа „{entry.lesson}“? Лили вече няма да го има "
            "в дневника си, нито в указанията си.",
        )
        if not confirmed:
            return

        # A 404 counts as done: the entry is gone already, the reload below shows it.
        if not await delete_on_backend(
            self.page_ref,
            lambda: self.api_client.delete_diary_entry(entry.id),
            "записа",
            f"diary entry {entry.id}",
        ):
            return

        show_snackbar(self.page_ref, "Записът е изтрит.", success=True)
        await self.load()
