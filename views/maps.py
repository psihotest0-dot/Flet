"""The tab "Карти": what Lili works with, and the way of each of her answers.

Two screens under one switch: "Инструменти" (``views/tool_map.py``) and "Отговори"
(``views/ways.py``). "Виж отговорите" of an entry of the first opens the second with
only the answers it took part in. Both stay built, so going back finds the first as it
was left.
"""

from __future__ import annotations

import flet as ft

from api.client import APIClient
from api.models import MapEntry
from views.read_tab import ReadTab
from views.tool_map import ToolMapView
from views.ui_utils import safe_update
from views.ways import WaysView

TOOLS = "tools"
WAYS = "ways"


class MapsView(ft.Container):
    """The switch and the open one of the two screens."""

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__()
        self.page_ref = page
        self.expand = True
        self.views: dict[str, ReadTab] = {
            TOOLS: ToolMapView(page, api_client, on_ways=self.show_ways_of),
            WAYS: WaysView(page, api_client),
        }
        self.switch = ft.SegmentedButton(
            segments=[
                ft.Segment(TOOLS, icon=ft.Icons.HANDYMAN_OUTLINED, label="Инструменти"),
                ft.Segment(WAYS, icon=ft.Icons.ROUTE, label="Отговори"),
            ],
            selected=[TOOLS],
            show_selected_icon=False,
            on_change=self._on_switch,
        )
        # A screen is put in its place when it is first opened: it loads itself then.
        self.slots = {
            name: ft.Container(expand=True, visible=False) for name in self.views
        }
        self.slots[TOOLS].content = self.views[TOOLS]
        self.slots[TOOLS].visible = True
        self.content = ft.Column(
            [
                ft.Container(
                    self.switch,
                    alignment=ft.Alignment.CENTER,
                    padding=ft.Padding.only(top=10),
                ),
                *self.slots.values(),
            ],
            spacing=0,
        )

    @property
    def open_view(self) -> ReadTab:
        """The screen that is seen."""
        return self.views[self.switch.selected[0]]

    async def refresh(self, *_args) -> None:
        """Read the open screen again; ``main`` calls this when the tab is opened."""
        await self.open_view.refresh()

    def show_ways_of(self, entry: MapEntry) -> None:
        """The answers ``entry`` of the map took part in."""
        self.views[WAYS].filter_by(entry)
        self.switch.selected = [WAYS]
        self._draw()

    def _on_switch(self, e) -> None:
        """The switch between "Инструменти" and "Отговори"."""
        self._draw()

    def _draw(self) -> None:
        """Show the chosen screen; it loads itself the first time, then it is told to."""
        chosen = self.switch.selected[0]
        first = self.slots[chosen].content is None
        self.slots[chosen].content = self.views[chosen]
        for name, slot in self.slots.items():
            slot.visible = name == chosen
        safe_update(self)
        if not first:
            self.page_ref.run_task(self.open_view.refresh)
