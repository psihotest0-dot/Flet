"""The window of the client: the menu, the tabs, the connection and the start of it all.

``main`` finds the settings; when they are lost and a copy is there, the person is asked
first (``views.settings_copy``). ``build_window`` makes the window for one session: the
settings and the look, the one ``APIClient`` everything shares, the side menu with a
view for each tab (``TABS``; all but the chat are built when first opened), the health
poll with its indicator and banners, the badges, and the clean-up when the window
closes. The logging to ``app.log`` is set up here too.
"""

import asyncio
import logging
import os
import sys
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from logging.handlers import RotatingFileHandler
from pathlib import Path

import flet as ft

from api.client import APIClient
from state.settings import (
    DEFAULT_DISPLAY_NAME,
    MIN_WINDOW_SIZE,
    THEME_DARK,
    THEME_LIGHT,
    Settings,
    SettingsCopy,
    find_settings,
    save_settings,
    use_copy,
)
from views import attention, power, theme
from views import badges as menu_badges
from views.badges import BadgeWatch
from views.bills import BillsView
from views.chat import ChatView
from views.diary import DiaryView
from views.files import FilesView
from views.look_dialog import LookDialog
from views.maps import MapsView
from views.memory import MemoryView
from views.oracle import OracleView
from views.read_tab import ReadTab
from views.reminders import RemindersView
from views.settings_copy import wants_copy
from views.settings_dialog import (
    INSECURE_URL_NOTE,
    SettingsDialog,
    is_plain_http_to_another_computer,
)
from views.side_menu import (
    ADVANCED,
    DAILY,
    LILI,
    NARROW_BELOW,
    MenuEntry,
    SideMenu,
)
from views.system_status import SystemStatusView
from views.ui_utils import (
    SETTINGS_NOT_SAVED_TEXT,
    confirm_dialog,
    has_open_dialog,
    is_unexpected,
    safe_update,
    show_snackbar,
)
from views.user_files import UserFilesView

logger = logging.getLogger(__name__)

LOG_FILE = Path(__file__).with_name("app.log")
HEALTH_CHECK_INTERVAL = 10
# How long closing the window waits for the HTTP client; then the window goes anyway.
CLOSE_TIMEOUT = 5.0


@dataclass(frozen=True)
class TabSpec:
    """One screen of the menu: its label, where it stands, how its view is built and
    how it is re-read."""

    label: str
    icon: ft.IconData
    group: str
    # Builds the view on the first visit. ``None`` for the chat, built at once.
    build: Callable[[ft.Page, APIClient], ft.Control] | None
    # The view's method that re-reads its data: when the tab is opened again, and when
    # the connection is back while it is the open one.
    reload: str | None = None


# The order of the menu (``views/side_menu.py``). Label, view and reload of a tab are
# one entry, so a tab moved in this list keeps all three; three tables by index did
# not. The chat stays first: the start and its keyboard shortcuts use index 0.
TABS = (
    TabSpec(menu_badges.CHAT, ft.Icons.CHAT_BUBBLE_OUTLINE, DAILY, None),
    TabSpec(menu_badges.BILLS, ft.Icons.RECEIPT_LONG, DAILY, BillsView, "refresh"),
    TabSpec(menu_badges.REMINDERS, ft.Icons.ALARM, DAILY, RemindersView, "refresh"),
    TabSpec(
        menu_badges.FILES, ft.Icons.FOLDER_OUTLINED, DAILY, FilesView, "initial_load"
    ),
    TabSpec(menu_badges.MEMORY, ft.Icons.PSYCHOLOGY, LILI, MemoryView, "refresh"),
    TabSpec("Дневникът на Лили", ft.Icons.MENU_BOOK, LILI, DiaryView, "refresh"),
    TabSpec(menu_badges.LILI_FILES, ft.Icons.EDIT_NOTE, LILI, UserFilesView, "refresh"),
    TabSpec("Карти", ft.Icons.MAP_OUTLINED, ADVANCED, MapsView, "refresh"),
    TabSpec("Бот", ft.Icons.SMART_TOY_OUTLINED, ADVANCED, OracleView, "refresh"),
    TabSpec(
        menu_badges.STATUS,
        ft.Icons.MONITOR_HEART_OUTLINED,
        ADVANCED,
        SystemStatusView,
        "refresh",
    ),
)
SETTINGS_LABEL = "Настройки"
COLORS_LABEL = "Цветове"
# Libraries that log every single request on INFO.
NOISY_LOGGERS = ("httpx", "httpcore")
UNEXPECTED_ERROR_TEXT = "Възникна неочаквана грешка. Подробностите са в app.log."


