from __future__ import annotations

import subprocess
from pathlib import Path

from views import power


def test_the_script_is_looked_for_in_the_sibling_go_repository():
    path = power.stop_script_path({})
    flet_dir = Path(power.__file__).resolve().parents[1]
    assert path == flet_dir.parent / "GO" / "scripts" / "stop-lili.ps1"


def test_an_environment_variable_names_another_script():
    assert power.stop_script_path({power.STOP_SCRIPT_ENV: r"D:\x\stop.ps1"}) == Path(
        r"D:\x\stop.ps1"
    )
    # An empty value is no value.
    assert power.stop_script_path({power.STOP_SCRIPT_ENV: "  "}).name == "stop-lili.ps1"


def test_the_script_runs_in_a_window_and_a_process_group_of_its_own(tmp_path):
    calls = []
    script = tmp_path / "stop-lili.ps1"
    power.start_stop_script(script, popen=lambda *a, **kw: calls.append((a, kw)))

    (args,), kwargs = calls[0]
    assert args[0] == "powershell.exe"
    assert args[-2:] == ["-File", str(script)]
    assert "Minimized" in args
    assert kwargs["cwd"] == str(tmp_path)
    assert kwargs["close_fds"] is True
    want = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    assert kwargs["creationflags"] == want


def test_the_question_names_what_stops_with_it():
    for part in (
        "бекендът",
        "Телеграм",
        "Lemonade",
        "VS Code",
        "Claude",
        "Docker",
        "Alpaca",
    ):
        assert part in power.CONFIRM_TEXT
    assert "иконата" in power.CONFIRM_TEXT
