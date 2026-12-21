"""The look of the app: two themes, and the names the views use for colours.

Every colour a view draws with is a *role* of the theme (``ON_SURFACE_VARIANT``,
``ERROR``, ...), never a fixed shade such as ``GREY_400``. A role is resolved by
the client against the theme that is on, so the whole window follows a change of
theme at once, with nothing to redraw. A fixed shade is made for one background:
the pale greys and ambers that read well on the dark theme are close to invisible
on the light one. ``tests/test_theme.py`` fails on a fixed shade in a view.

The colour scheme has no role for "attention" or for the pink of Lili, so two roles
are given those colours in both themes (nothing else in the app draws with them):
``tertiary`` is the attention colour (a warning, a note, a file that is waiting)
and ``secondary`` is Lili's. The plain green (``OK``) is one shade that reads on
both backgrounds.

The user chooses the colours in "Цветове" (``views/look_dialog.py``): the main one, which
the buttons and the frames follow, and one for Lili, for their own messages, for the
open tab and for the names. What the scheme has no role for sits in the "fixed" roles,
which no control of Flutter draws with. What means something is not a choice: the
attention orange, the red of an error and the green of a success.
"""

from __future__ import annotations

from dataclasses import dataclass

import flet as ft

from state.settings import FOLLOW_MAIN, NAMES_OWN, THEME_DARK, THEME_LIGHT, Settings

C = ft.Colors

# What the client derives the whole scheme from, for each main colour (``COLORS`` of the
# settings). Measured in both themes on 2026-12-22: all read equally well, but the warm
# seeds turn the accent into a colour that already means something (amber into
# "attention", red and brown into "error", pink into Lili), and indigo cannot be told
# from blue. That is why there are only cool ones here.
SEEDS = {
    "blue": C.BLUE,
    "cyan": C.CYAN,
    "teal": C.TEAL,
    "green": C.GREEN,
    "purple": C.DEEP_PURPLE,
}


@dataclass(frozen=True)
class Shade:
    """One colour as a text and as the bubble under it: for the dark, the light theme."""

    label: str
    text: tuple[str, str]
    # ``None``: the bubble of the main colour.
    bubble: tuple[str, str] | None = None


# What a part of the window can be drawn in (``PART_COLORS`` of the settings). For the
# main colours these are the shades the client derives from the seed, read from the
# screen on 2026-12-22. ``tests/test_theme.py`` keeps every text readable where it goes.
SHADES = {
    "blue": Shade("Синьо", ("#A0CAFD", "#36618E"), ("#3B4858", "#D7E3F7")),
    "cyan": Shade("Морско синьо", ("#83D3E3", "#006876"), ("#334A50", "#CDE7ED")),
    "teal": Shade("Тюркоаз", ("#82D5C8", "#006A60"), ("#334B47", "#CCE8E2")),
    "green": Shade("Зелено", ("#A1D39A", "#3B6939"), ("#3B4B38", "#D5E8CF")),
    "purple": Shade("Лилаво", ("#D3BCFD", "#68548E"), ("#4B4358", "#E9DEF8")),
    "pink": Shade("Розово", ("#F48FB1", "#AD1457"), ("#52383C", "#FFD9DE")),
    "gold": Shade("Златисто", ("#D4C871", "#685F12"), ("#4B472B", "#EBE3BD")),
    "plain": Shade("Като буквите", ("#E7E7E7", "#1B1B1B")),
}
# The names over the messages when they have no colour: ``ON_SURFACE_VARIANT``, which
# cannot be put into another role by its name.
MUTED_SHADE = ("#ABABAB", "#5E5E5E")

# ---------------------------------------------------------------------- text
MUTED = C.ON_SURFACE_VARIANT  # hints, counters
FAINT = C.OUTLINE  # what must not draw the eye: a time, an empty-state icon
ACCENT = C.PRIMARY  # what is on or chosen; a model in the cloud; work in progress
LILI = C.SECONDARY  # what Lili says
YOU = C.PRIMARY_FIXED  # what the user says
LILI_NAME = C.SECONDARY_FIXED
YOUR_NAME = C.SECONDARY_FIXED_DIM
TAB = C.TERTIARY_FIXED  # the open tab
ATTENTION = C.TERTIARY  # a warning, a note, something that waits
PROBLEM = C.ERROR  # an error, a refusal, a connection that is gone
OK = C.GREEN_700  # it worked; reads on a dark and on a light background

