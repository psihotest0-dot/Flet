"""The side menu: its groups, the open entry, the fold, the narrow window, the badges."""

from __future__ import annotations

from types import SimpleNamespace

import flet as ft
import pytest
from helpers import menu_of, real_session, select_tab, tab_labels, tab_slot

import main as main_module
from views import theme
from views.badges import Badge
from views.side_menu import (
    ADVANCED,
    DAILY,
    LILI,
    NARROW_BELOW,
    NARROW_MENU,
    WIDE_MENU,
    MenuEntry,
    SideMenu,
)

LATE = Badge(2, "просрочени: 2", urgent=True)
TODAY = Badge(1, "за днес: 1")


@pytest.fixture
def pressed():
    return []


@pytest.fixture
def menu(pressed) -> SideMenu:
    def entry(label, group, opens=True):
        return MenuEntry(
            label, ft.Icons.CIRCLE, group, lambda: pressed.append(label), opens
        )

    return SideMenu(
        [
            entry("Чат", DAILY),
            entry("Бот", ADVANCED),
            entry("Памет", LILI),
            entry("Състояние", ADVANCED),
            entry("Настройки", ADVANCED, opens=False),
        ]
    )


def shown(menu: SideMenu) -> list[str]:
    """The names of the lines on the screen, from top to bottom."""
    return [
        line.label
        for line in menu.content.controls
        if hasattr(line, "label") and line.visible
    ]


def test_the_groups_stand_in_order_and_the_advanced_one_is_folded(menu):
    assert shown(menu) == ["Чат", "Памет", "Разширени"]

    menu.advanced_line.on_click(None)
    assert shown(menu) == [
        "Чат",
        "Памет",
        "Разширени",
        "Бот",
        "Състояние",
        "Настройки",
    ]

    menu.advanced_line.on_click(None)
    assert shown(menu) == ["Чат", "Памет", "Разширени"]


def test_a_press_only_tells(menu, pressed):
    menu.lines["Памет"].on_click(None)

    assert pressed == ["Памет"]
    assert menu.open_label == "Чат", "what is open is said by select()"


def test_the_open_entry_is_drawn_in_the_colour_of_the_tabs(menu):
    menu.select("Памет")

    assert menu.lines["Памет"].icon.color == theme.TAB
    assert menu.lines["Памет"].bgcolor is not None
    assert menu.lines["Чат"].icon.color == theme.MUTED
    assert menu.lines["Чат"].bgcolor is None


def test_the_heading_stands_for_an_open_entry_that_is_folded_away(menu):
    menu.toggle_advanced()
    menu.select("Бот")
    assert menu.advanced_line.icon.color == theme.MUTED

    menu.toggle_advanced()

    assert menu.advanced_line.icon.color == theme.TAB


def test_a_badge_has_its_number_and_a_red_one_is_urgent(menu):
    menu.set_badge("Чат", LATE)
    menu.set_badge("Памет", TODAY)

    chat, memory = menu.lines["Чат"], menu.lines["Памет"]
    assert (chat.pill.visible, chat.count.value) == (True, "2")
    assert chat.pill.bgcolor == theme.PROBLEM_BACKGROUND
    assert chat.tooltip == "просрочени: 2"
    assert (memory.count.value, memory.pill.bgcolor) == ("1", theme.SELECTED)

    menu.set_badge("Чат", None)
    assert chat.pill.visible is False
    assert chat.tooltip is None


def test_a_big_number_is_cut(menu):
    menu.set_badge("Чат", Badge(100, "много"))
    assert menu.lines["Чат"].count.value == "99+"


def test_the_folded_heading_carries_the_badges_of_its_entries(menu):
    menu.set_badge("Бот", TODAY)
    menu.set_badge("Състояние", LATE)

    head = menu.advanced_line
    assert (head.pill.visible, head.count.value) == (True, "3")
    assert head.pill.bgcolor == theme.PROBLEM_BACKGROUND
    assert head.tooltip == "Бот: за днес: 1; Състояние: просрочени: 2"

    menu.toggle_advanced()
    assert head.pill.visible is False, "each entry shows its own now"


def test_a_narrow_menu_has_only_the_icons_with_the_names_as_tooltips(menu):
    menu.set_badge("Чат", LATE)
    assert menu.width == WIDE_MENU

    menu.set_narrow(True)

    chat = menu.lines["Чат"]
    assert menu.width == NARROW_MENU
    assert (chat.text.visible, chat.pill.visible) == (False, False)
    assert chat.icon.badge.label == "2"
    assert chat.tooltip == "Чат: просрочени: 2"
    assert menu.lines["Памет"].tooltip == "Памет"

    menu.set_narrow(False)
    assert (chat.text.visible, chat.icon.badge) == (True, None)


@pytest.mark.asyncio
async def test_only_a_change_is_sent_to_the_client(menu):
    session, connection = real_session()
    session.page.add(menu)
    menu.set_badge("Чат", LATE)
    assert connection.sent
    connection.sent.clear()

    menu.set_badge("Чат", Badge(2, "просрочени: 2", urgent=True))
    menu.set_badge("Памет", None)
    menu.set_narrow(False)

    assert connection.sent == []


# -------------------------------------------------------------------- in the window
@pytest.fixture
def start_app(monkeypatch, mock_page):
    monkeypatch.setattr(main_module, "setup_logging", lambda: None)

    def start() -> ft.Row:
        main_module.main(mock_page)
        return mock_page.add.call_args.args[0]

    return start


def test_the_window_has_every_tab_in_the_order_of_the_groups(start_app):
    app = start_app()

    assert tab_labels(app) == [
        "Чат",
        "Сметки",
        "Напомняния",
        "Файлове",
        "Памет",
        "Дневникът на Лили",
        "Файлове на Лили",
        "Карти",
        "Бот",
        "Състояние",
    ]
    groups = [entry.group for entry in menu_of(app).entries]
    assert groups == [DAILY] * 4 + [LILI] * 3 + [ADVANCED] * 5


def test_one_tab_is_visible_and_the_menu_marks_it(start_app):
    app = start_app()
    seen = lambda: [label for label in tab_labels(app) if tab_slot(app, label).visible]  # noqa: E731
    assert seen() == ["Чат"]

    select_tab(app, "Сметки")
    assert seen() == ["Сметки"]
    assert menu_of(app).open_label == "Сметки"

    # A dialog opens over the tab, which stays.
    select_tab(app, "Цветове")
    assert seen() == ["Сметки"]
    assert menu_of(app).open_label == "Сметки"


def test_the_open_tab_pressed_again_is_not_read_again(start_app, mock_page):
    app = start_app()
    select_tab(app, "Сметки")
    mock_page.run_task.reset_mock()

    select_tab(app, "Сметки")

    mock_page.run_task.assert_not_called()


def test_a_narrow_window_gets_the_icons(start_app, mock_page):
    menu = menu_of(start_app())
    assert menu.narrow is False

    mock_page.on_resize(SimpleNamespace(width=NARROW_BELOW - 1))
    assert menu.narrow is True

    mock_page.on_resize(SimpleNamespace(width=NARROW_BELOW))
    assert menu.narrow is False


def test_a_window_that_starts_narrow_has_the_icons_at_once(start_app, mock_page):
    mock_page.width = 720
    assert menu_of(start_app()).narrow is True
