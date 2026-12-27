"""The project of code attached to the conversation ("Проект с код", 2026-12-27).

⊕ → "Проект с код" opens a dialog for a folder; the app reads the Python files in it
(``views.code_folder``: no ``.env``, no data, no keys), shows what would go
(``views.project_preview``: any file can be taken out) and gives the rest to the backend,
which answers "къде се решава …?" and "какво става, ако …?" from it. Before anything of the
code goes to the paid model Лили asks in the conversation, once for a folder. The chip
"🗂 <име>" above the input says which project it is and its cross takes it away.

The answers are about the code as it is now: before a message is sent the folder is looked
at again, and when something in it has changed it is read and given to the backend anew.
What the person has taken out of a folder is kept in the settings (``project_skips``), so
it stays out then too.

``ChatProjectMixin`` is a part of ``ChatView``: it works on the state ``ChatView.__init__``
creates - ``session_id``, ``api_client``, ``page_ref``, ``settings``, ``file_picker``,
``project_row`` and ``code_project``.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import flet as ft

from api.errors import APIError
from api.models import CodeProject
from state.settings import save_settings
from views import theme
from views.code_folder import (
    NOT_READ_TEXT,
    TOO_LARGE_TEXT,
    FolderProject,
    ProjectNotRead,
    folder_stamp,
    read_folder,
)
from views.project_preview import choose_files, files_text
from views.ui_utils import (
    SETTINGS_NOT_SAVED_TEXT,
    describe_error,
    error_for_log,
    is_unexpected,
    safe_update,
    show_notice,
    show_snackbar,
)

logger = logging.getLogger(__name__)

# The label of the item of the menu (views.chat_modes); the backend names it in its answers.
PROJECT_LABEL = "Проект с код"
PROJECT_CHIP_TOOLTIP = (
    "Питай Лили за тази програма: „къде се решава…?“, „какво става, ако…?“, „искам…, "
    "къде да сменя?“. Отговаря DeepSeek; кодът тръгва натам чак след твоето „да“. "
    "Кръстчето маха проекта от разговора."
)


class ChatProjectMixin:
    """The attached project of ``ChatView``: its chip, the choice of a folder, the cross."""

    def _build_project_row(self) -> ft.Row:
        """The row of the chip of the project (hidden while there is none)."""
        self.code_project: CodeProject | None = None
        # The state of a folder on the disk when it was last given to the backend, for
        # each chat: every one has a copy of the code of its own there.
        self._project_stamps: dict[tuple[str, str], str] = {}
        # The folders the person was told cannot be read any more.
        self._project_warned: set[str] = set()
        return ft.Row(spacing=6, visible=False)

    async def load_project(self, *_args) -> None:
        """Read which project the open conversation has and show it."""
        session_id = self.session_id
        try:
            project = await self.api_client.get_session_project(session_id)
        except Exception as e:
            # The chat works without the chip; a backend without the endpoint says 404.
            logger.warning(
                "Failed to read the project of chat %s: %s",
                session_id[:8],
                e,
                exc_info=is_unexpected(e),
            )
            return
        if self._is_open(session_id):
            self.code_project = project
            self._render_project()

    def _refresh_project(self) -> None:
        """Read it again in the background."""
        if self.page_ref is not None:
            self.page_ref.run_task(self.load_project)

    def _forget_project(self) -> None:
        """Another conversation: its project is read when it opens."""
        self.code_project = None
        self._render_project()

    def _render_project(self) -> None:
        """Draw the chip of the project; no project, no row."""
        project = self.code_project
        if project is None:
            self.project_row.controls = []
        else:
            self.project_row.controls = [
                ft.Chip(
                    label=ft.Text(
                        f"🗂 {project.name} · {files_text(project.files)}", size=12
                    ),
                    leading=ft.Icon(ft.Icons.CODE, size=16, color=theme.ACCENT),
                    tooltip=PROJECT_CHIP_TOOLTIP,
                    delete_icon_tooltip="Махни проекта от разговора",
                    on_delete=self.on_project_remove,
                )
            ]
        self.project_row.visible = project is not None
        safe_update(self, self.project_row)

    async def on_project_remove(self, e=None) -> None:
        """The cross of the chip: the backend forgets the code."""
        session_id = self.session_id
        try:
            await self.api_client.delete_session_project(session_id)
        except Exception as ex:
            logger.error(
                "Failed to take the project of chat %s away: %s",
                session_id[:8],
                ex,
                exc_info=is_unexpected(ex),
            )
            show_snackbar(
                self.page_ref, f"Проектът не беше махнат. {describe_error(ex)}"
            )
            return
        if self._is_open(session_id):
            self._forget_project()
        show_snackbar(
            self.page_ref, "Проектът е махнат от този разговор.", success=True
        )

    async def on_project_click(self, e=None) -> None:
        """The item of the menu: choose a folder and attach the project in it."""
        # The chat the folder is chosen for: another may be opened meanwhile.
        session_id = self.session_id
        try:
            folder = await self.file_picker.get_directory_path(
                dialog_title="Папката на програмата (чета само файловете на Python)"
            )
        except Exception as ex:
            logger.error("The folder dialog failed: %s", ex, exc_info=is_unexpected(ex))
            show_snackbar(self.page_ref, "Диалогът за избор на папка не се отвори.")
            return
        if folder:
            await self.attach_project(session_id, folder)

    async def attach_project(self, session_id: str, folder: str) -> None:
        """Read ``folder``, show what would go and attach what was left.

        The person hears how it went; "Отказ" sends nothing.
        """
        show_notice(self.page_ref, "Чета кода в папката…")
        try:
            stamp = await asyncio.to_thread(folder_stamp, folder)
            read = await asyncio.to_thread(read_folder, folder)
            taken_out = await choose_files(self.page_ref, read, self._skips_of(folder))
            if taken_out is None or not self._keep_skips(folder, read, taken_out):
                return
            # What was shown is what goes, whatever has happened on the disk since.
            read = read.without(taken_out)
            project = await self.api_client.put_session_project(
                session_id, read.payload()
            )
            self._project_stamps[session_id, folder] = stamp
            self._project_warned.discard(folder)
        except Exception as ex:
            # The folder is the person's own: the log only says what went wrong.
            logger.warning(
                "A project was not attached: %s",
                error_for_log(ex),
                exc_info=not isinstance(ex, ProjectNotRead) and is_unexpected(ex),
            )
            show_snackbar(
                self.page_ref,
                f"Проектът не беше закачен: {self._project_error_text(ex)}.",
            )
            return
        if self._is_open(session_id):
            self.code_project = project
            self._render_project()
        told = (
            f"🗂 Закачих „{project.name}“: {files_text(project.files)}, "
            f"{project.lines} реда. Питай ме за него."
        )
        if taken_out:
            told += f" Без {files_text(len(taken_out))}, които махна."
        if left_out := read.left_out - len(taken_out):
            told += f" Настрана останаха {files_text(left_out)} (тестове и нечетими)."
        if read.hidden:
            told += (
                f" Скрих {read.hidden} стойности, които приличат на ключ или парола."
            )
        show_snackbar(self.page_ref, told, success=True)

    def _skips_of(self, folder: str) -> frozenset[str]:
        """The files of ``folder`` the person has taken out before."""
        return frozenset(self.settings.project_skips.get(str(Path(folder)), ()))

    def _keep_skips(
        self, folder: str, read: FolderProject, taken_out: frozenset[str]
    ) -> bool:
        """Remember what was taken out of ``folder``; ``False`` when it was not saved.

        Then nothing may be sent: after a restart the file would go by itself. A file
        taken out earlier that is not there now stays on the list, it may come back.
        """
        before = self._skips_of(folder)
        now = taken_out | (before - {file["path"] for file in read.files})
        if now == before:
            return True
        snapshot = self.settings.snapshot()
        skips = {**self.settings.project_skips, str(Path(folder)): sorted(now)}
        self.settings.project_skips = {f: paths for f, paths in skips.items() if paths}
        if not save_settings(self.settings):
            self.settings.restore(snapshot)
            show_snackbar(
                self.page_ref, f"{SETTINGS_NOT_SAVED_TEXT} Проектът не беше закачен."
            )
            return False
        # The other chats with this folder have the files as they were chosen before.
        self._project_stamps = {
            key: stamp
            for key, stamp in self._project_stamps.items()
            if key[1] != folder
        }
        return True

    async def _read_project_again(self, session_id: str) -> None:
        """Before a message: give the backend the code as it is now, if it has changed.

        A failure never stops the message: the answer is from the code read before, and
        the line under it says when that was. The person is told once.
        """
        project = self.code_project
        if project is None or not project.folder:
            return
        folder = project.folder
        try:
            stamp = await asyncio.to_thread(folder_stamp, folder)
            if self._project_stamps.get((session_id, folder)) == stamp:
                return
            read = await asyncio.to_thread(read_folder, folder, self._skips_of(folder))
            if read.digest != project.digest:
                fresh = await self.api_client.put_session_project(
                    session_id, read.payload()
                )
                if self._is_open(session_id):
                    self.code_project = fresh
                    self._render_project()
            self._project_stamps[session_id, folder] = stamp
            self._project_warned.discard(folder)
        except Exception as ex:
            logger.warning(
                "The project of chat %s was not read again: %s",
                session_id[:8],
                error_for_log(ex),
                exc_info=not isinstance(ex, ProjectNotRead) and is_unexpected(ex),
            )
            if folder not in self._project_warned:
                self._project_warned.add(folder)
                show_snackbar(
                    self.page_ref,
                    f"Не прочетох „{project.name}“ наново ({self._project_error_text(ex)}). "
                    "Лили отговаря по кода, който е прочела преди.",
                )

    @staticmethod
    def _project_error_text(error: BaseException) -> str:
        """Why a project was not read or not taken, in words the user can act on."""
        if isinstance(error, ProjectNotRead):
            return str(error)
        if isinstance(error, OSError):
            return NOT_READ_TEXT
        if isinstance(error, APIError):
            if error.status == 413:
                return TOO_LARGE_TEXT
            if error.status == 404:
                return "бекендът още не знае за проекти, рестартирай го"
        return describe_error(error).rstrip(".")
