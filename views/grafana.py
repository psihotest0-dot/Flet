"""The graphs of Grafana, started and stopped with a button in the tab "Състояние".

Grafana draws the days of Lili's answers and takes about 0.4 GB, so it runs only while
somebody looks at it. The work is done by ``scripts\\grafana.ps1`` of the backend
repository: it starts Grafana and opens the graphs in the browser, or stops it with
``-Stop``. The numbers are collected by Prometheus and the database, also while Grafana
is stopped.

The script is looked for next to this client, ``..\\GO\\scripts\\grafana.ps1``, as the
power button does (``views/power.py``); ``LILI_GRAFANA_SCRIPT`` names another place.
Whether Grafana runs is asked from its port on this computer, not from the backend: the
card works while the backend is down too.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import flet as ft

from views import theme
from views.ui_utils import safe_update

logger = logging.getLogger(__name__)

GRAFANA_SCRIPT_ENV = "LILI_GRAFANA_SCRIPT"
HOST = "127.0.0.1"
PORT = 3000
PORT_TIMEOUT = 1.0
# How often the script is asked whether it is ready, in seconds.
POLL_SECONDS = 0.2

TITLE = "Графики (Grafana)"
RUNS_TEXT = "Работи и заема около 0,4 GB памет. Спри я, когато не гледаш графиките."
STOPPED_TEXT = (
    "Спряна. Данните се събират и без нея; „Пусни“ отваря графиките в браузъра."
)
STARTING_TEXT = "Пускам я…"
STOPPING_TEXT = "Спирам я…"
START_FAILED_TEXT = "Не тръгна. Работи ли Docker?"
STOP_FAILED_TEXT = "Не спря. Работи ли Docker?"
START_BUTTON = "Пусни"
OPEN_BUTTON = "Отвори"
STOP_BUTTON = "Спри"


def grafana_script_path(environ: dict[str, str] | None = None) -> Path:
    """Where ``grafana.ps1`` is: ``LILI_GRAFANA_SCRIPT``, else the sibling GO repository."""
    env = os.environ if environ is None else environ
    named = env.get(GRAFANA_SCRIPT_ENV, "").strip()
    if named:
        return Path(named)
    return Path(__file__).resolve().parents[2] / "GO" / "scripts" / "grafana.ps1"


def no_script_text(path: Path) -> str:
    """What is said when ``grafana.ps1`` is not at ``path``."""
    return f"Не намирам {path}. ({GRAFANA_SCRIPT_ENV} посочва друго място.)"


async def is_running() -> bool:
    """Whether something listens on the port of Grafana on this computer."""
    try:
        async with asyncio.timeout(PORT_TIMEOUT):
            _reader, writer = await asyncio.open_connection(HOST, PORT)
    except OSError:  # TimeoutError is one too
        return False
    writer.close()
    return True


async def run_script(
    path: Path, stop: bool, popen: Callable[..., subprocess.Popen] = subprocess.Popen
) -> int:
    """Run the script without a window and give its exit code.

    Its output is not kept: a failed SQL line could carry the password of the reader.
    The script goes on when the window of the client closes meanwhile.
    """
    process = popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(path),
            *(["-Stop"] if stop else []),
        ],
        cwd=str(path.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    # Asked now and then: a thread that waits for it would hold the closing of the window.
    while (code := process.poll()) is None:  # noqa: ASYNC110
        await asyncio.sleep(POLL_SECONDS)
    return code


class GrafanaCard(ft.Container):
    """The card: whether Grafana runs, and the buttons that start, open or stop it."""

    def __init__(self) -> None:
        super().__init__()
        self.busy = False
        self.icon = ft.Icon(ft.Icons.INSERT_CHART_OUTLINED, color=theme.FAINT)
        self.state = ft.Text("", size=12, color=theme.MUTED)
        # The script opens the graphs in the browser, also when Grafana runs already.
        self.start_btn = ft.OutlinedButton(START_BUTTON, on_click=self.on_start)
        self.stop_btn = ft.OutlinedButton(STOP_BUTTON, on_click=self.on_stop)
        self.padding = 10
        self.border_radius = 8
        self.bgcolor = theme.CARD
        self.content = ft.Row(
            [
                self.icon,
                ft.Column(
                    [ft.Text(TITLE, weight=ft.FontWeight.BOLD), self.state],
                    spacing=2,
                    expand=True,
                ),
                self.start_btn,
                self.stop_btn,
            ]
        )
        self._show(False)

    def _show(self, running: bool, problem: str = "") -> None:
        """Draw whether it runs, or the problem, and the buttons that fit."""
        self.icon.color = theme.OK if running else theme.FAINT
        self.state.value = problem or (RUNS_TEXT if running else STOPPED_TEXT)
        self.state.color = theme.PROBLEM if problem else theme.MUTED
        self.start_btn.content = OPEN_BUTTON if running else START_BUTTON
        self.stop_btn.visible = running
        self.start_btn.disabled = self.stop_btn.disabled = self.busy
        safe_update(self)

    async def refresh(self) -> None:
        """Ask again whether Grafana runs; not while the script works."""
        running = await is_running()
        if not self.busy:
            self._show(running)

    async def on_start(self, e) -> None:
        """The button "Пусни", or "Отвори" when it runs already."""
        await self._run(stop=False)

    async def on_stop(self, e) -> None:
        """The button "Спри"."""
        await self._run(stop=True)

    async def _run(self, stop: bool) -> None:
        """Run the script (``stop``: with ``-Stop``) and look at the port again."""
        if self.busy:
            return
        path = grafana_script_path()
        if not path.is_file():
            logger.error("Grafana: there is no %s.", path)
            self._show(await is_running(), no_script_text(path))
            return
        self.busy = True
        self.state.value = STOPPING_TEXT if stop else STARTING_TEXT
        self.state.color = theme.MUTED
        self.start_btn.disabled = self.stop_btn.disabled = True
        safe_update(self)
        what = "stop" if stop else "start"
        problem = STOP_FAILED_TEXT if stop else START_FAILED_TEXT
        try:
            code = await run_script(path, stop)
            if code == 0:
                logger.info("Grafana: %s done.", what)
                problem = ""
            else:
                logger.error("Grafana: %s ended with exit code %s.", what, code)
        except OSError as ex:
            logger.error("Grafana: %s did not run: %s", what, ex)
        finally:
            self.busy = False
        self._show(await is_running(), problem)
