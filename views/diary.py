"""Lili's diary: what she learned about herself from the user's praise and corrections.

A job of the backend (the backend's P112, ``DIARY_ENABLED``) reads a conversation once it
has been quiet for about 20 minutes, and when a message of the user praised or corrected
her work, writes an entry: his words as he wrote them, what happened and what she
concluded about herself. The three newest entries are in her prompt. Here the user reads
them all and deletes a wrong one - an entry cannot be written or changed from the app.

Above the entries is the relationship (the backend's P163, ``GET /relation``): the
level, the days that brought him closer to her with her reasons, her picture of him
and her own thoughts about him, which the backend writes at
night in English and shows here as they are (the owner's choice, 2026-12-20); the
switch of her reproaches and the reset of the relationship, after a confirmation.
"""

from __future__ import annotations

import logging

import flet as ft

from api.client import APIClient
from api.errors import APIError
from api.models import DIARY_CORRECTION, DiaryEntry, Relation
from views import theme
from views.read_tab import ReadTab, card, muted, section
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


RELATION_TITLE = "Връзката ни"
ENTRIES_TITLE = "Записи в дневника"
LEVEL_NAMES = {
    1: "нова приятелка",
    2: "близка приятелка",
    3: "влюбва се в теб",
    4: "интимна приятелка",
}
REPROACH_LABEL = "Упреци и негативно мнение"
REPROACH_ABOUT = (
    "Включени: ако си груб с нея (обида, подигравка, „млъкни“), го записва в мислите "
    "си, казва ти го веднъж, спокойно, а 3 такива дни за седмица (повече от хубавите) "
    "свалят близостта с едно ниво — не под 1, най-много веднъж седмично. Тъгата и ядът "
    "ти към други никога не се броят."
)
RESET_LABEL = "Нулирай връзката"
RESET_QUESTION = (
    "Да нулирам ли връзката? Изтриват се нивото, прочетените дни, мислите ѝ и "
    "картината ѝ за теб — започвате отначало, от ниво 1. Разговора дотук ти го виждаш, "
    "но тя вече не го чете; спомените остават. Превключвателят на упреците остава."
)
CLOSER_TITLE = "Кога те усети по-близък"
THOUGHTS_TITLE = "Мислите ѝ за теб (на английски)"
NO_THOUGHTS_TEXT = (
    "Още няма мисли — Лили ги пише нощем, след ден, в който сте си писали."
)
THOUGHTS_OFF_TEXT = (
    "Нови мисли не се пишат (на бекенда: RELATION_THOUGHTS_ENABLED=true заедно с "
    "RELATION_LEVELS_ENABLED=true)."
)


def level_line(relation: Relation) -> str:
    """The line of the level: "Ниво 2 — близка приятелка (от 08.12.2026)"."""
    line = f"Ниво {relation.level}"
    if name := LEVEL_NAMES.get(relation.level):
        line += f" — {name}"
    if relation.since:
        line += f" (от {relation.since:%d.%m.%Y})"
    return line


