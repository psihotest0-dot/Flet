from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
import threading
import traceback
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft
import httpx
import pytest
import respx
from flet.messaging.protocol import MessageAction
from helpers import menu_of, real_session, select_tab, tab_view

import main as main_module
import views.chat_scroll as chat_scroll_module
from api.client import APIClient
from state.settings import Settings, load_settings, save_settings
from views import theme
from views.bills import BillsView
from views.diary import DiaryView
from views.files import FilesView
from views.maps import MapsView
from views.memory import MemoryView
from views.oracle import OracleView
from views.reminders import RemindersView
from views.settings_dialog import INSECURE_URL_NOTE
from views.system_status import SystemStatusView
from views.user_files import UserFilesView

USER_ID = "123e4567-e89b-12d3-a456-426614174000"


@pytest.fixture
def restore_logger_levels():
    saved = {name: logging.getLogger(name).level for name in main_module.NOISY_LOGGERS}
    yield
    for name, level in saved.items():
        logging.getLogger(name).setLevel(level)


@pytest.fixture
def start_app(monkeypatch, mock_page):
    """Run ``main.main`` against a mock page and return what it mounts last."""
    monkeypatch.setattr(main_module, "setup_logging", lambda: None)

    def start() -> ft.Row:
        main_module.main(mock_page)
        return mock_page.add.call_args.args[0]

    return start


# --------------------------------------------------------------------- logging
@respx.mock
@pytest.mark.asyncio
async def test_health_poll_leaves_no_httpx_info_records(
    caplog, monkeypatch, restore_logger_levels
):
    # Under pytest the root logger already has a handler, so basicConfig would be
    # a no-op anyway; patching it also keeps the real app.log untouched.
    monkeypatch.setattr(main_module, "RotatingFileHandler", MagicMock())
    monkeypatch.setattr(main_module.logging, "basicConfig", MagicMock())
    main_module.setup_logging()
    caplog.set_level(logging.INFO)

    respx.get("http://localhost:8080/healthz").mock(return_value=httpx.Response(200))
    async with APIClient("http://localhost:8080", USER_ID) as client:
        assert await client.check_health() is True

    noisy = [
        record.name
        for record in caplog.records
        if record.name.split(".")[0] in main_module.NOISY_LOGGERS
    ]
    assert noisy == []


@contextlib.contextmanager
def unconfigured_root_logger():
    """The root logger as it is at app start: no handlers at all.

    Entered inside the test body, because pytest puts its own capture handlers on
    the root logger when the test starts - with those in place ``basicConfig`` is
    a no-op and the log file would never be attached.
    """
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    root.handlers = []
    try:
        yield root
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers = saved_handlers
        root.setLevel(saved_level)


@pytest.fixture
def app_log_in_tmp(
    tmp_path, monkeypatch, restore_logger_levels, restore_exception_hooks
):
    monkeypatch.setattr(main_module, "LOG_FILE", tmp_path / "app.log")
    return tmp_path / "app.log"


def test_setup_logging_attaches_app_log_only_once(app_log_in_tmp, monkeypatch):
    # ``main`` runs once per window session; every run used to open app.log again.
    opened = []
    real_handler = main_module.RotatingFileHandler

    def spy(*args, **kwargs):
        handler = real_handler(*args, **kwargs)
        opened.append(handler)
        return handler

    monkeypatch.setattr(main_module, "RotatingFileHandler", spy)

    with unconfigured_root_logger() as root:
        main_module.setup_logging()
        main_module.setup_logging()

        assert len(opened) == 1
        assert root.handlers == opened


def test_app_log_lines_name_the_module_that_wrote_them(app_log_in_tmp):
    with unconfigured_root_logger() as root:
        main_module.setup_logging()

        logging.getLogger("views.chat").info("hello")
        for handler in root.handlers:
            handler.flush()

    assert " - INFO - views.chat - hello" in app_log_in_tmp.read_text(encoding="utf-8")


@pytest.mark.parametrize("stored", [True, False], ids=["stored", "generated"])
def test_main_never_logs_the_full_user_id(caplog, start_app, stored):
    if stored:
        save_settings(Settings(user_id=USER_ID))
    caplog.set_level(logging.INFO)

    start_app()

    user_id = load_settings().user_id
    assert user_id == USER_ID or not stored
    assert user_id not in caplog.text
    assert user_id[:8] in caplog.text


def test_main_does_not_log_a_non_canonical_user_id_in_full(caplog, start_app):
    save_settings(Settings(user_id="legacy-user-identifier"))
    caplog.set_level(logging.INFO)

    start_app()

    assert "legacy-user-identifier" not in caplog.text
    assert "legacy-u" in caplog.text


# ------------------------------------------------------------- settings dialog
@pytest.fixture
def settings_dialog_spy(monkeypatch):
    """Replace the dialog with a spy that records how ``main`` builds it."""
    captured: dict = {}

    class Spy:
        def __init__(self, page, user_id, base_url, on_save, display_name="Ти"):
            captured.update(
                user_id=user_id,
                base_url=base_url,
                on_save=on_save,
                display_name=display_name,
                dialog=self,
            )
            self.opened_with = []

        def open(self, base_url, display_name="Ти"):
            self.opened_with.append((base_url, display_name))

    monkeypatch.setattr(main_module, "SettingsDialog", Spy)
    return captured


def test_saving_settings_keeps_the_identity_and_repoints_the_same_client(
    start_app, settings_dialog_spy
):
    save_settings(
        Settings(
            user_id=USER_ID,
            base_url="http://localhost:8080",
            session_id="session-1",
            chat_sessions=[{"id": "session-1", "name": "Чат 1"}],
        )
    )
    tabs = start_app()
    chat_view = tab_view(tabs, "Чат")
    previous_client = chat_view.api_client
    assert settings_dialog_spy["user_id"] == USER_ID
    assert settings_dialog_spy["base_url"] == "http://localhost:8080"

    settings_dialog_spy["on_save"]("http://127.0.0.1:9000", "Ти")

    saved = load_settings()
    assert saved.base_url == "http://127.0.0.1:9000"
    # Only the address changed: the identity and the open chat are untouched.
    assert saved.user_id == USER_ID
    assert saved.session_id == "session-1"
    assert saved.chat_sessions == [{"id": "session-1", "name": "Чат 1"}]
    # The chat messages and proposal cards hold this very object.
    assert chat_view.api_client is previous_client
    assert previous_client.base_url == "http://127.0.0.1:9000"
    assert previous_client.user_id == USER_ID