# ------------------------------------------------------------------ surfaces
YOU_BUBBLE = C.PRIMARY_FIXED_DIM
SELECTED = C.SECONDARY_CONTAINER  # what is chosen in a list of things
LILI_BUBBLE = C.SURFACE_CONTAINER_HIGH
CARD = C.SURFACE_CONTAINER  # a card or a panel inside a view
FLOATING = C.SURFACE_CONTAINER_HIGHEST  # a button over the content
BORDER = C.OUTLINE_VARIANT
PROBLEM_BACKGROUND = C.ERROR_CONTAINER
ON_PROBLEM_BACKGROUND = C.ON_ERROR_CONTAINER
# A snackbar brings its own background and white text, so it needs no role.
TOAST_OK = C.GREEN_700
TOAST_PROBLEM = C.RED_700
TOAST_NOTICE = C.BLUE_GREY_700  # neither: something goes on, or there is nothing to do


def _shade_of(color: str, look: Settings) -> Shade:
    return SHADES[look.color if color == FOLLOW_MAIN else color]


def shade(color: str, look: Settings) -> str:
    """The very shade ``color`` is drawn in, in the theme that is on."""
    return _shade_of(color, look).text[look.theme == THEME_LIGHT]


def _theme(look: Settings, name: str) -> ft.Theme:
    """The theme ``name`` in the colours of ``look``, whichever theme is on there."""
    look = look.model_copy(update={"theme": name})
    light = name == THEME_LIGHT
    lili, you = shade(look.lili_color, look), shade(look.your_color, look)
    bubble = _shade_of(look.your_color, look).bubble or SHADES[look.color].bubble
    own_names = look.names_color == NAMES_OWN
    return ft.Theme(
        color_scheme_seed=SEEDS[look.color],
        color_scheme=ft.ColorScheme(
            secondary=lili,
            tertiary=C.ORANGE_900 if light else C.ORANGE_300,
            primary_fixed=you,
            primary_fixed_dim=bubble[light],
            secondary_fixed=lili if own_names else MUTED_SHADE[light],
            secondary_fixed_dim=you if own_names else MUTED_SHADE[light],
            tertiary_fixed=shade(look.tabs_color, look),
        ),
    )


def dark_theme(look: Settings | None = None) -> ft.Theme:
    return _theme(look or Settings(), THEME_DARK)


def light_theme(look: Settings | None = None) -> ft.Theme:
    return _theme(look or Settings(), THEME_LIGHT)


def code_theme(page: ft.Page | None) -> ft.MarkdownCodeTheme:
    """The colours of a code block that fit the theme that is on.

    The Markdown control keeps the code theme it was built with and cannot follow
    the colour scheme, so it is chosen here, and set again by ``ChatMessage.restyle``
    when the theme changes. Light text in a dark block (or the other way round)
    is what a block of the wrong theme looks like.
    """
    light = getattr(page, "theme_mode", None) == ft.ThemeMode.LIGHT
    return (
        ft.MarkdownCodeTheme.ATOM_ONE_LIGHT
        if light
        else ft.MarkdownCodeTheme.ATOM_ONE_DARK
    )


def apply_theme(page: ft.Page, look: Settings) -> None:
    """Put the theme and the colours of ``look`` (``LOOK`` of the settings) on ``page``.

    Sends nothing: before the first update the page goes out as it is, and later
    the caller sends it with ``safe_update``.
    """
    page.theme = light_theme(look)
    page.dark_theme = dark_theme(look)
    light = look.theme == THEME_LIGHT
    page.theme_mode = ft.ThemeMode.LIGHT if light else ft.ThemeMode.DARK