class DiaryView(ReadTab):
    """The tab with the entries of the diary, the newest first (loaded as ``ReadTab``)."""

    TITLE = TITLE
    ABOUT = ABOUT_TEXT
    WHAT = "на дневника"
    OLD_BACKEND_TEXT = OLD_BACKEND_TEXT

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__(page, api_client)
        self.data: list[DiaryEntry] = []
        self.relation: Relation | None = None
        self._entry_controls: list[ft.Control] = []

    async def fetch(self) -> list[DiaryEntry]:
        """The entries, the newest first."""
        return await self.api_client.list_diary()

    def render(self, data: list[DiaryEntry]) -> tuple[str, list[ft.Control]]:
        """A card for each entry; an empty diary says when it is written in."""
        if not data:
            self._entry_controls = [ft.Text(EMPTY_TEXT, color=theme.MUTED)]
            return "", self._entry_controls
        self._entry_controls = [self._card(entry) for entry in data]
        return entries_label(len(data)), self._entry_controls

    # --------------------------------------------------------- relationship
    async def after_load(self, sequence: int) -> None:
        """The relationship is read after the entries and shown above them; a backend
        without it (404 or 405) or a failure leaves the entries alone."""
        try:
            relation = await self.api_client.get_relation()
        except APIError as ex:
            if ex.status not in (404, 405):
                logger.error("Failed to load the relationship: %s", ex)
            return
        except Exception as ex:
            logger.error(
                "Failed to load the relationship: %s", ex, exc_info=is_unexpected(ex)
            )
            return
        if sequence != self._load_seq:
            return
        self.relation = relation
        self.list_column.controls = [
            *self.relation_controls(relation),
            section(ENTRIES_TITLE),
            *self._entry_controls,
        ]
        safe_update(self, self.list_column)

    def relation_controls(self, relation: Relation) -> list[ft.Control]:
        """The level with the switch and the reset, her picture and her thoughts."""
        controls: list[ft.Control] = [
            section(RELATION_TITLE),
            card(
                ft.Text(level_line(relation), weight=ft.FontWeight.BOLD),
                ft.Switch(
                    label=REPROACH_LABEL,
                    value=relation.reproach,
                    on_change=lambda e: self.page_ref.run_task(
                        self.set_reproach, bool(e.control.value)
                    ),
                ),
                muted(REPROACH_ABOUT),
                ft.Row(
                    [
                        ft.OutlinedButton(
                            RESET_LABEL,
                            icon=ft.Icons.RESTART_ALT,
                            on_click=lambda e: self.page_ref.run_task(
                                self.reset_relation
                            ),
                        )
                    ]
                ),
            ),
        ]
        if not relation.enabled:
            controls.append(muted(THOUGHTS_OFF_TEXT))
        if relation.picture and relation.picture.text:
            when = (
                f" ({relation.picture.made_on:%d.%m.%Y})"
                if relation.picture.made_on
                else ""
            )
            controls.append(
                card(
                    muted(f"Картината ѝ за теб{when}"),
                    ft.Text(relation.picture.text, italic=True, selectable=True),
                )
            )
        if relation.closer:
            controls.append(section(CLOSER_TITLE))
        for closer in relation.closer:
            day = f"{closer.day:%d.%m.%Y}" if closer.day else ""
            controls.append(
                card(
                    muted(day),
                    ft.Text(f"Ти: „{closer.words}“", italic=True, selectable=True),
                    ft.Text(closer.why, selectable=True),
                )
            )
        controls.append(section(THOUGHTS_TITLE))
        if not relation.thoughts:
            controls.append(muted(NO_THOUGHTS_TEXT))
        for thought in relation.thoughts:
            day = f"{thought.day:%d.%m.%Y}" if thought.day else ""
            controls.append(card(muted(day), ft.Text(thought.text, selectable=True)))
        return controls

    async def set_reproach(self, on: bool):
        """Turn the reproaches on or off; the tab is read again either way, so the
        switch shows what the backend has."""
        try:
            await self.api_client.set_reproach(on)
        except Exception as ex:
            logger.error(
                "Failed to switch the reproaches: %s", ex, exc_info=is_unexpected(ex)
            )
            show_snackbar(self.page_ref, f"Грешка при упреците: {error_detail(ex)}")
        else:
            show_snackbar(
                self.page_ref,
                "Упреците са включени." if on else "Упреците са изключени.",
                success=True,
            )
        await self.load()

    async def reset_relation(self):
        """Start the relationship again, after a yes; the tab is then read anew."""
        confirmed = await confirm_dialog(
            self.page_ref, RESET_LABEL, RESET_QUESTION, confirm_text="Нулирай"
        )
        if not confirmed:
            return
        try:
            await self.api_client.reset_relation()
        except Exception as ex:
            logger.error(
                "Failed to reset the relationship: %s", ex, exc_info=is_unexpected(ex)
            )
            show_snackbar(self.page_ref, f"Грешка при нулирането: {error_detail(ex)}")
            return
        show_snackbar(self.page_ref, "Връзката е нулирана.", success=True)
        await self.load()

    def _card(self, entry: DiaryEntry) -> ft.Container:
        """The date and the kind, the words, what happened and what she took from it."""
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
        """Delete an entry for good, after a yes."""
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