@pytest.mark.asyncio
async def test_saving_the_address_keeps_a_chat_opened_after_the_start(
    start_app, settings_dialog_spy
):
    save_settings(
        Settings(
            user_id=USER_ID,
            session_id="session-1",
            chat_sessions=[{"id": "session-1", "name": "Чат 1"}],
        )
    )
    tabs = start_app()
    chat_view = tab_view(tabs, "Чат")
    await chat_view.on_new_chat_click(None)
    opened = chat_view.session_id

    settings_dialog_spy["on_save"]("http://127.0.0.1:9000", "Ти")

    # The chat saved its new session in the settings main works on; saving the
    # address must not take it back to the one the app started with.
    saved = load_settings()
    assert saved.base_url == "http://127.0.0.1:9000"
    assert saved.session_id == opened
    assert [chat["id"] for chat in saved.chat_sessions] == ["session-1", opened]
    assert saved.user_id == USER_ID


def test_a_new_address_reads_the_chat_and_the_open_tab_again(
    start_app, settings_dialog_spy, mock_page
):
    tabs = start_app()
    chat_view = tab_view(tabs, "Чат")
    chat_view.add_message("user", "from the old backend", notify=False)
    mock_page.run_task.reset_mock()

    settings_dialog_spy["on_save"]("http://localhost:8080", "Ти")
    assert mock_page.run_task.call_count == 0, "the same address"

    settings_dialog_spy["on_save"]("http://127.0.0.1:9000", "Ти")
    mock_page.run_task.assert_any_call(chat_view.load_history)


def test_a_backend_reached_over_plain_http_is_noted_in_the_log(start_app, caplog):
    save_settings(Settings(user_id=USER_ID, base_url="http://192.168.1.20:8080"))

    with caplog.at_level(logging.WARNING, logger="main"):
        start_app()

    assert "reached over plain http" in caplog.text
    assert "192.168.1.20" in caplog.text


def test_a_local_backend_is_not_noted(start_app, caplog):
    save_settings(Settings(user_id=USER_ID, base_url="http://127.0.0.1:8080"))

    with caplog.at_level(logging.WARNING, logger="main"):
        start_app()

    assert "plain http" not in caplog.text


def test_main_and_the_chat_work_on_the_same_settings(start_app):
    save_settings(Settings(user_id=USER_ID))

    tabs = start_app()

    chat_view = tab_view(tabs, "Чат")
    # The first chat the view made is already in what main holds.
    assert chat_view.settings.user_id == USER_ID
    assert chat_view.settings.session_id == chat_view.session_id
    assert [chat["id"] for chat in chat_view.settings.chat_sessions] == [
        chat_view.session_id
    ]


def test_a_failed_save_leaves_the_address_and_the_name_as_they_were(
    start_app, settings_dialog_spy, monkeypatch
):
    save_settings(
        Settings(user_id=USER_ID, base_url="http://localhost:8080", display_name="Иван")
    )
    tabs = start_app()
    chat_view = tab_view(tabs, "Чат")
    monkeypatch.setattr(main_module, "save_settings", lambda _settings: False)

    with patch.object(main_module, "show_snackbar") as snackbar:
        settings_dialog_spy["on_save"]("http://127.0.0.1:9000", "Мария")

    snackbar.assert_called_once()
    assert "Грешка при" in snackbar.call_args.args[1]
    # What the app holds is what is on the disk, and the client still goes to
    # the old address.
    assert chat_view.settings.base_url == "http://localhost:8080"
    assert chat_view.settings.display_name == "Иван"
    assert chat_view.api_client.base_url == "http://localhost:8080"
    assert chat_view.display_name == "Иван"
    assert load_settings().base_url == "http://localhost:8080"


@pytest.mark.parametrize(
    "new_url",
    ["http://127.0.0.1:9000", "http://localhost:8080"],
    ids=["changed", "same"],
)
def test_saving_settings_never_closes_the_client(
    start_app, settings_dialog_spy, mock_page, new_url
):
    # "Запази" is also pressed with nothing changed (the dialog was opened only to
    # copy the user_id). Closing the client cut off the answer being streamed.
    save_settings(Settings(user_id=USER_ID, base_url="http://localhost:8080"))
    tabs = start_app()
    client = tab_view(tabs, "Чат").api_client
    mock_page.run_task.reset_mock()

    settings_dialog_spy["on_save"](new_url, "Ти")

    # A new address reads the chat again; the client is not closed by any task.
    started = [call.args[0] for call in mock_page.run_task.call_args_list]
    assert client.aclose not in started
    assert bool(started) is (new_url != "http://localhost:8080")
    assert client.client.is_closed is False
    assert client.base_url == new_url


@respx.mock
@pytest.mark.asyncio
async def test_a_client_held_from_before_the_save_reaches_the_new_address(
    start_app, settings_dialog_spy
):
    save_settings(Settings(user_id=USER_ID, base_url="http://localhost:8080"))
    tabs = start_app()
    # What a proposal card or a chat message got when it was drawn.
    held = tab_view(tabs, "Чат").api_client
    old = respx.post("http://localhost:8080/proposals/7/approve")
    new = respx.post("http://127.0.0.1:9000/proposals/7/approve").mock(
        return_value=httpx.Response(200, json={"id": 7, "status": "approved"})
    )

    settings_dialog_spy["on_save"]("http://127.0.0.1:9000", "Ти")
    await held.approve_proposal(7)

    assert new.called
    assert not old.called


@pytest.mark.asyncio
async def test_stop_still_reaches_the_answer_being_streamed_after_a_save(
    start_app, settings_dialog_spy
):
    tabs = start_app()
    chat_view = tab_view(tabs, "Чат")
    # The view reads the answer in a task of its own and keeps it.
    answer = asyncio.get_running_loop().create_task(asyncio.sleep(10))
    chat_view._stream_task = answer

    settings_dialog_spy["on_save"]("http://127.0.0.1:9000", "Ти")
    await chat_view.stop_generation_click(None)

    with pytest.raises(asyncio.CancelledError):
        await answer


