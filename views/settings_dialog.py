"""Settings dialog: backend address, connection check, chat name and the user_id."""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Callable
from urllib.parse import urlsplit

import flet as ft

from api.client import APIClient
from state.settings import DEFAULT_DISPLAY_NAME, MAX_DISPLAY_NAME_CHARS
from views import theme
from views.ui_utils import (
    close_dialog,
    copy_text,
    is_unexpected,
    open_dialog,
    safe_update,
)

logger = logging.getLogger(__name__)

INSECURE_URL_NOTE = (
    "Адресът е с http:// към друг компютър: user_id (ключът към историята ти) и "
    "разговорите минават по мрежата без шифроване. Ползвай https://."
)

USER_ID_NOTE = (
    "Това е ключът към историята ти - запази settings.json. "
    "Нужен е и за свързване на Telegram (/link)."
)


def validate_base_url(value: str | None) -> str:
    """Return ``value`` as a clean Base URL or raise ``ValueError`` with the reason.

    Surrounding blanks and a trailing ``/`` are dropped (both are paste
    artefacts); anything else that would not form a usable address is refused.
    """
    url = (value or "").strip()
    if not url:
        raise ValueError("Въведи адрес на бекенда.")
    if any(ch.isspace() for ch in url):
        raise ValueError("Адресът не може да съдържа интервали.")
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Адресът трябва да започва с http:// или https://")

    try:
        parts = urlsplit(url)
    except ValueError:  # http://[::1
        raise ValueError("Невалиден адрес.") from None
    try:
        _ = parts.port  # raises for a non-numeric or out-of-range port
    except ValueError:
        raise ValueError("Невалиден порт.") from None
    if not parts.hostname:
        raise ValueError("Липсва име на хост, напр. http://127.0.0.1:8080")
    if parts.username is not None or parts.password is not None:
        # The address is kept in settings.json and written to app.log as it is.
        raise ValueError("Адресът не може да съдържа потребител или парола (…@).")
    if parts.query or parts.fragment:
        raise ValueError("Адресът не може да съдържа ? или #.")
    return url.rstrip("/")


def is_plain_http_to_another_computer(url: str | None) -> bool:
    """Whether ``url`` is ``http://`` to a host that is not this computer.

    Everything the client sends carries the ``user_id`` (the key to the history, the
    memories and the files) and the chats; over plain http to another computer they
    travel readable by anyone on the way. ``https://`` and an address of this very
    computer (``localhost``, ``127.0.0.1``, ``::1``) are fine.
    """
    try:
        parts = urlsplit((url or "").strip())
        host = parts.hostname
    except ValueError:
        return False
    if parts.scheme.lower() != "http" or not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        # A name, not an address: it may be any computer.
        return True


def clean_display_name(value: str | None) -> str:
    """The name for the user's chat messages: trimmed, at most the allowed length.

    A blank name means "the default", as in ``Settings``.
    """
    name = (value or "").strip()[:MAX_DISPLAY_NAME_CHARS].strip()
    return name or DEFAULT_DISPLAY_NAME


