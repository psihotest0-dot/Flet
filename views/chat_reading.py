"""What is being read right now: a line over the input while a file is on the backend.

A document of the paperclip and a bill (``views.chat_attachments``, ``views.chat_bills``)
are read by the backend before it answers: OCR for a scan, then the local model for a
bill. That takes from seconds to minutes, and the snackbar that announced it was gone
after four seconds. The backend says nothing of how far it got, so the line has a moving
bar and the time so far, not a percentage, and the button "Откажи": the request is
dropped and the backend stops reading.

``ChatReadingMixin`` is a part of ``ChatView``: it uses ``page_ref`` and ``session_id``.
A line belongs to the chat its file was picked in and is seen only there.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Coroutine
from typing import Any

import flet as ft

from views import theme
from views.chat_turns import status_label
from views.ui_utils import safe_update

logger = logging.getLogger(__name__)

READING_HINT = "Скан или снимка може да се чете няколко минути."
CANCEL_TEXT = "Откажи"
TICK = 1.0


class ReadingCancelled(Exception):
    """The user pressed "Откажи" while the backend was reading the file."""


class Reading:
    """A file on its way: the chat it was picked in, the words, when it began, its line."""

    def __init__(self, session_id: str, text: str, task: asyncio.Future):
        self.session_id = session_id
        self.text = text
        self.task = task
        self.started = time.monotonic()
        self.label = ft.Text(text, size=13, expand=True)
        self.cancel_btn = ft.TextButton(CANCEL_TEXT, on_click=self.cancel)
        self.row = ft.Row([self.label, self.cancel_btn])

    def cancel(self, e=None) -> None:
        """ "Откажи": drop the request; ``_read_file`` tells the one who waits for it."""
        logger.info("The reading of a file was cancelled by the user.")
        self.cancel_btn.disabled = True
        self.task.cancel()


class ChatReadingMixin:
    """The line over the input while a document or a bill is being read."""

    def _build_reading_bar(self) -> ft.Container:
        """The bar over the field, hidden, and what it is drawn from."""
        self._readings: list[Reading] = []
        self._reading_tick: asyncio.Future | None = None
        self.reading_rows = ft.Column(spacing=0, tight=True)
        return ft.Container(
            content=ft.Column(
                [
                    self.reading_rows,
                    ft.ProgressBar(color=theme.ACCENT),
                    ft.Text(READING_HINT, size=11, color=theme.MUTED),
                ],
                spacing=4,
                tight=True,
            ),
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            border_radius=8,
            bgcolor=theme.CARD,
            visible=False,
        )

    async def _read_file(self, session_id: str, text: str, work: Coroutine) -> Any:
        """Await ``work``, the request that sends a file to be read, under a line.

        The line says ``text`` and the seconds in the chat ``session_id``. "Откажи"
        ends the work with :class:`ReadingCancelled`; the cancelling of the handler
        itself (the window closes) stays what it is.
        """
        reading = Reading(session_id, text, asyncio.ensure_future(work))
        self._readings.append(reading)
        self._show_readings()
        if self._reading_tick is None and self.page_ref is not None:
            self._reading_tick = self.page_ref.run_task(self._tick_readings)
        try:
            return await reading.task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            raise ReadingCancelled from None
        finally:
            self._readings.remove(reading)
            if not self._readings:
                self._stop_reading_tick()
            self._show_readings()

    def _stop_reading_tick(self) -> None:
        """Nothing is being read any more, or the window closes."""
        if self._reading_tick is not None:
            self._reading_tick.cancel()
            self._reading_tick = None

    async def _tick_readings(self) -> None:
        """One clock for all the files: the seconds go on."""
        while True:
            await asyncio.sleep(TICK)
            self._show_readings()

    def _show_readings(self) -> None:
        """Draw the files of the open chat that are being read; none hides the line."""
        now = time.monotonic()
        shown = [r for r in self._readings if self._is_open(r.session_id)]
        rows = [reading.row for reading in shown]
        changed = rows != self.reading_rows.controls
        for reading in shown:
            words = status_label(reading.text, now - reading.started)
            changed = changed or words != reading.label.value
            reading.label.value = words
        if not changed:
            return
        self.reading_rows.controls = rows
        self.reading_bar.visible = bool(rows)
        safe_update(self, self.reading_bar)