def test_dialog_is_built_with_the_saved_chat_name_and_reopens_with_it(
    start_app, settings_dialog_spy, mock_page
):
    save_settings(Settings(user_id=USER_ID, display_name="Иван"))
    start_app()
    assert settings_dialog_spy["display_name"] == "Иван"

    app = mock_page.add.call_args.args[0]
    select_tab(app, "Настройки")
    settings_dialog_spy["on_save"]("http://localhost:8080", "Мария")
    select_tab(app, "Настройки")

    assert settings_dialog_spy["dialog"].opened_with == [
        ("http://localhost:8080", "Иван"),
        ("http://localhost:8080", "Мария"),
    ]


def test_saving_a_chat_name_persists_it_and_relabels_the_open_chat(
    start_app, settings_dialog_spy
):
    save_settings(
        Settings(
            user_id=USER_ID,
            session_id="session-1",
            chat_sessions=[{"id": "session-1", "name": "Чат 1"}],
        )
    )
    tabs = start_app()
    chat_view = tab_view(tabs, "Чат")
    mine = chat_view.add_message("user", "здравей", notify=False)
    answer = chat_view.add_message("assistant", "здрасти", notify=False)
    assert mine.sender_label.value == "Ти"

    settings_dialog_spy["on_save"]("http://localhost:8080", "Иван")

    saved = load_settings()
    assert saved.display_name == "Иван"
    # The identity and the open chat are untouched by a rename.
    assert saved.user_id == USER_ID
    assert saved.session_id == "session-1"
    # The messages already on screen and the next ones carry the new name; the
    # assistant keeps its own.
    assert mine.sender_label.value == "Иван"
    assert (
        chat_view.add_message("user", "пак", notify=False).sender_label.value == "Иван"
    )
    assert answer.sender_label.value == "Лили"


def window_event(event_type: ft.WindowEventType) -> SimpleNamespace:
    return SimpleNamespace(type=event_type)


def test_the_window_waits_for_the_app_before_it_closes(start_app, mock_page):
    # Without prevent_close the window is gone before the close event is handled,
    # and nothing the session runs is stopped (P17).
    start_app()

    assert mock_page.window.prevent_close is True
    assert mock_page.window.on_event is not None


@pytest.mark.asyncio
async def test_closing_the_window_stops_the_health_poll_and_closes_the_client(
    start_app, mock_page, caplog
):
    tabs = start_app()
    client = tab_view(tabs, "Чат").api_client
    health_task = mock_page.run_task.return_value
    caplog.set_level(logging.INFO, logger="main")

    # What Flet sends when the X of the window is pressed.
    await mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE))

    # Two tasks run for the whole session: the health poll and the badges.
    assert health_task.cancel.call_count == 2
    assert client.client.is_closed is True
    mock_page.window.destroy.assert_awaited_once()
    assert "The window was closed" in caplog.text


def test_the_window_starts_as_it_was_left(start_app, mock_page):
    save_settings(
        Settings(
            user_id=USER_ID, window_width=900, window_height=640, window_maximized=True
        )
    )

    start_app()

    window = mock_page.window
    assert (window.width, window.height, window.maximized) == (900, 640, True)
    assert (window.min_width, window.min_height) == (720, 520)


@pytest.mark.asyncio
async def test_the_size_the_user_gives_the_window_is_kept(start_app, mock_page):
    start_app()
    window = mock_page.window
    resized = window_event(ft.WindowEventType.RESIZED)

    def kept():
        settings = load_settings()
        return (
            settings.window_width,
            settings.window_height,
            settings.window_maximized,
        )

    window.minimized, window.maximized = False, False
    window.width, window.height = 950.6, 700.2
    await window.on_event(resized)
    assert kept() == (951, 700, False)

    # The sizes of a maximised and of a minimised window are nobody's choice.
    window.maximized, window.width, window.height = True, 2574.7, 1454.7
    await window.on_event(resized)
    assert kept() == (951, 700, True)
    window.minimized, window.maximized = True, False
    window.width, window.height = 158, 26
    await window.on_event(resized)
    assert kept() == (951, 700, True)


@pytest.mark.asyncio
async def test_a_window_that_was_not_changed_writes_nothing(start_app, mock_page):
    start_app()
    window = mock_page.window
    window.minimized, window.maximized = False, False
    window.width, window.height = 1100.0, 800.0

    with patch.object(main_module, "save_settings") as save:
        await window.on_event(window_event(ft.WindowEventType.RESIZED))

    save.assert_not_called()


def test_the_pay_button_of_a_bill_opens_the_chat_with_the_message(start_app):
    tabs = start_app()
    select_tab(tabs, "Сметки")

    tab_view(tabs, "Сметки").on_pay("платих сметка № 1 (ЕВН)")

    assert menu_of(tabs).open_label == "Чат"
    chat = tab_view(tabs, "Чат")
    assert chat.input_field.value == "платих сметка № 1 (ЕВН)"


@pytest.mark.asyncio
async def test_closing_the_window_after_a_save_closes_the_one_client(
    start_app, settings_dialog_spy, mock_page
):
    tabs = start_app()
    client = tab_view(tabs, "Чат").api_client
    settings_dialog_spy["on_save"]("http://127.0.0.1:9000", "Ти")

    await mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE))

    assert client.client.is_closed is True
    mock_page.window.destroy.assert_awaited_once()


@pytest.mark.asyncio
async def test_closing_the_window_stops_what_the_open_tabs_run(start_app, mock_page):
    tabs = start_app()
    select_tab(tabs, "Файлове")
    select_tab(tabs, "Бот")
    files_view, bot_view = tab_view(tabs, "Файлове"), tab_view(tabs, "Бот")
    assert bot_view._polling is True

    await mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE))

    assert (files_view._polling, files_view._active) == (False, False)
    assert (bot_view._polling, bot_view._active) == (False, False)
    assert bot_view._poll_task is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "event_type",
    [
        ft.WindowEventType.RESIZED,
        ft.WindowEventType.MOVED,
        ft.WindowEventType.FOCUS,
        ft.WindowEventType.BLUR,
        ft.WindowEventType.MINIMIZE,
    ],
    ids=lambda event_type: event_type.name.lower(),
)
async def test_other_window_events_close_nothing(start_app, mock_page, event_type):
    tabs = start_app()
    client = tab_view(tabs, "Чат").api_client
    health_task = mock_page.run_task.return_value

    await mock_page.window.on_event(window_event(event_type))

    health_task.cancel.assert_not_called()
    assert client.client.is_closed is False
    mock_page.window.destroy.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failed_clean_up_still_lets_the_window_go(
    start_app, mock_page, monkeypatch, caplog
):
    # prevent_close holds the window until destroy(): if the clean-up raised
    # before it, the X button would do nothing and the app could only be killed.
    tabs = start_app()
    client = tab_view(tabs, "Чат").api_client

    async def broken_close():
        raise RuntimeError("the pool is broken")

    monkeypatch.setattr(client, "aclose", broken_close)

    await mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE))

    mock_page.window.destroy.assert_awaited_once()
    assert "Could not shut down cleanly: the pool is broken" in caplog.text


