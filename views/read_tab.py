"""What the tabs that show a list from the backend share (the backend's P102).

A title, a line with the count, a line that says what the tab is, the button "Обнови",
a bar while it loads, a line for a notice and the list. The tab loads itself once it is
mounted and again when it is opened (``main`` calls ``refresh``); each load takes a
number and only the newest may write its result. A 404 or 405 is a backend that does
not give the list (older, or the feature off): the tab says so and keeps what it shows.

A tab says what it reads in ``fetch`` and how it shows it in ``render``. It may also say
what a missing list means (``on_missing``: "Файлове на Лили" are off then) and what is
read after the list (``after_load``: the proposals of the files). The tabs "Сметки",
"Напомняния", "Състояние", the diary and Lili's files load through it (Ф7 в).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import flet as ft

from api.client import APIClient
from api.errors import APIError
from views import theme
from views.ui_utils import error_detail, is_unexpected, safe_update

logger = logging.getLogger(__name__)

# The widest a list of cards gets: longer lines are hard to read, and the buttons at the
# end of a card would be far from its text.
LIST_WIDTH = 860


class ReadTab(ft.Container):
    """A tab with a list from the backend; see the module."""

    TITLE = ""
    ABOUT = ""
    # "на сметките": what a failed load says it failed to load.
    WHAT = ""
    # What a backend that does not give the list is told as (a 404 or 405).
    OLD_BACKEND_TEXT = ""

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__()
        # ``Control.page`` is read-only and raises until the view is on the page.
        self.page_ref = page
        self.api_client = api_client
        self.data: Any = None
        # Told what was read each time (``main``: the badge of the menu counts it).
        self.on_loaded: Callable[[Any], None] | None = None
        self.expand = True
        self.alignment = ft.Alignment.TOP_CENTER
        self.padding = 10
        self._load_task: asyncio.Task | None = None
        self._load_seq = 0

        self.title = ft.Text(self.TITLE, size=20, weight=ft.FontWeight.BOLD)
        self.count = ft.Text("", size=12, color=theme.MUTED)
        self.about = ft.Text(
            self.ABOUT, size=12, color=theme.MUTED, visible=bool(self.ABOUT)
        )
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

    # ------------------------------------------------------ what a tab gives
    async def fetch(self) -> Any:
        """Read the list from the backend."""
        raise NotImplementedError

    def render(self, data: Any) -> tuple[str, list[ft.Control]]:
        """The line with the count and the controls of the list."""
        raise NotImplementedError

    def on_missing(self) -> None:
        """A backend without the list (404 or 405): it says so, and the list stays."""
        logger.info("The backend does not give %s.", type(self).__name__)
        self._show_notice(self.OLD_BACKEND_TEXT)

    async def after_load(self, sequence: int) -> None:
        """What is read once the list is shown; ``sequence`` is the number of the load."""

    # ------------------------------------------------------------ lifecycle
    def did_mount(self):
        """The tab is on the page: read its list for the first time."""
        self._load_task = self.page_ref.run_task(self.load)

    def will_unmount(self):
        """The window closes: stop the first load, if it still goes on."""
        if self._load_task is not None:
            self._load_task.cancel()
            self._load_task = None

    async def refresh(self, *_args):
        """Read the list again; ``main`` calls this when the tab is opened once more."""
        await self.load()

    async def on_refresh_click(self, e):
        """The button "Обнови"."""
        await self.load()

    # -------------------------------------------------------------- loading
    async def load(self, *_args):
        """Read the list and show it; only the newest load may write its result.

        A load that failed says why in the notice and leaves the list as it was.
        """
        self._load_seq += 1
        sequence = self._load_seq

        self.progress.visible = True
        safe_update(self, self.progress)
        try:
            data = await self.fetch()
        except APIError as ex:
            if sequence == self._load_seq:
                if ex.status in (404, 405):
                    self.on_missing()
                else:
                    logger.error("Failed to load %s: %s", type(self).__name__, ex)
                    self._show_notice(f"Грешка при зареждане {self.WHAT}.")
            return
        except Exception as ex:
            logger.error(
                "Failed to load %s: %s",
                type(self).__name__,
                ex,
                exc_info=is_unexpected(ex),
            )
            if sequence == self._load_seq:
                self._show_notice(
                    f"Грешка при зареждане {self.WHAT}: {error_detail(ex)}"
                )
            return
        finally:
            if sequence == self._load_seq:
                self.progress.visible = False
                safe_update(self, self.progress)

        if sequence != self._load_seq:
            return
        self.data = data
        self.count.value, self.list_column.controls = self.render(data)
        self.notice.visible = False
        safe_update(self, self.count, self.list_column, self.notice)
        if self.on_loaded is not None:
            self.on_loaded(data)
        await self.after_load(sequence)

    def _show_notice(self, text: str):
        """The line over the list; an empty text hides it."""
        self.notice.value = text
        self.notice.visible = bool(text)
        safe_update(self, self.notice)


def card(*controls: ft.Control) -> ft.Container:
    """A card of a list: its lines one under the other."""
    return ft.Container(
        padding=10,
        border_radius=8,
        bgcolor=theme.CARD,
        content=ft.Column(list(controls), spacing=4, tight=True),
    )


def section(title: str) -> ft.Text:
    """The heading of a part of a list."""
    return ft.Text(title, size=16, weight=ft.FontWeight.BOLD)


def muted(text: str) -> ft.Text:
    """A small grey line that can be selected."""
    return ft.Text(text, size=12, color=theme.MUTED, selectable=True)
