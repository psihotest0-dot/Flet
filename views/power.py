"""The power button: closes Lili and everything the desktop shortcut "Lili" started.

The work is done by ``scripts\\stop-lili.ps1`` of the backend repository (the counterpart of
``start-lili.ps1``): the backend, Lemonade with the chat model, VS Code, Docker Desktop and this
client. The client asks first, starts the script in its own window - a process of its own, so it
goes on while this window closes - and then closes itself the way the X of the window does.

The script is looked for next to this client: ``..\\GO\\scripts\\stop-lili.ps1`` (the two
repositories are sibling folders, as ``start-lili.ps1`` assumes too). ``LILI_STOP_SCRIPT`` names
another place.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

STOP_SCRIPT_ENV = "LILI_STOP_SCRIPT"

POWER_TOOLTIP = "Изключи Лили и всичко, пуснато от иконата"
CONFIRM_TITLE = "Изключи Лили?"
CONFIRM_TEXT = (
    "Ще се затворят:\n"
    "• бекендът — докато е спрян, Лили не отговаря и в Телеграм, напомнянията чакат;\n"
    "• Lemonade и моделът (видеопаметта се освобождава);\n"
    "• VS Code — и сесиите с Claude в него;\n"
    "• Docker Desktop — и ботът Alpaca и дневният бекъп на базата;\n"
    "• този прозорец.\n\n"
    "Всичко тръгва отново от иконата „Lili“ на плота."
)
CONFIRM_BUTTON = "Изключи"


def stop_script_path(environ: dict[str, str] | None = None) -> Path:
    """Where ``stop-lili.ps1`` is: ``LILI_STOP_SCRIPT``, else the sibling GO repository."""
    env = os.environ if environ is None else environ
    named = env.get(STOP_SCRIPT_ENV, "").strip()
    if named:
        return Path(named)
    return Path(__file__).resolve().parents[2] / "GO" / "scripts" / "stop-lili.ps1"


def no_script_text(path: Path) -> str:
    """What is said when ``stop-lili.ps1`` is not at ``path``."""
    return f"Не намирам {path}: нищо не е изключено. ({STOP_SCRIPT_ENV} посочва друго място.)"


START_FAILED_TEXT = (
    "Скриптът за изключване не тръгна: нищо не е изключено (виж app.log)."
)


def start_stop_script(
    path: Path, popen: Callable[..., object] = subprocess.Popen
) -> None:
    """Start the script in a new, minimized console window of its own.

    A new console and process group: the script must outlive this client, which closes right
    after, and it must not get the Ctrl+C that the script itself sends to stop the backend.
    """
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Minimized",
            "-File",
            str(path),
        ],
        cwd=str(path.parent),
        creationflags=flags,
        close_fds=True,
    )