@pytest.mark.asyncio
async def test_a_view_whose_clean_up_raises_stops_neither_the_others_nor_the_client(
    start_app, mock_page, monkeypatch, caplog
):
    tabs = start_app()
    select_tab(tabs, "Файлове")
    select_tab(tabs, "Бот")
    files_view, bot_view = tab_view(tabs, "Файлове"), tab_view(tabs, "Бот")
    client = tab_view(tabs, "Чат").api_client

    def broken_unmount():
        raise RuntimeError("the poller is gone")

    # The files tab comes before the bot tab in the views, so its failure is
    # the one that used to skip the rest.
    monkeypatch.setattr(files_view, "will_unmount", broken_unmount)

    await mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE))

    assert "Could not stop FilesView: the poller is gone" in caplog.text
    assert (bot_view._polling, bot_view._active) == (False, False)
    assert client.client.is_closed is True
    mock_page.window.destroy.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_clean_up_that_hangs_does_not_hold_the_window(
    start_app, mock_page, monkeypatch, caplog
):
    tabs = start_app()
    client = tab_view(tabs, "Чат").api_client
    monkeypatch.setattr(main_module, "CLOSE_TIMEOUT", 0.01)

    async def never_returns():
        await asyncio.sleep(3600)

    monkeypatch.setattr(client, "aclose", never_returns)

    await asyncio.wait_for(
        mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE)), timeout=5
    )

    mock_page.window.destroy.assert_awaited_once()
    assert "Could not shut down cleanly: TimeoutError" in caplog.text


@pytest.mark.asyncio
async def test_a_second_press_of_the_x_is_not_served_twice(
    start_app, mock_page, monkeypatch
):
    tabs = start_app()
    client = tab_view(tabs, "Чат").api_client
    health_task = mock_page.run_task.return_value
    closes = []
    release = asyncio.Event()

    async def slow_close():
        closes.append(1)
        await release.wait()

    monkeypatch.setattr(client, "aclose", slow_close)

    first = asyncio.ensure_future(
        mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE))
    )
    await asyncio.sleep(0)
    # The X again, while the first press is still closing the client.
    await mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE))
    release.set()
    await first

    assert closes == [1]
    # The health poll and the badges, each once.
    assert health_task.cancel.call_count == 2
    mock_page.window.destroy.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_window_that_was_not_destroyed_can_be_closed_again(
    start_app, mock_page, caplog
):
    # destroy() waits for the client's answer; raised out of the handler its
    # failure would be reported as a crash of the session.
    start_app()
    mock_page.window.destroy.side_effect = [RuntimeError("no answer"), None]

    await mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE))
    assert "The window was not destroyed: no answer" in caplog.text

    await mock_page.window.on_event(window_event(ft.WindowEventType.CLOSE))
    assert mock_page.window.destroy.await_count == 2


# ------------------------------------------------------------- the power button
@pytest.fixture
def power_spy(monkeypatch, tmp_path):
    """The power button without a real script, question or process."""
    import views.power as power_module

    script = tmp_path / "stop-lili.ps1"
    script.write_text("# stop", encoding="utf-8")
    spy = {"answer": True, "asked": [], "started": [], "snacks": [], "script": script}

    async def fake_confirm(page, title, message, confirm_text="", **kw):
        spy["asked"].append((title, message, confirm_text))
        return spy["answer"]

    monkeypatch.setattr(power_module, "stop_script_path", lambda: spy["script"])
    monkeypatch.setattr(
        power_module, "start_stop_script", lambda path: spy["started"].append(path)
    )
    monkeypatch.setattr(main_module, "confirm_dialog", fake_confirm)
    monkeypatch.setattr(
        main_module, "show_snackbar", lambda page, text: spy["snacks"].append(text)
    )
    return spy


def power_button(mock_page):
    return next(
        b for b in mock_page.appbar.actions if b.icon == ft.Icons.POWER_SETTINGS_NEW
    )


def test_the_power_button_stands_last(start_app, mock_page):
    start_app()
    icons = [b.icon for b in mock_page.appbar.actions]
    assert icons == [ft.Icons.LIGHT_MODE, ft.Icons.POWER_SETTINGS_NEW]


@pytest.mark.asyncio
async def test_power_off_asks_starts_the_script_and_closes_the_window(
    start_app, mock_page, power_spy
):
    tabs = start_app()
    client = tab_view(tabs, "Чат").api_client

    await power_button(mock_page).on_click(None)

    assert [a[2] for a in power_spy["asked"]] == ["Изключи"]
    assert power_spy["started"] == [power_spy["script"]]
    mock_page.window.destroy.assert_awaited_once()
    assert client.client.is_closed is True


@pytest.mark.asyncio
async def test_power_off_cancelled_closes_nothing(start_app, mock_page, power_spy):
    start_app()
    power_spy["answer"] = False

    await power_button(mock_page).on_click(None)

    assert power_spy["started"] == []
    mock_page.window.destroy.assert_not_awaited()


@pytest.mark.asyncio
async def test_power_off_without_the_script_says_so_and_closes_nothing(
    start_app, mock_page, power_spy, tmp_path
):
    start_app()
    power_spy["script"] = tmp_path / "missing" / "stop-lili.ps1"

    await power_button(mock_page).on_click(None)

    assert power_spy["asked"] == []
    assert power_spy["started"] == []
    assert "Не намирам" in power_spy["snacks"][0]
    mock_page.window.destroy.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_script_that_does_not_start_leaves_the_window_open(
    start_app, mock_page, power_spy, monkeypatch
):
    import views.power as power_module

    def fail(path):
        raise OSError("no powershell")

    monkeypatch.setattr(power_module, "start_stop_script", fail)
    start_app()

    await power_button(mock_page).on_click(None)

    assert power_spy["snacks"] == [power_module.START_FAILED_TEXT]
    mock_page.window.destroy.assert_not_awaited()


