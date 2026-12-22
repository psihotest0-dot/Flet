"""The button of Grafana in the tab "Състояние": the script it runs and what it says."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from api.client import APIClient
from api.errors import APIError
from api.models import SystemStatus
from views import grafana, theme
from views.grafana import GrafanaCard, run_script

# The guard in conftest.py replaces the one in the module: no test looks at a real port.
from views.grafana import is_running as real_is_running
from views.system_status import SystemStatusView


@pytest.fixture
def script(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "grafana.ps1"
    path.write_text("", encoding="ascii")
    monkeypatch.setenv(grafana.GRAFANA_SCRIPT_ENV, str(path))
    return path


def test_the_script_is_in_the_sibling_repository():
    path = grafana.grafana_script_path({})
    flet_dir = Path(grafana.__file__).resolve().parents[1]
    assert path == flet_dir.parent / "GO" / "scripts" / "grafana.ps1"


def test_a_setting_names_another_place():
    env = {grafana.GRAFANA_SCRIPT_ENV: r" D:\x\grafana.ps1 "}
    assert grafana.grafana_script_path(env) == Path(r"D:\x\grafana.ps1")
    blank = {grafana.GRAFANA_SCRIPT_ENV: "  "}
    assert grafana.grafana_script_path(blank).name == "grafana.ps1"


# ----------------------------------------------------------------- the port
@pytest.mark.asyncio
async def test_grafana_runs_when_its_port_answers(monkeypatch):
    writer = MagicMock()
    connect = AsyncMock(return_value=(MagicMock(), writer))
    monkeypatch.setattr(asyncio, "open_connection", connect)

    assert await real_is_running() is True

    connect.assert_awaited_once_with("127.0.0.1", 3000)
    writer.close.assert_called_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [ConnectionRefusedError(), TimeoutError()])
async def test_a_silent_port_is_a_stopped_grafana(monkeypatch, error):
    monkeypatch.setattr(asyncio, "open_connection", AsyncMock(side_effect=error))
    assert await real_is_running() is False


# --------------------------------------------------------------- the script
@pytest.mark.asyncio
@pytest.mark.parametrize("stop", [False, True])
async def test_the_script_runs_without_a_window(script, monkeypatch, stop):
    monkeypatch.setattr(grafana, "POLL_SECONDS", 0)
    process = MagicMock()
    process.poll.side_effect = [None, None, 3]
    popen = MagicMock(return_value=process)

    assert await run_script(script, stop, popen=popen) == 3

    (args,), kwargs = popen.call_args
    end = ["-File", str(script)] + (["-Stop"] if stop else [])
    assert args[0] == "powershell.exe"
    assert args[-len(end) :] == end
    assert ("-Stop" in args) is stop
    assert kwargs["cwd"] == str(script.parent)
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # The output may carry a password: nobody reads it.
    assert kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL


# ----------------------------------------------------------------- the card
def running(monkeypatch, *answers: bool) -> None:
    monkeypatch.setattr(grafana, "is_running", AsyncMock(side_effect=answers))


@pytest.mark.asyncio
async def test_the_card_says_whether_grafana_runs(monkeypatch):
    card = GrafanaCard()
    running(monkeypatch, True, False)

    await card.refresh()
    assert card.state.value == grafana.RUNS_TEXT
    assert card.icon.color == theme.OK
    assert card.start_btn.content == "Отвори"
    assert card.stop_btn.visible is True

    await card.refresh()
    assert card.state.value == grafana.STOPPED_TEXT
    assert card.icon.color == theme.FAINT
    assert card.start_btn.content == "Пусни"
    assert card.stop_btn.visible is False


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", [False, True])
async def test_a_press_runs_the_script_once_and_shows_the_new_state(
    script, monkeypatch, stop
):
    card = GrafanaCard()
    running(monkeypatch, True, not stop)
    seen = []

    async def work(path, stop_it):
        # A second press and "Обнови" while the script works change nothing.
        await card.on_start(None)
        await card.refresh()
        seen.append((path, stop_it, card.state.value))
        assert card.start_btn.disabled and card.stop_btn.disabled
        return 0

    monkeypatch.setattr(grafana, "run_script", work)
    await (card.on_stop if stop else card.on_start)(None)

    doing = grafana.STOPPING_TEXT if stop else grafana.STARTING_TEXT
    assert seen == [(script, stop, doing)]
    assert card.state.value == (grafana.STOPPED_TEXT if stop else grafana.RUNS_TEXT)
    assert not card.start_btn.disabled and not card.stop_btn.disabled


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", [False, True])
@pytest.mark.parametrize(
    "result", [{"return_value": 1}, {"side_effect": OSError("no powershell")}]
)
async def test_a_failed_script_is_said_and_the_buttons_work_again(
    script, monkeypatch, caplog, stop, result
):
    card = GrafanaCard()
    running(monkeypatch, stop)
    monkeypatch.setattr(grafana, "run_script", AsyncMock(**result))

    await (card.on_stop if stop else card.on_start)(None)

    failed = grafana.STOP_FAILED_TEXT if stop else grafana.START_FAILED_TEXT
    assert card.state.value == failed
    assert card.state.color == theme.PROBLEM
    assert card.stop_btn.visible is stop
    assert card.busy is False and card.start_btn.disabled is False
    assert [r.levelname for r in caplog.records if r.name == "views.grafana"] == [
        "ERROR"
    ]


@pytest.mark.asyncio
async def test_a_missing_script_is_said(tmp_path, monkeypatch):
    path = tmp_path / "none.ps1"
    monkeypatch.setenv(grafana.GRAFANA_SCRIPT_ENV, str(path))
    run = AsyncMock()
    monkeypatch.setattr(grafana, "run_script", run)
    card = GrafanaCard()

    await card.on_start(None)

    run.assert_not_awaited()
    assert card.state.value == grafana.no_script_text(path)
    assert card.busy is False


# ------------------------------------------------------------------ the tab
@pytest.mark.asyncio
@pytest.mark.parametrize("backend_works", [True, False])
async def test_the_tab_shows_the_card_also_while_the_backend_is_down(
    monkeypatch, backend_works
):
    from helpers import real_session

    api_client = MagicMock(spec=APIClient)
    api_client.system_status = (
        AsyncMock(return_value=SystemStatus(checks=[]))
        if backend_works
        else AsyncMock(side_effect=APIError(503, "down"))
    )
    session, connection = real_session()
    view = SystemStatusView(session.page, api_client)
    session.page.add(view)
    connection.sent.clear()
    running(monkeypatch, True)

    await view.load()

    assert view.grafana in view.content.controls
    assert view.grafana.state.value == grafana.RUNS_TEXT
    assert view.notice.visible is not backend_works
    assert connection.sent
