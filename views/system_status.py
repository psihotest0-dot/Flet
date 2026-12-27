"""The tab "Състояние": what of the system works (the backend's P102, ``GET /system/status``).

The backend runs its checks at once, each for 4 s at most: the database, the local
model, the embedder, the background jobs, Telegram, the trading bot (Ф8: when it last
called and the Oracle's newest answer), DeepSeek and the newest automatic backup. Each
line is ✅ works, ❌ a problem or ⏸ turned off, with a detail in words.
The tab reads them when it is opened and on "Обнови"; it does not poll. Under the list
stands the card that starts and stops Grafana (``views/grafana.py``).
"""

from __future__ import annotations

import asyncio

import flet as ft

from api.client import APIClient
from api.models import (
    STATUS_OFF,
    STATUS_OK,
    RunningCode,
    StatusCheck,
    SystemStatus,
)
from views import theme
from views.grafana import GrafanaCard
from views.read_tab import ReadTab, card
from views.timeline import full_label

TITLE = "Състояние"
ABOUT_TEXT = (
    "Кое от системата работи: базата, моделът, търсенето, фоновите задачи, "
    "Telegram, трейдинг ботът (обажда ли се и какво му е отговорил Оракулът), "
    "DeepSeek и автоматичният бекъп."
)
OLD_BACKEND_TEXT = "Бекендът още не дава състоянието си — рестартирай го с новия код."
ALL_OK_TEXT = "всичко работи"


def state_icon(check: StatusCheck) -> tuple[str, str]:
    """The icon and its color for the state of a check (an unknown state is a problem)."""
    if check.state == STATUS_OK:
        return ft.Icons.CHECK_CIRCLE, theme.OK
    if check.state == STATUS_OFF:
        return ft.Icons.PAUSE_CIRCLE, theme.FAINT
    return ft.Icons.ERROR, theme.PROBLEM


def problems(status: SystemStatus) -> int:
    """How many checks found something that should work and does not."""
    return sum(1 for c in status.checks if c.state not in (STATUS_OK, STATUS_OFF))


def count_line(status: SystemStatus) -> str:
    """The count line: "всичко работи" or "2 проблема", with when it was checked."""
    n = problems(status)
    if n == 0:
        line = ALL_OK_TEXT
    else:
        line = "1 проблем" if n == 1 else f"{n} проблема"
    if status.checked_at:
        line += f" · проверено в {status.checked_at.astimezone():%H:%M:%S}"
    return line


def started_line(status: SystemStatus) -> str:
    """Since when the server runs and with which code; empty when it does not say."""
    parts = []
    if status.started_at:
        parts.append(f"Сървърът работи от {full_label(status.started_at)}")
    if code := code_text(status.code):
        parts.append(code)
    return " · ".join(parts)


def code_text(code: RunningCode | None) -> str:
    """The commit the backend was built from ("код 0095ae1 от …"); empty for none."""
    if code is None or not code.commit:
        return ""
    text = f"код {code.commit}"
    if code.committed_at:
        text += f" от {full_label(code.committed_at)}"
    if code.uncommitted:
        text += " и промени, които не са в git"
    return text


def check_card(check: StatusCheck) -> ft.Container:
    """The card of a check: its icon, its name and what it found."""
    icon, color = state_icon(check)
    return card(
        ft.Row(
            [
                ft.Icon(icon, color=color),
                ft.Column(
                    [
                        ft.Text(check.name, weight=ft.FontWeight.BOLD),
                        ft.Text(
                            check.detail,
                            size=12,
                            color=theme.PROBLEM
                            if check.state not in (STATUS_OK, STATUS_OFF)
                            else theme.MUTED,
                            selectable=True,
                        ),
                    ],
                    spacing=2,
                    expand=True,
                ),
            ]
        )
    )


class SystemStatusView(ReadTab):
    """The tab with the state of the system, and the button of Grafana."""

    TITLE = TITLE
    ABOUT = ABOUT_TEXT
    WHAT = "на състоянието"
    OLD_BACKEND_TEXT = OLD_BACKEND_TEXT

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__(page, api_client)
        self.grafana = GrafanaCard()
        self.content.controls.append(self.grafana)

    async def load(self, *_args):
        """The checks of the backend and, on its own, whether Grafana runs."""
        await asyncio.gather(super().load(), self.grafana.refresh())

    async def fetch(self) -> SystemStatus:
        """The checks of the backend, as it runs them now."""
        return await self.api_client.system_status()

    def render(self, data: SystemStatus) -> tuple[str, list[ft.Control]]:
        """A card for each check, then since when the server runs and which code."""
        controls: list[ft.Control] = [check_card(c) for c in data.checks]
        if line := started_line(data):
            controls.append(ft.Text(line, size=12, color=theme.MUTED))
        return count_line(data), controls