class SettingsDialog:
    """Modal dialog for the Base URL, the chat name and a read-only ``user_id``.

    Saving only validates and hands the clean URL and name to ``on_save``;
    persisting them and swapping the API client stays with the app (``main.py``).
    """

    def __init__(
        self,
        page: ft.Page,
        user_id: str | None,
        base_url: str,
        on_save: Callable[[str, str], None],
        display_name: str = DEFAULT_DISPLAY_NAME,
    ):
        self.page = page
        self.user_id = user_id or ""
        self._on_save = on_save
        self._checking = False
        # Raised by every ``open``: a check still on its way belongs to the dialog that
        # was closed and must not draw into the one opened again.
        self._opening = 0

        self.base_url_field = ft.TextField(
            label="Base URL",
            value=base_url,
            on_submit=self._save,
            on_change=self._on_url_change,
        )
        # Not an error: the address is saved all the same, but the user is told.
        self.base_url_warning = ft.Text(
            INSECURE_URL_NOTE, size=12, color=theme.ATTENTION, visible=False
        )
        self.check_btn = ft.OutlinedButton(
            "Провери връзката",
            icon=ft.Icons.NETWORK_CHECK,
            on_click=self._check_connection,
        )
        self.check_progress = ft.ProgressRing(
            width=16, height=16, stroke_width=2, visible=False
        )
        self.check_result = ft.Text("", size=13, visible=False)

        self.display_name_field = ft.TextField(
            label="Име в чата",
            value=display_name,
            max_length=MAX_DISPLAY_NAME_CHARS,
            helper=f"Как се казваш в чата. Празно = „{DEFAULT_DISPLAY_NAME}“.",
            on_submit=self._save,
        )

        self.user_id_field = ft.TextField(
            label="User ID",
            value=self.user_id,
            read_only=True,
            text_size=13,
            expand=True,
        )
        self.copy_btn = ft.IconButton(
            icon=ft.Icons.COPY,
            tooltip="Копирай",
            on_click=self._copy_user_id,
        )

        self.dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Настройки"),
            content=ft.Column(
                [
                    self.base_url_field,
                    self.base_url_warning,
                    ft.Row(
                        [self.check_btn, self.check_progress],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.check_result,
                    self.display_name_field,
                    ft.Divider(),
                    ft.Row([self.user_id_field, self.copy_btn]),
                    ft.Text(USER_ID_NOTE, size=12, color=theme.MUTED),
                ],
                tight=True,
                width=480,
            ),
            actions=[
                ft.TextButton("Отказ", on_click=self._cancel),
                ft.TextButton("Запази", on_click=self._save),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )

    # ------------------------------------------------------------------ open
    def open(self, base_url: str, display_name: str = DEFAULT_DISPLAY_NAME) -> None:
        """Show the dialog with the currently saved values and a clean state."""
        self.base_url_field.value = base_url
        self.base_url_field.error = None
        self.base_url_warning.visible = is_plain_http_to_another_computer(base_url)
        self.display_name_field.value = display_name
        self._opening += 1
        self._checking = False
        self.check_btn.disabled = False
        self.check_progress.visible = False
        self.check_result.visible = False
        self.copy_btn.icon = ft.Icons.COPY
        self.copy_btn.icon_color = None
        self.copy_btn.tooltip = "Копирай"
        open_dialog(self.page, self.dialog)

    def _on_url_change(self, e) -> None:
        """Show or hide the warning as the address is typed; nothing is asked of the backend."""
        warn = is_plain_http_to_another_computer(self.base_url_field.value)
        if warn != self.base_url_warning.visible:
            self.base_url_warning.visible = warn
            safe_update(self.dialog, self.base_url_warning)

    def _cancel(self, e) -> None:
        """Close it; nothing is changed."""
        close_dialog(self.dialog)

    def _save(self, e) -> None:
        """Check the address, close and hand the clean values to ``on_save``."""
        url = self._validated_url()
        if url is None:
            return
        close_dialog(self.dialog)
        self._on_save(url, clean_display_name(self.display_name_field.value))

    def _validated_url(self) -> str | None:
        """The clean address, or ``None`` after marking the field as invalid."""
        try:
            url = validate_base_url(self.base_url_field.value)
        except ValueError as ex:
            self.base_url_field.error = str(ex)
            url = None
        else:
            self.base_url_field.error = None
        safe_update(self.dialog, self.base_url_field)
        return url

    # ------------------------------------------------------------- user id
    async def _copy_user_id(self, e) -> None:
        """The sign for "copied" shows only when it was."""
        if not await copy_text(self.page, self.user_id):
            return
        self.copy_btn.icon = ft.Icons.CHECK
        self.copy_btn.icon_color = theme.OK
        self.copy_btn.tooltip = "Копирано"
        safe_update(self.dialog, self.copy_btn)

    # --------------------------------------------------------- connection
    async def _check_connection(self, e) -> None:
        """Probe ``/healthz`` of the address in the field (saved or not)."""
        if self._checking:
            return
        url = self._validated_url()
        if url is None:
            return

        opening = self._opening
        self._set_checking(True)
        healthy = False
        try:
            # The probe has to use the typed address, not the saved client, and it goes
            # without the user_id: the address is not saved yet, and /healthz needs none.
            async with APIClient(base_url=url, user_id=None) as client:
                healthy = await client.check_health()
        except Exception as ex:
            logger.warning(
                "Connection check failed: %s", ex, exc_info=is_unexpected(ex)
            )
        finally:
            if opening == self._opening:
                self._set_checking(False)

        logger.info(
            "Connection check for %s: %s", url, "ok" if healthy else "no answer"
        )
        if opening != self._opening:
            # The dialog was closed and opened again meanwhile: not its answer.
            return
        if healthy:
            self._show_result("Връзката е успешна.", theme.OK)
        else:
            self._show_result(f"Няма връзка с {url}", theme.PROBLEM)

    def _set_checking(self, checking: bool) -> None:
        """The wheel while the address is being tried."""
        self._checking = checking
        self.check_btn.disabled = checking
        self.check_progress.visible = checking
        if checking:
            self.check_result.visible = False
        safe_update(self.dialog, self.check_btn, self.check_progress, self.check_result)

    def _show_result(self, text: str, color: str) -> None:
        """What the check of the address found."""
        self.check_result.value = text
        self.check_result.color = color
        self.check_result.visible = True
        safe_update(self.dialog, self.check_result)
