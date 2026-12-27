"""The question at the start when ``settings.json`` is lost and a good copy is there.

The ``user_id`` in it is the only key to the history, the memories and the files. The app
used to take the copy by itself; the person now sees which one it is and may also begin
anew. The copy stays on the disk either way (``state.settings``).
"""

from __future__ import annotations

import flet as ft

from state.settings import SettingsCopy
from views.timeline import full_label
from views.ui_utils import Choice, choice_dialog

COPY_TITLE = "Намерих предишните настройки"
USE_COPY = "copy"
START_ANEW = "anew"


def chats_text(count: int) -> str:
    """ "1 чат", "7 чата"."""
    return "1 чат" if count == 1 else f"{count} чата"


def copy_text(copy: SettingsCopy) -> str:
    """Which copy it is and what each of the two answers does."""
    settings = copy.settings
    return (
        "Файлът settings.json липсва или в него няма ключ към историята ти. Има копие "
        f"от {full_label(copy.made)}: {chats_text(len(settings.chat_sessions))}, "
        f"име „{settings.display_name}“.\n\n"
        "„Върни ги“ отваря разговорите, спомените и файловете както бяха.\n"
        "„Започни отначало“ прави нов ключ: старото няма да се вижда. Копието остава "
        "на диска."
    )


async def wants_copy(page: ft.Page, copy: SettingsCopy) -> bool:
    """Ask; only a clear "Започни отначало" leaves the copy."""
    answer = await choice_dialog(
        page,
        COPY_TITLE,
        copy_text(copy),
        [
            Choice(START_ANEW, "Започни отначало", destructive=True),
            Choice(USE_COPY, "Върни ги"),
        ],
        cancel_text=None,
    )
    return answer != START_ANEW
