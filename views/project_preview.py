"""What of a folder goes to the backend, shown before "Проект с код" sends it.

The search for keys and passwords (``views.code_folder.hide_secrets``) cannot know them
all, so the person sees the list first: each file, and under it the lines where something
was written over. The files with such lines stand first - where there is one secret there
may be another. A file whose tick is taken away is not sent, now or later.

``choose_files`` opens the window and waits for the answer; what is remembered and sent is
in ``views.chat_project``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection

import flet as ft

from views import theme
from views.code_folder import FolderProject, MaskedFile
from views.ui_utils import close_dialog, open_dialog, safe_update

PREVIEW_TITLE = "Какво да закача?"
PREVIEW_TEXT = (
    "Това отива при Лили на този компютър; части от него тръгват към DeepSeek чак след "
    "твоето „да“. Махни отметката на файл, който не бива да излиза: помня го за тази "
    "папка.\n\n"
    "Каквото прилича на ключ или парола, вече е заменено с ***, но търсенето не познава "
    "всичко — прегледай и ти. Нов файл в папката по-късно тръгва без този прозорец."
)
ATTACH_LABEL = "Закачи"
CANCEL_LABEL = "Отказ"
MASKED_TITLE = "Със скрито"
OTHERS_TITLE = "Останалите"
# How many lines of a file are shown; a table of keys has hundreds.
MOST_LINES = 12
MAX_LINE_CHARS = 120


def files_text(count: int) -> str:
    """ "1 файл", "60 файла"."""
    return f"{count} файл" if count == 1 else f"{count} файла"


def masked_lines(masked: MaskedFile) -> list[str]:
    """The lines of a file with something written over: "12: password = "***"."""
    shown = []
    for number, line in masked.lines[:MOST_LINES]:
        if len(line) > MAX_LINE_CHARS:
            line = line[: MAX_LINE_CHARS - 1] + "…"
        shown.append(f"{number}: {line}")
    if len(masked.lines) > MOST_LINES:
        shown.append(f"… и още {len(masked.lines) - MOST_LINES}")
    return shown


class ProjectPreview:
    """The window with the files of a folder, each with its tick."""

    def __init__(self, page: ft.Page, read: FolderProject, skipped: Collection[str]):
        self.page_ref = page
        self.read = read
        self.answer: asyncio.Future[frozenset[str] | None] = (
            asyncio.get_running_loop().create_future()
        )
        self.ticks = {
            file["path"]: ft.Checkbox(
                label=file["path"],
                value=file["path"] not in skipped,
                on_change=self._on_tick,
            )
            for file in read.files
        }
        self.count = ft.Text(size=13)
        self.attach_btn = ft.TextButton(ATTACH_LABEL, on_click=self._on_attach)
        self.dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text(PREVIEW_TITLE),
            content=ft.Container(
                ft.Column(
                    [
                        ft.Text(PREVIEW_TEXT, size=13),
                        self.count,
                        ft.ListView(self._rows(), expand=True, spacing=2),
                    ],
                    spacing=10,
                ),
                width=640,
                height=520,
            ),
            actions=[
                ft.TextButton(CANCEL_LABEL, on_click=lambda e: self._close(None)),
                self.attach_btn,
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._show_count()

    def _rows(self) -> list[ft.Control]:
        """The files with something written over and their lines, then the others."""
        rows: list[ft.Control] = []
        others = [path for path in self.ticks if path not in self.read.masked]
        if self.read.masked:
            rows.append(_heading(f"{MASKED_TITLE} ({len(self.read.masked)})"))
        for path, masked in self.read.masked.items():
            rows.append(self.ticks[path])
            rows.append(
                ft.Container(
                    ft.Text(
                        "\n".join(masked_lines(masked)),
                        size=12,
                        font_family="Consolas",
                        color=theme.MUTED,
                        selectable=True,
                    ),
                    padding=ft.Padding.only(left=40, bottom=6),
                )
            )
        if self.read.masked and others:
            rows.append(_heading(f"{OTHERS_TITLE} ({len(others)})"))
        return rows + [self.ticks[path] for path in others]

    @property
    def taken_out(self) -> frozenset[str]:
        """The files without a tick."""
        return frozenset(path for path, tick in self.ticks.items() if not tick.value)

    def _show_count(self) -> None:
        """How much goes; without a single file there is nothing to attach."""
        going = [path for path in self.ticks if path not in self.taken_out]
        hidden = sum(m.count for path, m in self.read.masked.items() if path in going)
        self.count.value = f"Тръгват {len(going)} от {files_text(len(self.ticks))}" + (
            f", скрити стойности: {hidden}." if hidden else "."
        )
        self.attach_btn.disabled = not going

    def _on_tick(self, e) -> None:
        """A file was taken out or put back: count again."""
        self._show_count()
        safe_update(self.dialog, self.count, self.attach_btn)

    def _on_attach(self, e) -> None:
        """The button "Закачи"."""
        self._close(self.taken_out)

    def _close(self, answer: frozenset[str] | None) -> None:
        """Give the answer and close; only the first one counts."""
        if not self.answer.done():
            self.answer.set_result(answer)
        close_dialog(self.dialog)


def _heading(text: str) -> ft.Text:
    """The title of a group of files."""
    return ft.Text(text, weight=ft.FontWeight.BOLD)


async def choose_files(
    page: ft.Page | None, read: FolderProject, skipped: Collection[str]
) -> frozenset[str] | None:
    """Show what of the folder would go: the files taken out, ``None`` for "Отказ".

    ``skipped`` are the ones taken out the last time: they come without a tick.
    """
    if page is None:
        return None
    preview = ProjectPreview(page, read, skipped)
    open_dialog(page, preview.dialog)
    try:
        return await preview.answer
    finally:
        preview.answer.cancel()
