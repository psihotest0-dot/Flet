"""The light and the dark theme, and the rule that keeps the views theme-proof.

A view that draws with ``ft.Colors.GREY_400`` is readable on the dark theme and
nearly blank on the light one, and nothing fails until somebody looks. So a fixed
shade in a view is a test failure; what views use are the roles of the colour
scheme (``views/theme.py``), which the client resolves for the theme that is on.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import flet as ft
import pytest

from state.settings import (
    COLORS,
    LOOK,
    PART_COLORS,
    THEME_DARK,
    THEME_LIGHT,
    THEMES,
    Settings,
)
from views import theme

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [
    ROOT / "main.py",
    *(path for path in (ROOT / "views").glob("*.py") if path.name != "theme.py"),
]
# What the colour scheme itself has a role for, spelled as ``ft.Colors`` names it.
ROLES = {field.name.upper() for field in dataclasses.fields(ft.ColorScheme)}
# Not a shade that suits one background: nothing and the text of a snackbar.
ALLOWED = {"TRANSPARENT", "WHITE"}
COLOUR = re.compile(r"\bColors\.([A-Z][A-Z0-9_]*)")


@pytest.mark.parametrize(
    "path", SOURCES, ids=lambda path: path.relative_to(ROOT).as_posix()
)
def test_a_view_draws_only_with_the_roles_of_the_theme(path):
    used = set(COLOUR.findall(path.read_text(encoding="utf-8")))

    fixed = sorted(used - ROLES - ALLOWED)

    assert not fixed, (
        f"{path.name} uses the fixed shades {fixed}: take a name from views/theme.py "
        "(a fixed shade is made for one background and disappears on the other)"
    )


def test_every_name_of_the_theme_module_is_a_role_or_a_toast_shade():
    names = {
        name: value
        for name, value in vars(theme).items()
        if name.isupper() and isinstance(value, ft.Colors)
    }

    # The three toast shades and the plain green carry their own background or are
    # one shade for both backgrounds; everything else must be a role.
    shades = {"OK", "TOAST_OK", "TOAST_PROBLEM", "TOAST_NOTICE"}
    assert names
    for name, value in names.items():
        assert name in shades or value.name in ROLES, (name, value)


# ---------------------------------------------------------------- the colours
BACKGROUNDS = LOOK["background"][1]
# The least WCAG asks of a text of a normal size.
READABLE = 4.5
# ... and of a big one, an icon or a frame. The green of a success and the orange of a
# warning are between the two on a light window: they are words of a status, not texts.
SEEN = 3.0


def contrast(one: str, other: str) -> float:
    def light(colour: str) -> float:
        parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (
            v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in parts
        )
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    low, high = sorted((light(one), light(other)))
    return (high + 0.05) / (low + 0.05)


def schemes(**look) -> list[ft.ColorScheme]:
    """What a look puts into the scheme of the dark theme and of the light one."""
    settings = Settings(**look)
    return [
        make(settings).color_scheme for make in (theme.dark_theme, theme.light_theme)
    ]


def test_every_colour_of_the_settings_has_a_name_and_shades_of_its_own():
    assert tuple(theme.SEEDS) == COLORS
    assert tuple(theme.SHADES) == PART_COLORS
    shades = theme.SHADES.values()
    assert len({s.label for s in shades}) == len({s.text for s in shades})
    assert len({s.text for s in shades}) == len(PART_COLORS)
    # A main colour is also what "the main one" means for the user's bubble.
    assert all(theme.SHADES[color].bubble for color in COLORS)


@pytest.mark.parametrize("background", BACKGROUNDS)
@pytest.mark.parametrize("color", PART_COLORS)
def test_a_text_in_any_colour_reads_well_wherever_it_may_go(color, background):
    for main in COLORS:
        for scheme in schemes(
            color=main,
            background=background,
            lili_color=color,
            your_color=color,
            tabs_color=color,
            names_color="own",
        ):
            window, lilis_bubble = scheme.surface, scheme.surface_container_high
            assert contrast(scheme.secondary, lilis_bubble) >= READABLE
            assert contrast(scheme.primary_fixed, scheme.primary_fixed_dim) >= READABLE
            assert contrast(scheme.tertiary_fixed, window) >= READABLE
            assert contrast(scheme.secondary_fixed, window) >= READABLE
            assert contrast(scheme.secondary_fixed_dim, window) >= READABLE


@pytest.mark.parametrize("background", BACKGROUNDS)
@pytest.mark.parametrize("main", COLORS)
def test_the_letters_read_well_on_everything_of_their_background(main, background):
    # OK, the attention colour and the error one, as the client draws them.
    statuses = (
        ("#388E3C", "#FFB74D", "#FFB4AB"),
        ("#388E3C", "#E65100", "#BA1A1A"),
    )
    both = schemes(color=main, background=background)
    for scheme, status in zip(both, statuses, strict=True):
        for role in theme.SURFACES:
            if role.startswith("surface_container"):
                under = getattr(scheme, role)
                assert contrast(scheme.on_surface, under) >= READABLE
                assert contrast(scheme.on_surface_variant, under) >= READABLE
        for under in (scheme.surface, scheme.surface_container):
            assert all(contrast(color, under) >= SEEN for color in status)


def test_every_background_of_the_settings_has_a_name():
    assert tuple(theme.GROUNDS) == BACKGROUNDS
    assert len({ground.label for ground in theme.GROUNDS.values()}) == len(BACKGROUNDS)


def test_the_standard_background_is_what_the_client_draws_by_itself():
    for i, scheme in enumerate(schemes(color="green")):
        drawn = {role: getattr(scheme, role) for role in theme.SURFACES}
        assert drawn == {role: pair[i] for role, pair in theme.SURFACES.items()}
        assert scheme.on_surface == ("#E7E7E7", "#1B1B1B")[i]


def test_the_tinted_background_takes_from_the_main_colour():
    green, purple = (
        schemes(color=color, background="tinted")[0].surface
        for color in ("green", "purple")
    )

    assert len({green, purple, "#121212"}) == 3


@pytest.mark.parametrize("make", [theme.dark_theme, theme.light_theme])
def test_the_window_and_a_plain_text_follow_the_background(make):
    # Seen in the real window: the scheme alone changes the cards and the dialogs, and
    # leaves the window and every text without a colour of its own as they were.
    warm = make(Settings(background="warm"))

    assert warm.scaffold_bgcolor == warm.color_scheme.surface
    for field in dataclasses.fields(ft.TextTheme):
        letters = getattr(warm.text_theme, field.name).color
        assert letters == warm.color_scheme.on_surface


def test_plain_is_the_colour_of_the_letters_that_are_on():
    for scheme in schemes(background="warm", lili_color="plain"):
        assert scheme.secondary == scheme.on_surface


def test_the_app_looks_as_it_did_until_something_is_chosen():
    dark, light = schemes()

    assert (dark.secondary, light.secondary) == ("#F48FB1", "#AD1457")  # pink
    assert (dark.primary_fixed, light.primary_fixed) == ("#A0CAFD", "#36618E")  # blue
    assert dark.tertiary_fixed == dark.primary_fixed
    # Both names are grey.
    assert dark.secondary_fixed == dark.secondary_fixed_dim == "#ABABAB"
    assert light.secondary_fixed == light.secondary_fixed_dim == "#5E5E5E"


def test_what_has_no_colour_of_its_own_follows_the_main_one():
    dark, light = schemes(color="teal")
    teal = theme.SHADES["teal"]

    assert (dark.primary_fixed, light.primary_fixed) == teal.text
    assert (dark.primary_fixed_dim, light.primary_fixed_dim) == teal.bubble
    assert (dark.tertiary_fixed, light.tertiary_fixed) == teal.text


def test_each_part_takes_its_own_colour_and_leaves_the_others():
    dark, _light = schemes(your_color="gold", lili_color="green", tabs_color="pink")
    shades = theme.SHADES

    assert dark.primary_fixed == shades["gold"].text[0]
    assert dark.primary_fixed_dim == shades["gold"].bubble[0]
    assert dark.secondary == shades["green"].text[0]
    assert dark.tertiary_fixed == shades["pink"].text[0]


def test_a_plain_text_of_the_user_keeps_the_bubble_of_the_main_colour():
    dark, light = schemes(color="green", your_color="plain")

    bubbles = (dark.primary_fixed_dim, light.primary_fixed_dim)
    assert bubbles == theme.SHADES["green"].bubble


def test_names_of_their_own_colour_are_as_the_text_under_them():
    for scheme in schemes(lili_color="gold", your_color="teal", names_color="own"):
        assert scheme.secondary_fixed == scheme.secondary
        assert scheme.secondary_fixed_dim == scheme.primary_fixed


@pytest.mark.parametrize("make", [theme.dark_theme, theme.light_theme])
@pytest.mark.parametrize("color", COLORS)
def test_the_scheme_grows_from_the_main_colour_and_keeps_the_attention_one(make, color):
    look = Settings(color=color, lili_color="gold", your_color="pink")

    assert make(look).color_scheme_seed == theme.SEEDS[color]
    assert make(look).color_scheme.tertiary == make().color_scheme.tertiary


def test_a_shade_is_the_one_of_the_theme_that_is_on():
    dark = Settings(color="teal")
    light = Settings(color="teal", theme="light")

    assert theme.shade("gold", dark) == theme.SHADES["gold"].text[0]
    assert theme.shade("gold", light) == theme.SHADES["gold"].text[1]
    assert theme.shade("main", light) == theme.SHADES["teal"].text[1]


def test_lili_and_the_attention_colour_are_paler_in_the_dark_theme():
    dark, light = theme.dark_theme().color_scheme, theme.light_theme().color_scheme

    assert dark.secondary != light.secondary
    assert dark.tertiary != light.tertiary
    # Pale on a dark surface, saturated on a light one.
    assert (dark.tertiary, light.tertiary) == (
        ft.Colors.ORANGE_300,
        ft.Colors.ORANGE_900,
    )


@pytest.mark.parametrize(
    ("name", "mode"),
    [(THEME_DARK, ft.ThemeMode.DARK), (THEME_LIGHT, ft.ThemeMode.LIGHT)],
)
def test_apply_theme_puts_both_themes_and_the_mode_on_the_page(name, mode):
    page = SimpleNamespace()
    look = Settings(theme=name, color="green", lili_color="gold")

    theme.apply_theme(page, look)

    assert page.theme_mode == mode
    # Both, whichever is on: each in its own shades.
    assert page.theme == theme.light_theme(look)
    assert page.dark_theme == theme.dark_theme(look)
    assert page.theme != page.dark_theme


def test_every_theme_of_the_settings_is_one_apply_theme_knows():
    page = SimpleNamespace()
    modes = set()
    for name in THEMES:
        theme.apply_theme(page, Settings(theme=name))
        modes.add(page.theme_mode)

    assert modes == {ft.ThemeMode.DARK, ft.ThemeMode.LIGHT}


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        (SimpleNamespace(theme_mode=ft.ThemeMode.LIGHT), "ATOM_ONE_LIGHT"),
        (SimpleNamespace(theme_mode=ft.ThemeMode.DARK), "ATOM_ONE_DARK"),
        (SimpleNamespace(theme_mode=ft.ThemeMode.SYSTEM), "ATOM_ONE_DARK"),
        (None, "ATOM_ONE_DARK"),
        (MagicMock(spec=ft.Page), "ATOM_ONE_DARK"),
    ],
    ids=["light", "dark", "system", "no-page", "mock-page"],
)
def test_a_code_block_gets_the_theme_that_fits(page, expected):
    assert theme.code_theme(page).name == expected