def short_id(value: str) -> str:
    """First 8 characters of an identifier - enough for the log, not the key."""
    return value[:8]


def log_file_is_attached() -> bool:
    """Whether the root logger already writes to ``app.log``."""
    target = os.path.abspath(LOG_FILE)
    return any(
        getattr(handler, "baseFilename", None) == target
        for handler in logging.getLogger().handlers
    )


def setup_logging():
    """Send the log to ``app.log`` and have uncaught exceptions written there too."""
    # ``main`` runs once per window session. A second call used to open ``app.log``
    # again just to throw the new handler away (basicConfig ignores it when the
    # root logger is configured), so the file is attached once.
    if not log_file_is_attached():
        _attach_log_file()
    # httpx logs every request on INFO - the health poll alone is a line every
    # 10 seconds, which drowned the real messages in app.log.
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    install_exception_hooks()


def _attach_log_file():
    """Write the log to ``app.log``: 1 MB a file, three older ones are kept."""
    logging.basicConfig(
        handlers=[
            RotatingFileHandler(
                LOG_FILE, maxBytes=1024 * 1024, backupCount=3, encoding="utf-8"
            )
        ],
        level=logging.INFO,
        # The logger name says which module wrote the line (api.client, views.chat, ...).
        format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
    )


def install_exception_hooks():
    """Write exceptions nobody caught to app.log.

    The window has no console, so an exception that ends a thread (or the whole
    start-up) used to leave no trace at all.
    """

    def log_unhandled(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = log_unhandled
    threading.excepthook = lambda args: log_unhandled(
        args.exc_type, args.exc_value, args.exc_traceback
    )


def keep_the_window_alive(page: ft.Page) -> None:
    """Show a message instead of Flet's error screen when an event handler raises.

    Flet 1.x answers an exception that escaped a handler by telling the client
    that the session crashed: the whole window becomes "Error running app" and
    stays so until the app is restarted - the answer being streamed and the text
    being typed go with it. By the time Flet calls ``session.error`` it has
    written the traceback to the log (logger ``flet``); from here on that call
    only tells the user, and the window stays as it was.

    Called at the end of ``main``: a failure while the window is being built
    still gets Flet's screen - there is nothing to keep alive yet.
    """

    def report(message: str) -> None:
        try:
            show_snackbar(page, UNEXPECTED_ERROR_TEXT)
        except Exception as ex:  # noqa: BLE001
            # Raised here it would escape Flet's own handler of the first error.
            logger.debug("The error message was not shown: %s", ex)

    page.session.error = report


async def run_health_checks(probe, on_change, interval: float = HEALTH_CHECK_INTERVAL):
    """Poll ``probe`` forever and call ``on_change(healthy)`` only on a flip.

    Repainting the status indicator on every poll marked the whole appbar dirty
    every few seconds for no reason.
    """
    healthy = None
    while True:
        try:
            is_healthy = await probe()
        except Exception as ex:
            logger.warning("Health check failed: %s", ex, exc_info=is_unexpected(ex))
            is_healthy = False

        if is_healthy != healthy:
            healthy = is_healthy
            on_change(healthy)

        await asyncio.sleep(interval)


def main(page: ft.Page):
    """Start one session; Flet calls it with the page."""
    setup_logging()
    page.title = "AI Agent Client"
    page.window.min_width, page.window.min_height = MIN_WINDOW_SIZE

    found = find_settings()
    if found.copy is None:
        build_window(page, found.settings)
    else:
        page.run_task(ask_and_build, page, found.settings, found.copy)


async def ask_and_build(page: ft.Page, fresh: Settings, copy: SettingsCopy) -> None:
    """The settings are lost: ask whose window to build, before anything is read.

    ``fresh`` is what is left without the copy. Closing the window instead of an answer
    changes nothing: the next start asks again.
    """
    theme.apply_theme(page, copy.settings)
    safe_update(page)
    if await wants_copy(page, copy):
        settings = use_copy(copy)
    else:
        logger.warning("The copy of the settings was refused; starting anew.")
        settings = fresh
    try:
        build_window(page, settings)
    except Exception as ex:
        # As Flet does when ``main`` itself raises; a task would only be logged.
        logger.exception("The window was not built")
        page.session.error(str(ex))


def build_window(page: ft.Page, settings: Settings) -> None:
    """Build the window for one session with these settings."""
    # As it was left (see ``keep_window_size``).
    page.window.width = settings.window_width
    page.window.height = settings.window_height
    page.window.maximized = settings.window_maximized
    theme.apply_theme(page, settings)

    # The stored user_id is the identity that owns the chat, memory and file
    # history on the backend, so it is reused verbatim. Minting a new one (or
    # "fixing" it) silently orphans everything that belongs to the old id;
    # only a settings file without any user_id gets a fresh one.
    if not settings.user_id:
        settings.user_id = str(uuid.uuid4())
        save_settings(settings)
        logger.info(
            "No user_id in settings, generated one: %s", short_id(settings.user_id)
        )
    else:
        logger.info("Using the stored user_id: %s", short_id(settings.user_id))
        try:
            uuid.UUID(settings.user_id)
        except ValueError:
            logger.warning(
                "settings.user_id %s... is not a canonical UUID; keeping the stored "
                "value so the existing history stays reachable.",
                short_id(settings.user_id),
            )

    logger.info("Starting the client for the backend at %s", settings.base_url)
    if is_plain_http_to_another_computer(settings.base_url):
        logger.warning(
            "The backend at %s is reached over plain http: the user_id and the "
            "chats are not encrypted on the way.",
            settings.base_url,
        )
    api_client = APIClient(base_url=settings.base_url, user_id=settings.user_id)

    def on_chat_session_changed(session_id: str) -> None:
        """React to another chat being opened.

        Memories belong to the user, not to a chat, so the Memory tab is not
        reloaded here - it refreshes when its tab is opened.
        """
        logger.info("Active chat session changed to %s", short_id(session_id))

    def show_unread(count: int) -> None:
        """The badge of "Чат": how many messages wait in the other chats."""
        menu.set_badge(menu_badges.CHAT, menu_badges.chat_badge(count))

    def on_chat_message() -> None:
        """Lili wrote something: an answer, a reminder, a report.

        Whoever works in another window sees the button on the taskbar. What she did
        meanwhile (a reminder went to its next day) is in the badges.
        """
        badge_watch.ask()
        attention.flash_taskbar(page.title)

    # The chat tab is built at once, before the handlers that use it (the
    # settings and the theme); the others on their first visit.
    chat_view = ChatView(
        page,
        api_client,
        on_session_changed=on_chat_session_changed,
        settings=settings,
        on_unread=show_unread,
        on_message=on_chat_message,
        # Not known yet (the first probe has not answered) is worth a try.
        online=lambda: healthy is not False,
    )
    # index -> view; tabs are created on first activation (see ensure_view below).
    views: dict[int, ft.Control] = {0: chat_view}

    def apply_settings(new_url: str, display_name: str = DEFAULT_DISPLAY_NAME):
        """Persist the validated Base URL and chat name; point the client at the URL."""
        # The chat view works on this very object (it keeps its session_id and
        # chat_sessions in it), so nothing is read back from the file: what is
        # saved is what every part of the app has seen, user_id included.
        snapshot = settings.snapshot()
        settings.base_url = new_url
        settings.display_name = display_name

        if not save_settings(settings):
            settings.restore(snapshot)
            # save_settings has logged the reason; this line says what was lost.
            logger.error("The new settings (Base URL %s) were not saved.", new_url)
            show_snackbar(page, SETTINGS_NOT_SAVED_TEXT)
            return
        logger.info("Settings saved: Base URL %s.", new_url)

        # The one client is kept and only pointed at the new address. Replacing
        # and closing it cut off an answer that was being streamed, broke the
        # proposal cards and the chat messages (they hold the client) and left
        # "Спри" cancelling on a client that was not streaming.
        if api_client.base_url != settings.base_url:
            api_client.set_base_url(settings.base_url)
            badge_watch.start_over()
            # The tooltip and the banner name the address.
            show_connection()
            # What is on the screen came from the old one.
            chat_view.read_again(history=True)
            reload_tab(open_index)
        chat_view.set_display_name(settings.display_name)

        show_snackbar(page, "Настройките са запазени успешно!", success=True)

    settings_dialog = SettingsDialog(
        page,
        user_id=settings.user_id,
        base_url=settings.base_url,
        on_save=apply_settings,
        display_name=settings.display_name,
    )

    def open_settings(e):
        """The entry "Настройки": the dialog with the values of now."""
        settings_dialog.open(settings.base_url, settings.display_name)

    # What the last probe found: ``None`` until the first one has answered, then
    # whether the backend is there. The indicator, its tooltip and the banner are
    # all drawn from it by ``show_connection``.
    healthy: bool | None = None

    status_icon = ft.Icon(ft.Icons.CIRCLE, size=16)
    status_label = ft.Text(size=13)
    status_pill = ft.Container(
        content=ft.Row([status_icon, status_label], spacing=6, tight=True),
        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
        border_radius=14,
    )
    offline_text = ft.Text(color=theme.ON_PROBLEM_BACKGROUND, expand=True)
    offline_banner = ft.Container(
        content=ft.Row(
            [
                ft.Icon(ft.Icons.CLOUD_OFF, color=theme.ON_PROBLEM_BACKGROUND),
                offline_text,
                ft.TextButton("Настройки", on_click=open_settings),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor=theme.PROBLEM_BACKGROUND,
        padding=ft.Padding.symmetric(horizontal=16, vertical=4),
        border_radius=8,
        visible=False,
    )
    # The same note the settings dialog shows, but on the main window: a line in
    # app.log alone is never seen.
    insecure_banner = ft.Container(
        content=ft.Row(
            [
                ft.Icon(ft.Icons.LOCK_OPEN, color=theme.ON_PROBLEM_BACKGROUND),
                ft.Text(
                    INSECURE_URL_NOTE, color=theme.ON_PROBLEM_BACKGROUND, expand=True
                ),
                ft.TextButton("Настройки", on_click=open_settings),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor=theme.PROBLEM_BACKGROUND,
        padding=ft.Padding.symmetric(horizontal=16, vertical=4),
        border_radius=8,
        visible=False,
    )

    def show_connection() -> None:
        """Draw the indicator and the banner from ``healthy`` and the address now set."""
        url = api_client.base_url
        if healthy is None:
            icon_color, label, tip = theme.MUTED, "Връзка…", "Проверявам връзката."
            label_color, background = theme.MUTED, None
        elif healthy:
            icon_color, label, tip = theme.OK, "Свързан", f"Свързан с {url}"
            label_color, background = theme.MUTED, None
        else:
            icon_color, label, tip = (
                theme.PROBLEM,
                "Няма връзка",
                f"Няма връзка с {url}",
            )
            label_color, background = (
                theme.ON_PROBLEM_BACKGROUND,
                theme.PROBLEM_BACKGROUND,
            )
        status_icon.color = icon_color
        status_label.value = label
        status_label.color = label_color
        status_pill.bgcolor = background
        status_pill.tooltip = tip
        offline_banner.visible = healthy is False
        offline_text.value = (
            f"Няма връзка с бекенда на {url}. Опитвам отново на всеки "
            f"{HEALTH_CHECK_INTERVAL} секунди."
        )
        insecure_banner.visible = is_plain_http_to_another_computer(url)
        # Before the first page update there is nothing to send: the controls go
        # out with the page, already drawn this way.
        safe_update(page, status_pill, offline_banner, insecure_banner)

    def set_status(is_healthy: bool):
        """What the health poll found; a connection that is back reads again what was
        missed.
        """
        nonlocal healthy
        was_offline = healthy is False
        healthy = is_healthy
        show_connection()
        if is_healthy:
            badge_watch.start_over()
        if is_healthy and was_offline:
            logger.info("The connection to the backend is back.")
            show_snackbar(page, "Връзката е възстановена.", success=True)
            read_again()
        elif not is_healthy:
            logger.warning("The backend does not answer.")

    show_connection()

    def theme_button_look(name: str) -> tuple[str, str]:
        """``(icon, tooltip)`` of the button that goes to the other theme."""
        if name == THEME_DARK:
            return ft.Icons.LIGHT_MODE, "Светла тема"
        return ft.Icons.DARK_MODE, "Тъмна тема"

    theme_button = ft.IconButton(
        icon=theme_button_look(settings.theme)[0],
        tooltip=theme_button_look(settings.theme)[1],
    )

    def change_look(**wanted: str) -> bool:
        """Set fields of the look (``LOOK``), keep them, and put them on the page.

        ``False`` when they could not be saved: then nothing has changed. The caller
        sends the page, together with what else follows from the choice.
        """
        what = ", ".join(f"{field}={value}" for field, value in wanted.items())
        snapshot = settings.snapshot()
        for field, value in wanted.items():
            setattr(settings, field, value)
        if not save_settings(settings):
            settings.restore(snapshot)
            # save_settings has logged the reason; this line says what was lost (what
            # was asked for: ``restore`` has put the old look back).
            logger.error("The look was not saved: %s.", what)
            show_snackbar(page, SETTINGS_NOT_SAVED_TEXT)
            return False
        logger.info("Look: %s.", what)
        theme.apply_theme(page, settings)
        return True

    def toggle_theme(e) -> None:
        """Go to the other theme."""
        if not change_look(
            theme=THEME_LIGHT if settings.theme == THEME_DARK else THEME_DARK
        ):
            return
        theme_button.icon, theme_button.tooltip = theme_button_look(settings.theme)
        safe_update(page)
        # The one thing that does not follow the theme by itself.
        chat_view.restyle_messages()

    theme_button.on_click = toggle_theme

    def change_colors(**wanted: str) -> bool:
        """What the dialog "Цветове" calls: the whole window follows at once."""
        changed = change_look(**wanted)
        if changed:
            safe_update(page)
        return changed

    look_dialog = LookDialog(page, settings, change_colors)

    async def power_off(e) -> None:
        """Close Lili and all the desktop shortcut started (views/power.py), after a yes."""
        script = power.stop_script_path()
        if not script.is_file():
            logger.error("Power off: there is no %s.", script)
            show_snackbar(page, power.no_script_text(script))
            return
        if not await confirm_dialog(
            page,
            power.CONFIRM_TITLE,
            power.CONFIRM_TEXT,
            confirm_text=power.CONFIRM_BUTTON,
        ):
            return
        try:
            power.start_stop_script(script)
        except OSError as ex:
            logger.error("Power off: %s did not start: %s", script, ex)
            show_snackbar(page, power.START_FAILED_TEXT)
            return
        logger.info("Power off: %s started; the window closes.", script)
        await close_window()

    page.appbar = ft.AppBar(
        title=ft.Row(
            [ft.Text("AI Agent"), status_pill], alignment=ft.MainAxisAlignment.START
        ),
        actions=[
            theme_button,
            ft.IconButton(
                ft.Icons.POWER_SETTINGS_NEW,
                tooltip=power.POWER_TOOLTIP,
                icon_color=theme.PROBLEM,
                on_click=power_off,
            ),
        ],
    )

    # The tab that is open now, by its place in ``TABS``.
    open_index = 0
    menu = SideMenu(
        [
            MenuEntry(tab.label, tab.icon, tab.group, partial(lambda i: open_tab(i), i))
            for i, tab in enumerate(TABS)
        ]
        + [
            MenuEntry(
                SETTINGS_LABEL,
                ft.Icons.SETTINGS,
                ADVANCED,
                lambda: open_settings(None),
                opens=False,
            ),
            MenuEntry(
                COLORS_LABEL,
                ft.Icons.PALETTE,
                ADVANCED,
                lambda: look_dialog.open(),
                opens=False,
            ),
        ],
        narrow=(page.width or page.window.width) < NARROW_BELOW,
    )
    badge_watch = BadgeWatch(api_client, menu.set_badge, lambda: healthy is True)
    api_client.on_write = badge_watch.ask

    async def probe_backend() -> bool:
        """Ask the client of now: a new Base URL may have been set since the last time."""
        # Saving a new Base URL points the same client at it, so the indicator
        # follows the new address on its next poll.
        return await api_client.check_health()

    task_handle = page.run_task(run_health_checks, probe_backend, set_status)
    badges_handle = page.run_task(badge_watch.run)

    closing = False

    def keep_window_size() -> None:
        """Remember how the user left the window, for the next start.

        A maximised window keeps the size it goes back to, and a minimised one has none:
        Windows gives both sizes nobody chose.
        """
        window = page.window
        if window.minimized:
            return
        now = {"window_maximized": bool(window.maximized)}
        if not window.maximized and window.width and window.height:
            now["window_width"] = round(window.width)
            now["window_height"] = round(window.height)
        if all(getattr(settings, name) == value for name, value in now.items()):
            return
        for name, value in now.items():
            setattr(settings, name, value)
        # A failure is in the log, and costs the size only.
        save_settings(settings)

    async def on_window_event(e: ft.WindowEvent):
        """Stop what the session runs and let the window go (the X of the window).

        ``page.on_disconnect`` is for a browser tab; a desktop window never
        raised it, so nothing was stopped on exit. With ``prevent_close`` the
        window stays until ``destroy()``.
        """
        if e.type == ft.WindowEventType.RESIZED:
            # Once, at the end of the pulling; after maximising and back as well.
            keep_window_size()
        if e.type != ft.WindowEventType.CLOSE:
            return
        await close_window()

    async def close_window() -> None:
        """The clean-up of the session, then ``destroy()``: the X and the power button.

        Whatever happens before ``destroy()`` - a clean-up that fails, or one that
        hangs - must not leave a window that cannot be closed, so it is in
        ``finally`` and the wait has a limit.
        """
        nonlocal closing
        if closing:
            # A second press of the X while the first is still being served.
            return
        closing = True
        logger.info("The window was closed, the HTTP client is shut down.")
        # Each step on its own: a view whose clean-up raises must not keep the
        # other views running or the HTTP client open.
        steps: list[tuple[str, Callable[[], object]]] = [
            ("the health poll", task_handle.cancel),
            ("the badges", badges_handle.cancel),
        ]
        # Their own clean-up: the pollers, the loads, the stream.
        steps += [(type(view).__name__, view.will_unmount) for view in views.values()]
        try:
            for name, step in steps:
                try:
                    step()
                except Exception as ex:
                    logger.warning(
                        "Could not stop %s: %s",
                        name,
                        str(ex) or type(ex).__name__,
                        exc_info=is_unexpected(ex),
                    )
            try:
                # The session has one client for its whole life; it is closed here.
                await asyncio.wait_for(api_client.aclose(), CLOSE_TIMEOUT)
            except Exception as ex:
                logger.warning(
                    "Could not shut down cleanly: %s",
                    str(ex) or type(ex).__name__,
                    exc_info=is_unexpected(ex),
                )
        finally:
            try:
                await page.window.destroy()
            except Exception as ex:
                # Raised out of the handler it would be reported as a crash of
                # the session. The window is still there: let the X work again.
                closing = False
                logger.warning(
                    "The window was not destroyed: %s", ex, exc_info=is_unexpected(ex)
                )

    page.window.prevent_close = True
    page.window.on_event = on_window_event

    # Views are mounted lazily: creating all of them up front issued an API call
    # per tab and started the pollers before the user opened a single tab. One
    # slot for every tab, of which one is visible; it is empty until the tab is opened.
    slots = [
        ft.Container(expand=True, visible=index == 0) for index in range(len(TABS))
    ]
    slots[0].content = chat_view
    window_body = ft.Row(
        [
            menu,
            ft.Column(
                slots,
                expand=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        ],
        expand=True,
        vertical_alignment=ft.CrossAxisAlignment.STRETCH,
    )

    def ensure_view(index: int) -> ft.Control:
        """The view of a tab, built when it is first asked for and put into its slot."""
        view = views.get(index)
        if view is None:
            build = TABS[index].build
            if build is None:
                # Only the chat has no builder, and it is built at the start.
                return chat_view
            view = build(page, api_client)
            views[index] = view
            slots[index].content = view
            if isinstance(view, ReadTab):
                # What the tab has read is what its badge says.
                view.on_loaded = partial(badge_watch.take, TABS[index].label)
            if isinstance(view, BillsView):
                view.on_pay = pay_bill
        return view

    def reload_tab(index: int) -> None:
        """Read the data of tab ``index`` again, if it has been opened and has any."""
        view, reload = views.get(index), TABS[index].reload
        if view is not None and reload:
            page.run_task(getattr(view, reload))

    def read_again() -> None:
        """After a lost connection: the chat, and the tab that is open now.

        What failed to load while the backend was away stays empty otherwise. The other
        tabs are read when they are opened.
        """
        chat_view.read_again()
        reload_tab(open_index)

    def open_tab(index: int) -> None:
        """Show tab ``index``, chosen in the menu."""
        nonlocal open_index
        if index == open_index:
            return
        left, open_index = open_index, index
        existed = index in views
        ensure_view(index)
        slots[left].visible, slots[index].visible = False, True
        safe_update(page, slots[left], slots[index])
        menu.select(TABS[index].label)
        if existed:
            # A new view loads itself when it is mounted. An existing one is
            # re-read on every visit: memories also appear in the background
            # (the consolidation job proposes candidates after a chat) and so
            # do the bot's decisions, and a file may come from the chat.
            reload_tab(index)
        for polled_index, polled_view in views.items():
            if isinstance(polled_view, (ChatView, FilesView, OracleView)):
                # File statuses and the bot's journal are polled only while their tab is
                # the visible one; the chat learns whether what comes to it is seen.
                polled_view.set_active(polled_index == index)

    def pay_bill(text: str) -> None:
        """ "Платих" of a bill: the chat opens with the message ready to be sent."""
        open_tab(0)
        chat_view.offer_message(text)

    def fit_menu(e: ft.PageResizeEvent) -> None:
        """A narrow window has a menu of icons only (``NARROW_BELOW``)."""
        menu.set_narrow(e.width < NARROW_BELOW)

    page.on_resize = fit_menu

    def on_key(e: ft.KeyboardEvent):
        """The shortcuts of the chat, while its tab is the open one and no dialog is."""
        chat = views.get(0)
        if isinstance(chat, ChatView) and open_index == 0:
            if not has_open_dialog(page):
                chat.handle_key(e)

    page.on_keyboard_event = on_key

    # The banners first and the menu with the open tab last: it takes the rest.
    page.add(offline_banner)
    page.add(insecure_banner)
    page.add(window_body)
    keep_the_window_alive(page)


if __name__ == "__main__":
    # The views send their own, small updates. Left on, Flet would also diff the
    # whole page after every event whose handler sent none - each scroll tick of
    # the chat and each move of the window among them.
    ft.context.disable_auto_update()
    ft.run(main)
