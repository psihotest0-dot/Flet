"""What is being read right now: a line over the input while a file is on the backend.

A document of the paperclip and a bill (``views.chat_attachments``, ``views.chat_bills``)
are read by the backend before it answers: OCR for a scan, then the local model for a
bill. That takes from seconds to minutes, and the snackbar that announced it was gone
after four seconds. The backend says nothing of how far it got, so the line has a moving
bar and the time so far, not a percentage.

``ChatReadingMixin`` is a part of ``ChatView``: it uses ``page_ref`` and ``session_id``.
A line belongs to the chat its file was picked in and is seen only there.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

import flet as ft

from views import theme
from views.chat_turns import status_label
from views.ui_utils import safe_update

READING_HINT = "Скан или снимка може да се чете няколко минути."
TICK = 1.0


@dataclass(eq=False)
class Reading:
    """A file on its way: the chat it was picked in, the words, when it began."""

    session_id: str
    text: str
    started: float = field(default_factory=time.monotonic)


class ChatReadingMixin:
    """The line over the input while a document or a bill is being read."""

    def _build_reading_bar(self) -> ft.Container:
        self._readings: list[Reading] = []
        self._reading_tick: asyncio.Future | None = None
        self.reading_text = ft.Text("", size=13)
        return ft.Container(
            content=ft.Column(
                [
                    self.reading_text,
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

    @contextlib.contextmanager
    def _reading(self, session_id: str, text: str) -> Iterator[None]:
        """Show ``text`` with the seconds in the chat ``session_id`` for the block."""
        reading = Reading(session_id, text)
        self._readings.append(reading)
        self._show_readings()
        if self._reading_tick is None and self.page_ref is not None:
            self._reading_tick = self.page_ref.run_task(self._tick_readings)
        try:
            yield
        finally:
            self._readings.remove(reading)
            if not self._readings:
                self._stop_reading_tick()
            self._show_readings()

    def _stop_reading_tick(self) -> None:
        if self._reading_tick is not None:
            self._reading_tick.cancel()
            self._reading_tick = None

    async def _tick_readings(self) -> None:
        while True:
            await asyncio.sleep(TICK)
            self._show_readings()

    def _show_readings(self) -> None:
        """Draw the files of the open chat that are being read; none hides the line."""
        now = time.monotonic()
        lines = [
            status_label(reading.text, now - reading.started)
            for reading in self._readings
            if reading.session_id == self.session_id
        ]
        text, visible = "\n".join(lines), bool(lines)
        if (self.reading_text.value, self.reading_bar.visible) == (text, visible):
            return
        self.reading_text.value = text
        self.reading_bar.visible = visible
        safe_update(self, self.reading_bar)
