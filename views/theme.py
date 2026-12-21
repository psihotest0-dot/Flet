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

The user chooses the main colour (``PALETTE``): the tabs, the buttons, the frame of a
field and their own messages follow it. What means something does not: Lili's pink,
the attention orange, the red of an error and the green of a success.
"""

from __future__ import annotations

import flet as ft

from state.settings import DEFAULT_COLOR, THEME_LIGHT

C = ft.Colors

# The main colours to choose from (``COLORS`` of the settings): what the menu calls it and
# the seed the client derives the scheme from. Measured in both themes on 2026-12-22: all
# read equally well, but the warm seeds turn into a colour that already means something
# (amber into "attention", red and brown into "error", pink into Lili), and indigo cannot
# be told from blue. That is why there are only cool ones here.
PALETTE = {
    "blue": ("Синьо", C.BLUE),
    "cyan": ("Морско синьо", C.CYAN),
    "teal": ("Тюркоаз", C.TEAL),
    "green": ("Зелено", C.GREEN),
    "purple": ("Лилаво", C.DEEP_PURPLE),
}

# ---------------------------------------------------------------------- text
MUTED = C.ON_SURFACE_VARIANT  # hints, counters, the name over a message
FAINT = C.OUTLINE  # what must not draw the eye: a time, an empty-state icon
ACCENT = C.PRIMARY  # you; a model in the cloud; work in progress
LILI = C.SECONDARY  # Lili
ATTENTION = C.TERTIARY  # a warning, a note, something that waits
PROBLEM = C.ERROR  # an error, a refusal, a connection that is gone
OK = C.GREEN_700  # it worked; reads on a dark and on a light background

# ------------------------------------------------------------------ surfaces
YOU_BUBBLE = C.SECONDARY_CONTAINER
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


def _theme(color: str, *, lili: str, attention: str) -> ft.Theme:
    _label, seed = PALETTE.get(color) or PALETTE[DEFAULT_COLOR]
    return ft.Theme(
        color_scheme_seed=seed,
        color_scheme=ft.ColorScheme(secondary=lili, tertiary=attention),
    )


def dark_theme(color: str = DEFAULT_COLOR) -> ft.Theme:
    return _theme(color, lili=C.PINK_200, attention=C.ORANGE_300)


def light_theme(color: str = DEFAULT_COLOR) -> ft.Theme:
    return _theme(color, lili=C.PINK_800, attention=C.ORANGE_900)


def _mode(name: str) -> ft.ThemeMode:
    return ft.ThemeMode.LIGHT if name == THEME_LIGHT else ft.ThemeMode.DARK


def swatch(color: str, name: str) -> ft.Container:
    """A dot in the very shade ``color`` gives the window in the theme ``name``.

    It has the themes of that colour for itself, so it shows what the choice brings
    and not the seed, which is never drawn anywhere. Two things Flet wants for that,
    or every dot is in the colour of the window: the dot is *inside* the container
    with the themes (its own background is drawn with the theme around it), and the
    mode is given (without it the seed gives way to the theme around it).
    """
    return ft.Container(
        ft.Container(width=18, height=18, border_radius=9, bgcolor=ACCENT),
        theme=light_theme(color),
        dark_theme=dark_theme(color),
        theme_mode=_mode(name),
    )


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


def apply_theme(page: ft.Page, name: str, color: str = DEFAULT_COLOR) -> None:
    """Put the theme ``name`` in the main colour ``color`` on ``page``.

    The names are ``THEMES`` and ``COLORS`` of the settings.

    Sends nothing: before the first update the page goes out as it is, and later
    the caller sends it with ``safe_update``.
    """
    page.theme = light_theme(color)
    page.dark_theme = dark_theme(color)
    page.theme_mode = _mode(name)
