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
the buttons and the frames follow, the background with its letters, and one for Lili, for their own messages, for the
open tab and for the names. What the scheme has no role for sits in the "fixed" roles,
which no control of Flutter draws with. What means something is not a choice: the
attention orange, the red of an error and the green of a success.
"""

from __future__ import annotations

from dataclasses import dataclass, fields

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
    # In the letters of the background that is on (``_shade_of``); these are the usual.
    "plain": Shade("Като буквите", ("#E7E7E7", "#1B1B1B")),
}

# What the client paints the window and what lies on it with, whatever the main colour
# is: (dark, light), read from the screen on 2026-12-22.
SURFACES = {
    "surface": ("#121212", "#FFFFFF"),
    "surface_dim": ("#121212", "#DDDDDD"),
    "surface_bright": ("#3B3B3B", "#FFFFFF"),
    "surface_container_lowest": ("#0D0D0D", "#FFFFFF"),
    "surface_container_low": ("#1B1B1B", "#F7F7F7"),
    "surface_container": ("#202020", "#F2F2F2"),
    "surface_container_high": ("#292929", "#EDEDED"),
    "surface_container_highest": ("#313131", "#E7E7E7"),
    "outline": ("#8D8D8D", "#7A7A7A"),
    "outline_variant": ("#3B3B3B", "#D5D5D5"),
}


@dataclass(frozen=True)
class Ground:
    """A background and the letters on it, for the dark and for the light theme.

    ``SURFACES`` with ``share`` of ``tint`` in each, so a card stays as much over the
    window as it always was. No tint: the main colour.
    """

    label: str
    letters: tuple[str, str] = ("#E7E7E7", "#1B1B1B")
    muted: tuple[str, str] = ("#ABABAB", "#5E5E5E")
    share: tuple[float, float] = (0.0, 0.0)
    tint: tuple[str, str] | None = None


# Every kind of text a theme has.
TEXT_STYLES = [field.name for field in fields(ft.TextTheme)]

# The choices of "Фон и букви" (``LOOK`` of the settings).
GROUNDS = {
    "standard": Ground("Стандартен"),
    # Less between the letters and the background: easier on the eyes in the evening.
    "soft": Ground(
        "По-мек",
        letters=("#D3D5D8", "#33363A"),
        muted=("#A6A9AD", "#5A5E64"),
        share=(0.10, 0.06),
        tint=("#8A93A0", "#8A93A0"),
    ),
    # Paper and ink.
    "warm": Ground(
        "Топъл",
        letters=("#EDE3D3", "#2E261C"),
        muted=("#B5AA9A", "#665C4E"),
        share=(0.07, 0.10),
        tint=("#C49A6C", "#D9A441"),
    ),
    "tinted": Ground("Леко оцветен", share=(0.07, 0.05)),
}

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
    """The entry of ``SHADES``: "as the main one" and "as the letters" are looked up in
    ``look``.
    """
    if color == "plain":
        return Shade(SHADES[color].label, GROUNDS[look.background].letters)
    return SHADES[look.color if color == FOLLOW_MAIN else color]


def _mix(base: str, tint: str, share: float) -> str:
    """``base`` with ``share`` (0 to 1) of ``tint`` in it."""
    pairs = ((int(base[i : i + 2], 16), int(tint[i : i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{round(b + (t - b) * share):02X}" for b, t in pairs)


def ground_shades(background: str, look: Settings) -> dict[str, str]:
    """The roles a background and its letters are drawn with, in the theme that is on."""
    light = look.theme == THEME_LIGHT
    ground = GROUNDS[background]
    tint = (ground.tint or SHADES[look.color].text)[light]
    roles = {
        role: _mix(pair[light], tint, ground.share[light])
        for role, pair in SURFACES.items()
    }
    roles["on_surface"] = ground.letters[light]
    roles["on_surface_variant"] = ground.muted[light]
    return roles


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
    ground = ground_shades(look.background, look)
    # ``ON_SURFACE_VARIANT`` cannot be put into another role by its name.
    muted = ground["on_surface_variant"]
    # The window itself and a plain text do not follow the scheme once the theme is made.
    letters = ft.TextStyle(color=ground["on_surface"])
    return ft.Theme(
        scaffold_bgcolor=ground["surface"],
        canvas_color=ground["surface"],
        text_theme=ft.TextTheme(**dict.fromkeys(TEXT_STYLES, letters)),
        color_scheme_seed=SEEDS[look.color],
        color_scheme=ft.ColorScheme(
            secondary=lili,
            tertiary=C.ORANGE_900 if light else C.ORANGE_300,
            primary_fixed=you,
            primary_fixed_dim=bubble[light],
            secondary_fixed=lili if own_names else muted,
            secondary_fixed_dim=you if own_names else muted,
            tertiary_fixed=shade(look.tabs_color, look),
            **ground,
        ),
    )


def dark_theme(look: Settings | None = None) -> ft.Theme:
    """The dark theme in the colours of ``look`` (``None``: the default ones)."""
    return _theme(look or Settings(), THEME_DARK)


def light_theme(look: Settings | None = None) -> ft.Theme:
    """The light theme in the colours of ``look`` (``None``: the default ones)."""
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