def test_cancelled_tasks_need_no_wrapper_any_more():
    # Flet 0.24 raised from the done-callback of a cancelled task, and main.py
    # wrapped page.run_task to swallow it. Flet 1.x returns early for a cancelled
    # future; the wrapper is gone and must not come back unnoticed.
    assert not hasattr(main_module, "SafeTaskWrapper")
    assert not hasattr(main_module, "wrap_run_task")


@respx.mock
@pytest.mark.asyncio
async def test_connection_indicator_follows_the_saved_base_url(
    start_app, settings_dialog_spy, mock_page
):
    save_settings(Settings(user_id=USER_ID, base_url="http://localhost:8080"))
    start_app()
    # run_task(run_health_checks, probe, on_change) - the app's first task.
    probe = mock_page.run_task.call_args_list[0].args[1]

    settings_dialog_spy["on_save"]("http://127.0.0.1:9000")

    # The old client is closed after a save; the indicator must probe the new one.
    respx.get("http://127.0.0.1:9000/healthz").mock(return_value=httpx.Response(200))
    assert await probe() is True


# ------------------------------------------------------------------ memory tab
def test_switching_chats_does_not_reload_the_memories(start_app, mock_page):
    # Memories belong to the user, not to a chat. Reloading goes through
    # page.run_task(memory_view.load_memories), so no task means no request.
    tabs = start_app()
    select_tab(tabs, "Памет")
    chat_view = tab_view(tabs, "Чат")
    mock_page.run_task.reset_mock()

    chat_view.on_session_changed("another-session")

    mock_page.run_task.assert_not_called()


def test_switching_chats_logs_only_the_start_of_the_session_id(caplog, start_app):
    session_id = "77777777-8888-9999-aaaa-bbbbbbbbbbbb"
    tabs = start_app()
    caplog.set_level(logging.INFO, logger="main")

    tab_view(tabs, "Чат").on_session_changed(session_id)

    # AGENTS.md rule 7: the full session_id is the key to the conversation.
    assert "Active chat session changed to 77777777" in caplog.text
    assert session_id not in caplog.text


def test_memory_tab_reloads_each_time_it_is_opened_again(start_app, mock_page):
    tabs = start_app()
    mock_page.run_task.reset_mock()

    select_tab(tabs, "Памет")
    memory_view = tab_view(tabs, "Памет")
    # The first visit builds the view, which loads itself when it is mounted.
    mock_page.run_task.assert_not_called()

    select_tab(tabs, "Чат")
    # The chat tab, opened again, goes back to the end of its conversation.
    mock_page.run_task.reset_mock()
    select_tab(tabs, "Памет")
    # The proposals and the rules with it: Lili may have made a new one in the chat.
    mock_page.run_task.assert_called_once_with(memory_view.refresh)
    assert tab_view(tabs, "Памет") is memory_view


