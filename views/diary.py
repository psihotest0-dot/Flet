"""Lili's diary: what she learned about herself from the user's praise and corrections.

A job of the backend (the backend's P112, ``DIARY_ENABLED``) reads a conversation once it
has been quiet for about 20 minutes, and when a message of the user praised or corrected
her work, writes an entry: his words as he wrote them, what happened and what she
concluded about herself. The three newest entries are in her prompt. Here the user reads
them all and deletes a wrong one - an entry cannot be written or changed from the app.
"""

from __future__ import annotations

import asyncio
import logging

import flet as ft

from api.client import APIClient
from api.errors import APIError
from api.models import DIARY_CORRECTION, DiaryEntry
from views import theme
from views.timeline import full_label
from views.ui_utils import (
    confirm_dialog,
    delete_on_backend,
    error_detail,
    is_unexpected,
    safe_update,
    show_snackbar,
)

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


class DiaryView(ft.Container):
    """The tab with the entries of the diary, the newest first."""

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__()
        # ``Control.page`` is read-only and raises until the view is on the page.
        self.page_ref = page
        self.api_client = api_client
        self.entries: list[DiaryEntry] = []
        self.expand = True
        self.alignment = ft.Alignment.TOP_CENTER
        self.padding = 10
        self._load_task: asyncio.Task | None = None
        # Each load takes a number; only the newest one may write its result.
        self._load_seq = 0

        self.title = ft.Text(TITLE, size=20, weight=ft.FontWeight.BOLD)
        self.count = ft.Text("", size=12, color=theme.MUTED)
        self.about = ft.Text(ABOUT_TEXT, size=12, color=theme.MUTED)
        self.refresh_btn = ft.IconButton(
            icon=ft.Icons.REFRESH, tooltip="Обнови", on_click=self.on_refresh_click
        )
        self.progress = ft.ProgressBar(visible=False)
        self.notice = ft.Text("", visible=False, color=theme.ATTENTION)
        self.list_column = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

        self.content = ft.Column(
            [
                ft.Row(
                    [
                        ft.Column(
                            [self.title, self.count, self.about], spacing=2, expand=True
                        ),
                        self.refresh_btn,
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.START,
                ),
                self.progress,
                self.notice,
                self.list_column,
            ],
            expand=True,
            spacing=8,
        )

    # ----------------------------------------------------------- lifecycle
    def did_mount(self):
        self._load_task = self.page_ref.run_task(self.load)

    def will_unmount(self):
        if self._load_task is not None:
            self._load_task.cancel()
            self._load_task = None

    async def refresh(self, *_args):
        """Read the diary again; ``main`` calls this when the tab is opened once more."""
        await self.load()

    async def on_refresh_click(self, e):
        await self.load()

    # ------------------------------------------------------------- loading
    async def load(self, *_args):
        self._load_seq += 1
        sequence = self._load_seq

        self.progress.visible = True
        safe_update(self, self.progress)
        try:
            entries = await self.api_client.list_diary()
        except APIError as ex:
            if sequence == self._load_seq:
                if ex.status in (404, 405):
                    # No such route: a backend older than the diary.
                    logger.info("The backend has no diary.")
                    self._show_notice(OLD_BACKEND_TEXT)
                else:
                    logger.error("Failed to load the diary: %s", ex)
                    self._show_notice("Грешка при зареждане на дневника.")
            return
        except Exception as ex:
            logger.error("Failed to load the diary: %s", ex, exc_info=is_unexpected(ex))
            if sequence == self._load_seq:
                self._show_notice(
                    f"Грешка при зареждане на дневника: {error_detail(ex)}"
                )
            return
        finally:
            if sequence == self._load_seq:
                self.progress.visible = False
                safe_update(self, self.progress)

        if sequence != self._load_seq:
            return
        self.entries = entries
        self._show_entries()

    def _show_notice(self, text: str):
        self.notice.value = text
        self.notice.visible = bool(text)
        safe_update(self, self.notice)

    def _show_entries(self):
        self.count.value = entries_label(len(self.entries)) if self.entries else ""
        self.list_column.controls = (
            [self._card(entry) for entry in self.entries]
            if self.entries
            else [ft.Text(EMPTY_TEXT, color=theme.MUTED)]
        )
        self.notice.visible = False
        safe_update(self, self.count, self.list_column, self.notice)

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
