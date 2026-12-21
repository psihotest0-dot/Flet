"""The dialog "Цветове": what it offers, what it changes and how it goes back."""

from __future__ import annotations

from unittest.mock import MagicMock

import flet as ft
import pytest

from state.settings import LOOK, Settings
from views import theme
from views.look_dialog import FIELDS, PARTS, LookDialog, choice_label


@pytest.fixture
def settings():
    return Settings(user_id="u-1", display_name="Иво")


@pytest.fixture
def change(settings):
    """What the app does with a choice: it keeps the fields it is given."""

    def keep(**wanted):
        for field, value in wanted.items():
            setattr(settings, field, value)
        return True

    return MagicMock(side_effect=keep)


@pytest.fixture
def dialog(mock_page, settings, change):
    look = LookDialog(mock_page, settings, change)
    look.open()
    return look


RING = ft.Border.all(2, ft.Colors.ON_SURFACE)


def chosen(dialog) -> dict[str, list[str]]:
    """Row -> the choices with a ring."""
    return {
        field: [choice for choice, dot in dots.items() if dot.border == RING]
        for field, dots in dialog.dots.items()
    }


def test_it_offers_all_a_part_may_have_and_marks_what_is_on(dialog, mock_page):
    mock_page.show_dialog.assert_called_once_with(dialog.dialog)
    assert {field: tuple(dots) for field, dots in dialog.dots.items()} == {
        field: LOOK[field][1] for field in PARTS
    }
    assert chosen(dialog) == {
        "color": ["blue"],
        "background": ["standard"],
        "lili_color": ["pink"],
        "your_color": ["main"],
        "tabs_color": ["main"],
    }
    assert dialog.names_switch.value is False


def test_every_field_of_the_look_is_here_except_the_theme():
    # The sun and the moon have a button of their own.
    assert set(FIELDS) == set(LOOK) - {"theme"}


def test_a_choice_goes_to_the_app_at_once_and_is_marked(dialog, change, settings):
    dialog.dots["lili_color"]["gold"].on_click(None)

    change.assert_called_once_with(lili_color="gold")
    assert chosen(dialog)["lili_color"] == ["gold"]
    # The row says it with a word too.
    assert dialog.chosen["lili_color"].value == "Златисто"


def test_what_is_on_already_is_not_saved_again(dialog, change):
    dialog.dots["color"]["blue"].on_click(None)

    change.assert_not_called()


def test_a_dot_is_in_the_shade_the_choice_will_have(dialog, settings):
    dots = dialog.dots["your_color"]
    assert dots["gold"].bgcolor == theme.SHADES["gold"].text[0]
    assert dots["main"].bgcolor == theme.SHADES["blue"].text[0]

    dialog.dots["color"]["green"].on_click(None)
    assert dialog.dots["your_color"]["main"].bgcolor == theme.SHADES["green"].text[0]

    # Opened again after the sun: the shades for a light window.
    settings.theme = "light"
    dialog.open()
    assert dialog.dots["your_color"]["gold"].bgcolor == theme.SHADES["gold"].text[1]


def test_as_the_main_one_is_told_from_the_dot_of_that_very_colour(dialog):
    dots = dialog.dots["your_color"]
    assert dots["main"].bgcolor == dots["blue"].bgcolor

    def pictures():
        return {
            color: dots[color].content.icon
            for color in ("main", "blue")
            if dots[color].content.visible
        }

    assert pictures() == {"main": ft.Icons.LINK}

    dots["blue"].on_click(None)

    assert pictures() == {"main": ft.Icons.LINK, "blue": ft.Icons.CHECK}


def test_the_dots_stay_the_same_ones_after_a_choice(dialog):
    before = [dot for dots in dialog.dots.values() for dot in dots.values()]

    dialog.dots["color"]["teal"].on_click(None)
    dialog.open()

    # A new dot under the cursor would take the next click with the old one.
    after = [dot for dots in dialog.dots.values() for dot in dots.values()]
    assert all(old is new for old, new in zip(before, after, strict=True))


def test_a_background_is_shown_with_its_letters(dialog, settings):
    warm = dialog.dots["background"]["warm"]
    scheme = theme.dark_theme(Settings(background="warm")).color_scheme
    assert (warm.bgcolor, warm.content.color) == (scheme.surface, scheme.on_surface)

    warm.on_click(None)

    assert settings.background == "warm"
    assert chosen(dialog)["background"] == ["warm"]
    assert dialog.chosen["background"].value == "Топъл"
    # "As the letters" is as the letters of the new background.
    assert dialog.dots["lili_color"]["plain"].bgcolor == scheme.on_surface


def test_the_names_can_be_as_the_text_under_them(dialog, change):
    dialog.names_switch.value = True
    dialog.names_switch.on_change(None)
    change.assert_called_once_with(names_color="own")

    dialog.names_switch.value = False
    dialog.names_switch.on_change(None)
    change.assert_called_with(names_color="muted")


def test_it_goes_back_to_the_colours_from_when_it_was_opened(
    dialog, change, settings, mock_page
):
    settings.color = "teal"
    dialog.open()
    assert dialog.undo_btn.disabled is True

    dialog.dots["color"]["purple"].on_click(None)
    dialog.dots["tabs_color"]["pink"].on_click(None)
    assert dialog.undo_btn.disabled is False
    dialog.undo_btn.on_click(None)

    # In one go, and only what is different.
    change.assert_called_with(color="teal", tabs_color="main")
    assert chosen(dialog)["color"] == ["teal"]
    assert dialog.undo_btn.disabled is True


def test_it_goes_back_to_the_colours_the_app_came_with(dialog, change, settings):
    assert dialog.default_btn.disabled is True
    settings.color = "teal"
    settings.names_color = "own"
    dialog.open()
    assert dialog.default_btn.disabled is False

    dialog.default_btn.on_click(None)

    change.assert_called_once_with(color="blue", names_color="muted")
    assert dialog.default_btn.disabled is True
    assert dialog.names_switch.value is False


def test_a_choice_that_was_not_saved_leaves_the_mark_where_it_was(mock_page, settings):
    dialog = LookDialog(mock_page, settings, MagicMock(return_value=False))
    dialog.open()

    dialog.dots["color"]["green"].on_click(None)
    dialog.names_switch.value = True
    dialog.names_switch.on_change(None)

    assert chosen(dialog)["color"] == ["blue"]
    assert dialog.names_switch.value is False


def test_the_sample_is_drawn_with_the_roles_of_the_chat(dialog):
    _tabs, yours, lilis = dialog.sample.content.controls

    name, bubble = yours.controls
    assert (name.value, name.color) == ("Иво", theme.YOUR_NAME)
    assert (bubble.bgcolor, bubble.content.color) == (theme.YOU_BUBBLE, theme.YOU)
    name, bubble = lilis.controls
    assert (name.value, name.color) == ("Лили", theme.LILI_NAME)
    assert (bubble.bgcolor, bubble.content.color) == (theme.LILI_BUBBLE, theme.LILI)


def test_done_closes_it(dialog):
    dialog.dialog.actions[-1].on_click(None)

    assert dialog.dialog.open is False


def test_a_choice_has_a_name():
    assert choice_label("color", "teal") == "Тюркоаз"
    assert choice_label("tabs_color", "main") == "Като основния"
    assert choice_label("background", "soft") == "По-мек"