@pytest.mark.parametrize(
    ("label", "view_class", "reload"),
    [
        ("Памет", MemoryView, "refresh"),
        ("Файлове", FilesView, "initial_load"),
        ("Карти", MapsView, "refresh"),
        ("Бот", OracleView, "refresh"),
        ("Файлове на Лили", UserFilesView, "refresh"),
        ("Дневникът на Лили", DiaryView, "refresh"),
        ("Сметки", BillsView, "refresh"),
        ("Напомняния", RemindersView, "refresh"),
        ("Състояние", SystemStatusView, "refresh"),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_each_tab_has_its_label_its_view_and_its_reload(
    start_app, mock_page, label, view_class, reload
):
    # Label, view and reload were three tables by index: a tab moved in one of
    # them silently reloaded another tab's view, or none.
    tabs = start_app()
    select_tab(tabs, label)
    view = tab_view(tabs, label)
    assert isinstance(view, view_class)

    select_tab(tabs, "Чат")
    mock_page.run_task.reset_mock()
    select_tab(tabs, label)
    # The pollers of the files and the bot tabs also start through run_task.
    reloads = [
        call.args[0].__name__
        for call in mock_page.run_task.call_args_list
        if getattr(call.args[0], "__self__", None) is view
        and call.args[0].__name__ in ("initial_load", "refresh")
    ]
    assert reloads == [reload]
    assert tab_view(tabs, label) is view


def test_the_chat_knows_whether_its_tab_is_the_open_one(
    start_app,
):
    tabs = start_app()
    chat = tab_view(tabs, "Чат")
    assert chat._tab_active is True, "the chat tab is the one that opens first"

    select_tab(tabs, "Памет")
    assert chat._tab_active is False

    select_tab(tabs, "Чат")
    assert chat._tab_active is True


def test_new_messages_in_the_chats_are_a_badge_of_the_menu(start_app):
    tabs = start_app()
    chat = tab_view(tabs, "Чат")

    chat.on_unread(2)
    badge = menu_of(tabs).badges["Чат"]
    assert (badge.count, badge.hint, badge.urgent) == (2, "нови съобщения: 2", False)

    chat.on_unread(0)
    assert "Чат" not in menu_of(tabs).badges


def test_a_message_of_lili_blinks_the_taskbar_and_reads_the_badges(
    start_app, monkeypatch
):
    blinked, asked = [], []
    monkeypatch.setattr(main_module.attention, "flash_taskbar", blinked.append)
    monkeypatch.setattr(main_module.BadgeWatch, "ask", lambda self: asked.append(self))
    chat = tab_view(start_app(), "Чат")

    chat.on_message()

    assert blinked == ["AI Agent Client"]
    assert len(asked) == 1


def test_returning_to_the_chat_tab_stops_the_pollers_of_the_other_tabs(
    start_app, monkeypatch
):
    calls: list[tuple[str, bool]] = []
    for view_class in (FilesView, OracleView):
        monkeypatch.setattr(
            view_class,
            "set_active",
            lambda self, active: calls.append((type(self).__name__, active)),
        )
    tabs = start_app()
    select_tab(tabs, "Файлове")
    select_tab(tabs, "Бот")
    assert calls[-2:] == [("FilesView", False), ("OracleView", True)]
    calls.clear()

    # The chat view is built at once and is not made by a factory; the pollers
    # must stop all the same, or they would keep asking the backend in the background.
    select_tab(tabs, "Чат")

    assert sorted(calls) == [("FilesView", False), ("OracleView", False)]


@pytest.fixture
def restore_exception_hooks():
    saved = (sys.excepthook, threading.excepthook)
    yield
    sys.excepthook, threading.excepthook = saved


def test_unhandled_exceptions_of_the_main_thread_reach_the_log(
    caplog, restore_exception_hooks
):
    main_module.install_exception_hooks()

    try:
        raise RuntimeError("start-up broke")
    except RuntimeError:
        with caplog.at_level(logging.CRITICAL):
            sys.excepthook(*sys.exc_info())

    record = next(r for r in caplog.records if r.getMessage() == "Unhandled exception")
    assert record.levelno == logging.CRITICAL
    assert "start-up broke" in "".join(traceback.format_exception(*record.exc_info))


def test_unhandled_exceptions_of_other_threads_reach_the_log(
    caplog, restore_exception_hooks
):
    main_module.install_exception_hooks()

    def boom():
        raise ValueError("worker thread broke")

    with caplog.at_level(logging.CRITICAL):
        worker = threading.Thread(target=boom)
        worker.start()
        worker.join()

    assert any(
        r.getMessage() == "Unhandled exception"
        and "worker thread broke" in str(r.exc_info[1])
        for r in caplog.records
    )


def test_ctrl_c_is_left_to_the_default_hook(
    caplog, restore_exception_hooks, monkeypatch
):
    called = []
    monkeypatch.setattr(sys, "__excepthook__", lambda *a: called.append(a[0]))
    main_module.install_exception_hooks()

    with caplog.at_level(logging.CRITICAL):
        sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)

    assert called == [KeyboardInterrupt]
    assert not caplog.records


# ------------------------------------------------- a handler that raises
def real_session_with_a_broken_button():
    """A real Flet session and page (no client), with a button whose handler raises."""
    session, connection = real_session()

    def broken(e):
        raise ValueError("a bug in a handler")

    button = ft.Button("x", on_click=broken)
    session.page.add(button)
    assert MessageAction.PATCH_CONTROL in connection.actions(), (
        "the button reached the client"
    )
    connection.sent.clear()
    return session, connection, button


@pytest.mark.asyncio
async def test_flet_alone_ends_the_session_when_a_handler_raises():
    # The behaviour keep_the_window_alive exists for. If this fails, Flet has
    # changed how it reports the error and the guard has to be looked at again.
    session, connection, button = real_session_with_a_broken_button()

    await session.dispatch_event(button._i, "click", None)

    assert MessageAction.SESSION_CRASHED in connection.actions()


@pytest.mark.asyncio
async def test_a_handler_that_raises_gets_a_message_and_the_window_stays(caplog):
    session, connection, button = real_session_with_a_broken_button()
    main_module.keep_the_window_alive(session.page)

    await session.dispatch_event(button._i, "click", None)

    assert MessageAction.SESSION_CRASHED not in connection.actions()
    # The snackbar went to the client instead ...
    shown = [d for d in session.page._dialogs.controls if isinstance(d, ft.SnackBar)]
    assert [bar.content.value for bar in shown] == [main_module.UNEXPECTED_ERROR_TEXT]
    assert MessageAction.PATCH_CONTROL in connection.actions()
    # ... and the traceback is in the log, written by Flet itself.
    assert "Unhandled error in 'on_click' handler" in caplog.text
    assert "a bug in a handler" in caplog.text


@pytest.mark.asyncio
async def test_the_window_survives_even_if_the_message_cannot_be_shown(monkeypatch):
    session, connection, button = real_session_with_a_broken_button()
    main_module.keep_the_window_alive(session.page)

    def no_snackbar(page, message, success=False):
        raise RuntimeError("the connection is gone")

    monkeypatch.setattr(main_module, "show_snackbar", no_snackbar)

    await session.dispatch_event(button._i, "click", None)

    assert MessageAction.SESSION_CRASHED not in connection.actions()


def test_the_app_installs_the_guard_once_the_window_is_built(start_app, mock_page):
    start_app()

    # mock_page.session is a mock; the app replaced its ``error`` with a function.
    assert callable(mock_page.session.error)
    assert not isinstance(mock_page.session.error, MagicMock)


# ----------------------------------------------------------------------- theme
def toggle_button(mock_page):
    """The button that goes to the other theme."""
    return mock_page.appbar.actions[0]


def open_colors(mock_page) -> ft.AlertDialog:
    """Open the dialog "Цветове" from the menu; as it was shown."""
    select_tab(mock_page.add.call_args.args[0], "Цветове")
    return mock_page.show_dialog.call_args.args[0]


def dot(dialog: ft.AlertDialog, row: str, color: str) -> ft.Container:
    """The dot ``color`` in the row called ``row``."""
    rows = dialog.content.controls[0].controls
    dots = {r.controls[0].controls[0].value: r.controls[1].controls for r in rows}
    return next(d for d in dots[row] if d.tooltip == color)


@pytest.mark.parametrize(
    ("stored", "mode"),
    [
        ("light", ft.ThemeMode.LIGHT),
        ("dark", ft.ThemeMode.DARK),
        (None, ft.ThemeMode.DARK),
    ],
    ids=["light", "dark", "never-chosen"],
)
def test_the_window_starts_in_the_theme_that_was_saved(
    start_app, mock_page, stored, mode
):
    settings = Settings(user_id=USER_ID)
    if stored:
        settings.theme = stored
    save_settings(settings)

    start_app()

    assert mock_page.theme_mode == mode
    assert mock_page.theme == theme.light_theme()
    assert mock_page.dark_theme == theme.dark_theme()


@pytest.mark.parametrize(
    ("stored", "icon", "tooltip"),
    [
        ("dark", ft.Icons.LIGHT_MODE, "Светла тема"),
        ("light", ft.Icons.DARK_MODE, "Тъмна тема"),
    ],
)
def test_the_button_offers_the_theme_the_window_is_not_in(
    start_app, mock_page, stored, icon, tooltip
):
    save_settings(Settings(user_id=USER_ID, theme=stored))

    start_app()

    assert (toggle_button(mock_page).icon, toggle_button(mock_page).tooltip) == (
        icon,
        tooltip,
    )


def test_the_button_changes_the_theme_and_keeps_the_choice(start_app, mock_page):
    save_settings(Settings(user_id=USER_ID, session_id="s-1"))
    start_app()
    button = toggle_button(mock_page)

    button.on_click(None)

    assert mock_page.theme_mode == ft.ThemeMode.LIGHT
    assert load_settings().theme == "light"
    assert (button.icon, button.tooltip) == (ft.Icons.DARK_MODE, "Тъмна тема")
    # Only the theme changed: the identity is where it was.
    assert load_settings().user_id == USER_ID
    assert load_settings().session_id == "s-1"

    button.on_click(None)

    assert mock_page.theme_mode == ft.ThemeMode.DARK
    assert load_settings().theme == "dark"
    assert (button.icon, button.tooltip) == (ft.Icons.LIGHT_MODE, "Светла тема")


def test_a_theme_that_could_not_be_saved_is_not_switched_to(
    start_app, mock_page, monkeypatch
):
    save_settings(Settings(user_id=USER_ID))
    tabs = start_app()
    monkeypatch.setattr(main_module, "save_settings", lambda _settings: False)

    with patch.object(main_module, "show_snackbar") as snackbar:
        toggle_button(mock_page).on_click(None)

    snackbar.assert_called_once()
    assert "Грешка при" in snackbar.call_args.args[1]
    assert mock_page.theme_mode == ft.ThemeMode.DARK
    assert tab_view(tabs, "Чат").settings.theme == "dark"
    assert toggle_button(mock_page).icon == ft.Icons.LIGHT_MODE


def test_the_log_names_the_theme_that_was_not_saved(
    start_app, mock_page, monkeypatch, caplog
):
    save_settings(Settings(user_id=USER_ID))
    start_app()
    monkeypatch.setattr(main_module, "save_settings", lambda _settings: False)

    with patch.object(main_module, "show_snackbar"), caplog.at_level(logging.ERROR):
        toggle_button(mock_page).on_click(None)

    # The light one was asked for; restore() has put the dark one back.
    assert "The look was not saved: theme=light." in caplog.text


def test_the_code_blocks_of_the_chat_follow_a_change_of_theme(start_app, mock_page):
    save_settings(Settings(user_id=USER_ID))
    chat = tab_view(start_app(), "Чат")
    old = chat.add_message("assistant", "```py\nx = 1\n```", notify=False)
    assert old.md.code_theme == ft.MarkdownCodeTheme.ATOM_ONE_DARK

    toggle_button(mock_page).on_click(None)
    new = chat.add_message("assistant", "```py\ny = 2\n```", notify=False)

    # The message that was there and the one that came after.
    assert old.md.code_theme == ft.MarkdownCodeTheme.ATOM_ONE_LIGHT
    assert new.md.code_theme == ft.MarkdownCodeTheme.ATOM_ONE_LIGHT

    toggle_button(mock_page).on_click(None)

    assert old.md.code_theme == ft.MarkdownCodeTheme.ATOM_ONE_DARK


def test_the_window_starts_in_the_colours_that_were_saved(start_app, mock_page):
    look = Settings(user_id=USER_ID, theme="light", color="teal", lili_color="gold")
    save_settings(look)

    start_app()

    assert mock_page.theme == theme.light_theme(look)
    assert mock_page.dark_theme == theme.dark_theme(look)


def test_a_chosen_colour_is_put_on_the_window_and_kept(start_app, mock_page):
    save_settings(Settings(user_id=USER_ID, session_id="s-1", theme="light"))
    start_app()
    dialog = open_colors(mock_page)

    dot(dialog, "Основен цвят", "Лилаво").on_click(None)
    dot(dialog, "Лили", "Златисто").on_click(None)

    look = Settings(theme="light", color="purple", lili_color="gold")
    assert mock_page.theme == theme.light_theme(look)
    assert mock_page.dark_theme == theme.dark_theme(look)
    assert mock_page.theme_mode == ft.ThemeMode.LIGHT
    mock_page.update.assert_called()
    stored = load_settings()
    assert (stored.color, stored.lili_color) == ("purple", "gold")
    # Only the colours changed: the identity is where it was.
    assert (stored.user_id, stored.session_id) == (USER_ID, "s-1")

    toggle_button(mock_page).on_click(None)

    # The sun and the moon keep the colours.
    assert mock_page.dark_theme == theme.dark_theme(look)
    assert load_settings().color == "purple"


def test_a_colour_that_could_not_be_saved_is_not_switched_to(
    start_app, mock_page, monkeypatch, caplog
):
    save_settings(Settings(user_id=USER_ID))
    tabs = start_app()
    dialog = open_colors(mock_page)
    monkeypatch.setattr(main_module, "save_settings", lambda _settings: False)

    with (
        patch.object(main_module, "show_snackbar") as snackbar,
        caplog.at_level(logging.ERROR),
    ):
        dot(dialog, "Табове", "Зелено").on_click(None)

    snackbar.assert_called_once()
    assert mock_page.dark_theme == theme.dark_theme()
    assert tab_view(tabs, "Чат").settings.tabs_color == "main"
    assert "The look was not saved: tabs_color=green." in caplog.text


def test_the_open_tab_is_drawn_in_the_colour_of_the_tabs(start_app):
    line = menu_of(start_app()).lines["Чат"]

    assert line.icon.color == line.text.color == theme.TAB


# ------------------------------------------------------------------ connection
def connection_parts(mock_page):
    """``(status pill, offline banner, the callback of the health poll)``."""
    pill = mock_page.appbar.title.controls[1]
    banner = mock_page.add.call_args_list[0].args[0]
    # run_task(run_health_checks, probe, on_change) - the app's first task.
    on_change = mock_page.run_task.call_args_list[0].args[2]
    return pill, banner, on_change


def pill_texts(pill):
    icon, label = pill.content.controls
    return label.value, icon.color, label.color


def test_the_banners_go_over_the_tabs(start_app, mock_page):
    tabs = start_app()

    _pill, banner, _on_change = connection_parts(mock_page)

    # The tabs are added last: they take what the banners leave.
    assert [call.args[0] for call in mock_page.add.call_args_list] == [
        banner,
        insecure_banner(mock_page),
        tabs,
    ]


# ------------------------------------------------------- plain http, in the window
def insecure_banner(mock_page) -> ft.Container:
    return mock_page.add.call_args_list[1].args[0]


def test_a_backend_reached_over_plain_http_is_shown_in_the_window(start_app, mock_page):
    # A line in app.log alone was never seen.
    save_settings(Settings(user_id=USER_ID, base_url="http://192.168.1.20:8080"))
    start_app()

    banner = insecure_banner(mock_page)
    assert banner.visible is True
    _icon, text, _button = banner.content.controls
    assert text.value == INSECURE_URL_NOTE


def test_a_local_backend_shows_no_plain_http_banner(start_app, mock_page):
    save_settings(Settings(user_id=USER_ID, base_url="http://127.0.0.1:8080"))
    start_app()

    assert insecure_banner(mock_page).visible is False


def test_the_plain_http_banner_follows_the_saved_address(
    start_app, mock_page, settings_dialog_spy
):
    save_settings(Settings(user_id=USER_ID, base_url="http://127.0.0.1:8080"))
    start_app()
    banner = insecure_banner(mock_page)

    settings_dialog_spy["on_save"]("http://192.168.1.20:8080")
    assert banner.visible is True

    settings_dialog_spy["on_save"]("https://192.168.1.20:8443")
    assert banner.visible is False


def test_until_the_first_answer_the_indicator_only_says_it_is_checking(
    start_app, mock_page
):
    start_app()

    pill, banner, _on_change = connection_parts(mock_page)

    assert pill_texts(pill) == ("Връзка…", theme.MUTED, theme.MUTED)
    assert pill.bgcolor is None
    assert banner.visible is False


def test_a_lost_connection_shows_the_indicator_in_red_and_the_banner(
    start_app, mock_page
):
    save_settings(Settings(user_id=USER_ID, base_url="http://localhost:8080"))
    start_app()
    pill, banner, on_change = connection_parts(mock_page)

    on_change(False)

    assert pill_texts(pill) == (
        "Няма връзка",
        theme.PROBLEM,
        theme.ON_PROBLEM_BACKGROUND,
    )
    assert pill.bgcolor == theme.PROBLEM_BACKGROUND
    assert pill.tooltip == "Няма връзка с http://localhost:8080"
    assert banner.visible is True
    text = banner.content.controls[1].value
    assert "http://localhost:8080" in text
    assert f"{main_module.HEALTH_CHECK_INTERVAL} секунди" in text


def test_a_connection_that_is_there_shows_no_banner(start_app, mock_page):
    save_settings(Settings(user_id=USER_ID, base_url="http://localhost:8080"))
    start_app()
    pill, banner, on_change = connection_parts(mock_page)

    on_change(False)
    on_change(True)

    assert pill_texts(pill) == ("Свързан", theme.OK, theme.MUTED)
    assert pill.bgcolor is None
    assert pill.tooltip == "Свързан с http://localhost:8080"
    assert banner.visible is False


def test_only_a_connection_that_came_back_says_so(start_app, mock_page, caplog):
    start_app()
    _pill, _banner, on_change = connection_parts(mock_page)
    caplog.set_level(logging.INFO, logger="main")

    with patch.object(main_module, "show_snackbar") as snackbar:
        on_change(True)
        snackbar.assert_not_called()
        on_change(False)
        snackbar.assert_not_called()
        on_change(True)

    snackbar.assert_called_once_with(
        mock_page, "Връзката е възстановена.", success=True
    )
    assert "The backend does not answer." in caplog.text
    assert "The connection to the backend is back." in caplog.text


def jobs_of(mock_page, view) -> list[str]:
    """The names of the methods of ``view`` that were started as tasks."""
    return [
        call.args[0].__name__
        for call in mock_page.run_task.call_args_list
        if getattr(call.args[0], "__self__", None) is view
    ]


def test_a_connection_that_came_back_reads_the_chat_and_the_open_tab_again(
    start_app, mock_page
):
    # What failed while the backend was away stayed empty until the user moved.
    tabs = start_app()
    _pill, _banner, on_change = connection_parts(mock_page)
    select_tab(tabs, "Памет")
    select_tab(tabs, "Сметки")
    chat, memory, bills = (
        tab_view(tabs, label) for label in ("Чат", "Памет", "Сметки")
    )
    on_change(False)
    mock_page.run_task.reset_mock()

    on_change(True)

    assert "load_history" in jobs_of(mock_page, chat)
    assert "load_paired_sessions" in jobs_of(mock_page, chat)
    assert jobs_of(mock_page, bills) == ["refresh"]
    assert jobs_of(mock_page, memory) == [], "read when it is opened, as always"


def test_the_first_answer_of_the_backend_reads_nothing_twice(start_app, mock_page):
    start_app()
    _pill, _banner, on_change = connection_parts(mock_page)
    mock_page.run_task.reset_mock()

    on_change(True)

    mock_page.run_task.assert_not_called()


def test_the_banner_and_the_tooltip_name_the_address_that_is_set_now(
    start_app, settings_dialog_spy, mock_page
):
    save_settings(Settings(user_id=USER_ID, base_url="http://localhost:8080"))
    start_app()
    pill, banner, on_change = connection_parts(mock_page)
    on_change(False)

    settings_dialog_spy["on_save"]("http://127.0.0.1:9000")

    text = banner.content.controls[1].value
    assert "http://127.0.0.1:9000" in text
    assert "localhost" not in text
    assert pill.tooltip == "Няма връзка с http://127.0.0.1:9000"


def test_the_banner_leads_to_the_settings(start_app, settings_dialog_spy, mock_page):
    save_settings(Settings(user_id=USER_ID, display_name="Иван"))
    start_app()
    _pill, banner, _on_change = connection_parts(mock_page)

    banner.content.controls[2].on_click(None)

    assert settings_dialog_spy["dialog"].opened_with == [
        ("http://localhost:8080", "Иван")
    ]


def test_coming_back_to_the_chat_tab_returns_to_the_end_of_the_chat(
    start_app, mock_page
):
    tabs = start_app()
    chat = tab_view(tabs, "Чат")
    select_tab(tabs, "Памет")
    mock_page.run_task.reset_mock()

    select_tab(tabs, "Чат")

    mock_page.run_task.assert_any_call(
        chat._settle_at_end, chat_scroll_module.TAB_RETURN_DELAY
    )
