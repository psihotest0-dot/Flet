"""The answers that have a map, and the map of the chosen one (the backend's P182).

The button next to the thumbs shows the way of the answer it stands under; here the
newest answers of every chat stand in a list, and the way of the chosen one is drawn
beside it (in a narrow window: in the same dialog as in the chat). The map of the tools
opens this list for one entry: only the answers it took part in (``only``).
"""

from __future__ import annotations

import logging

import flet as ft

from api.client import APIClient
from api.errors import APIError
from api.models import MapEntry, WayLine
from views import theme
from views.answer_way import AnswerWayDialog, WayMap, mistake_marker, seconds_text
from views.chat_message import WAY_FAILED_TEXT, WAY_MISSING_TEXT
from views.read_tab import ReadTab, muted
from views.side_menu import NARROW_BELOW
from views.timeline import when_label
from views.ui_utils import describe_error, is_unexpected, safe_update

logger = logging.getLogger(__name__)

TITLE = "Пътят на отговорите"
ABOUT_TEXT = (
    "Последните отговори от всички чатове. Избери един, за да видиш през какво е "
    "минало съобщението."
)
OLD_BACKEND_TEXT = "Бекендът още няма такъв списък — рестартирай го с новия код."
EMPTY_TEXT = "Няма отговори с карта. Картите се пазят от 21.12.2026 нататък."
# How many answers are asked for; the oldest of the rest stay in their chats.
MOST_ANSWERS = 50


def who_line(line: WayLine) -> str:
    """Who answered: "кодът: напомняне", or "моделът" with the tools it called."""
    if line.code_title:
        return f"кодът: {line.code_title}"
    return f"моделът, с {', '.join(line.tools)}" if line.tools else "моделът"


def answers_label(count: int) -> str:
    """ "1 отговор", "50 отговора"."""
    return "1 отговор" if count == 1 else f"{count} отговора"


class WaysView(ReadTab):
    """The list at the left, the map of the chosen answer at the right."""

    TITLE = TITLE
    ABOUT = ABOUT_TEXT
    WHAT = "на отговорите"
    OLD_BACKEND_TEXT = OLD_BACKEND_TEXT

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__(page, api_client)
        # The entry of the map of the tools whose answers are shown; ``None`` for all.
        self.only: MapEntry | None = None
        self.chosen: str | None = None
        self.only_text = ft.Text("", expand=True)
        self.only_row = ft.Row(
            [
                ft.Icon(ft.Icons.FILTER_ALT_OUTLINED, color=theme.ACCENT, size=18),
                self.only_text,
                ft.TextButton("Покажи всички", on_click=self._on_all),
            ],
            visible=False,
        )
        self.map_box = ft.Container(
            expand=3,
            padding=12,
            border_radius=8,
            bgcolor=theme.CARD,
            visible=False,
        )
        self.list_column.expand = 2
        self.list_column.horizontal_alignment = ft.CrossAxisAlignment.STRETCH
        self.content.controls.insert(1, self.only_row)
        self.content.controls[-1] = ft.Row(
            [self.list_column, self.map_box],
            expand=True,
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.STRETCH,
        )

    # --------------------------------------------------------------- the list
    def filter_by(self, entry: MapEntry | None) -> None:
        """Only the answers of ``entry`` from the next load on; ``None`` for all."""
        self.only = entry
        self.only_text.value = f"Само с: {entry.title}" if entry else ""
        self.only_row.visible = entry is not None
        safe_update(self, self.only_row)

    async def _on_all(self, e) -> None:
        """Back to all the answers, from the ones of one entry of the map."""
        self.filter_by(None)
        await self.load()

    async def fetch(self) -> list[WayLine]:
        """The last ``MOST_ANSWERS`` answers, or those one entry took part in."""
        only = self.only
        return await self.api_client.list_ways(
            only.kind if only else None, only.id if only else None, MOST_ANSWERS
        )

    def render(self, data: list[WayLine]) -> tuple[str, list[ft.Control]]:
        """One line for each answer."""
        if not data:
            return "", [muted(EMPTY_TEXT)]
        return answers_label(len(data)), [self._row(line) for line in data]

    def _row(self, line: WayLine) -> ft.Container:
        """A line of the list: the start of the question, when, who answered, how long."""
        when = f"{when_label(line.at)} · {who_line(line)}"
        return ft.Container(
            ft.Column(
                [
                    ft.Text(
                        line.question or "(без думи)",
                        max_lines=2,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(
                        f"{when} · {seconds_text(line.whole_ms)}",
                        size=12,
                        color=theme.MUTED,
                    ),
                ],
                spacing=2,
                tight=True,
            ),
            data=line.message_id,
            padding=10,
            border_radius=8,
            bgcolor=self._row_color(line.message_id),
            ink=True,
            on_click=lambda e: self._on_row(line),
        )

    def _row_color(self, message_id: str) -> str:
        """The chosen answer stands out."""
        return theme.SELECTED if message_id == self.chosen else theme.CARD

    # ---------------------------------------------------------------- the map
    async def _on_row(self, line: WayLine) -> None:
        """Read the way of ``line`` and draw it; only the newest choice may be drawn."""
        self.chosen = line.message_id
        for row in self.list_column.controls:
            row.bgcolor = self._row_color(row.data)
        safe_update(self, self.list_column)
        try:
            way = await self.api_client.get_answer_way(line.message_id)
        except Exception as ex:
            if isinstance(ex, APIError) and ex.status == 404:
                text = WAY_MISSING_TEXT
            else:
                logger.error(
                    "Failed to read the way of answer %s: %s",
                    line.message_id[:8],
                    ex,
                    exc_info=is_unexpected(ex),
                )
                text = f"{WAY_FAILED_TEXT} {describe_error(ex)}"
            if self.chosen == line.message_id:
                self._show_notice(text)
            return
        if self.chosen != line.message_id:
            return
        self._show_notice("")
        mark = mistake_marker(self.page_ref, self.api_client, line.message_id)
        narrow = (self.page_ref.width or NARROW_BELOW) < NARROW_BELOW
        self.map_box.visible = not narrow
        if narrow:
            AnswerWayDialog(self.page_ref, way, mark).open()
        else:
            self.map_box.content = ft.Column(
                [
                    ft.Text(
                        line.question,
                        weight=ft.FontWeight.BOLD,
                        max_lines=3,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    WayMap(way, mark, expand=True),
                ],
                spacing=8,
            )
        safe_update(self, self.map_box)
