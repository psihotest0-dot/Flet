"""The side menu of the window: every screen of the app, in three groups.

Nine tabs over the content did not fit a window narrower than about 900 px. Here they
stand one under the other at the left: what is used every day, what is Lili's, and
"Разширени", which is folded at the start. In a narrow window the menu keeps only the
icons (the names are their tooltips), so the content gets the room.

An entry may have a badge: how many things wait in its screen (``views/badges.py``).
While "Разширени" is folded its heading carries what its entries have, and takes the
colour of the open entry when that one is folded away.

``SideMenu`` only draws and says what was pressed (``MenuEntry.on_click``); what an
entry opens is in ``main.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import flet as ft

from views import theme
from views.badges import Badge
from views.ui_utils import safe_update

# The groups, in the order of the menu.
DAILY = "daily"
LILI = "lili"
ADVANCED = "advanced"
GROUPS = (DAILY, LILI, ADVANCED)
LILI_TITLE = "Лили"
ADVANCED_TITLE = "Разширени"

WIDE_MENU = 236
NARROW_MENU = 60
# A window narrower than this (in pixels) gets the icons only.
NARROW_BELOW = 900
# What a badge shows for a bigger number: more digits do not fit it.
MOST_SHOWN = 99


@dataclass(frozen=True)
class MenuEntry:
    """One line of the menu. ``opens`` is false for one that shows a dialog: it is
    never the open one."""

    label: str
    icon: ft.IconData
    group: str
    on_click: Callable[[], None]
    opens: bool = True


def badge_text(count: int) -> str:
    """The number of a badge; "99+" for more than fits."""
    return f"{MOST_SHOWN}+" if count > MOST_SHOWN else str(count)


class MenuLine(ft.Container):
    """A line of the menu: an icon, its name and the badge."""

    def __init__(self, label: str, icon: ft.IconData, on_click: Callable[[], None]):
        super().__init__()
        self.label = label
        self.badge_shown: Badge | None = None
        self.icon = ft.Icon(icon, size=20)
        self.text = ft.Text(
            label, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS
        )
        self.count = ft.Text("", size=11, weight=ft.FontWeight.BOLD)
        self.pill = ft.Container(
            self.count,
            padding=ft.Padding.symmetric(horizontal=7, vertical=1),
            border_radius=9,
            visible=False,
        )
        self.content = ft.Row([self.icon, self.text, self.pill], spacing=12)
        self.height = 40
        self.padding = ft.Padding.symmetric(horizontal=12)
        self.border_radius = 8
        self.ink = True
        self.on_click = lambda e: on_click()

    def draw(self, narrow: bool, is_open: bool, badge: Badge | None) -> None:
        """Set everything that can change; the caller sends the menu."""
        color = theme.TAB if is_open else theme.MUTED
        self.badge_shown = badge
        self.icon.color = color
        self.text.color = theme.TAB if is_open else None
        self.text.weight = ft.FontWeight.BOLD if is_open else None
        self.bgcolor = theme.FLOATING if is_open else None
        self.text.visible = not narrow
        self.content.alignment = (
            ft.MainAxisAlignment.CENTER if narrow else ft.MainAxisAlignment.START
        )
        hints = [self.label] if narrow else []
        if badge is not None:
            hints.append(badge.hint)
        self.tooltip = ": ".join(hints) or None

        background = theme.PROBLEM_BACKGROUND
        letters = theme.ON_PROBLEM_BACKGROUND
        if badge is not None and not badge.urgent:
            background, letters = theme.SELECTED, None
        self.pill.visible = badge is not None and not narrow
        self.icon.badge = None
        if badge is not None:
            self.count.value = badge_text(badge.count)
            self.count.color = letters
            self.pill.bgcolor = background
            if narrow:
                self.icon.badge = ft.Badge(
                    label=badge_text(badge.count),
                    bgcolor=background,
                    text_color=letters or ft.Colors.ON_SECONDARY_CONTAINER,
                    # Beside the corner of the icon, not over the icon itself.
                    alignment=ft.Alignment.TOP_RIGHT,
                    offset=ft.Offset(6, -8),
                )


class SideMenu(ft.Container):
    """The menu; the entries keep the order they are given in within their group."""

    def __init__(self, entries: list[MenuEntry], narrow: bool = False):
        super().__init__()
        self.entries = entries
        self.narrow = narrow
        self.advanced_open = False
        self.open_label = next(entry.label for entry in entries if entry.opens)
        self.badges: dict[str, Badge] = {}

        self.lines = {
            entry.label: MenuLine(entry.label, entry.icon, entry.on_click)
            for entry in entries
        }
        self.lili_title = ft.Container(
            ft.Text(LILI_TITLE, size=12, color=theme.MUTED),
            padding=ft.Padding.only(left=12, top=10, bottom=2),
        )
        self.advanced_line = MenuLine(
            ADVANCED_TITLE, ft.Icons.EXPAND_MORE, self.toggle_advanced
        )
        heads: dict[str, list[ft.Control]] = {
            DAILY: [],
            LILI: [self.lili_title],
            ADVANCED: [ft.Divider(height=9, color=theme.BORDER), self.advanced_line],
        }
        rows: list[ft.Control] = []
        for group in GROUPS:
            rows += heads[group]
            rows += [self.lines[entry.label] for entry in self._entries_of(group)]
        self.content = ft.Column(
            rows,
            spacing=2,
            scroll=ft.ScrollMode.AUTO,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self.padding = ft.Padding.symmetric(horizontal=6, vertical=6)
        self.border = ft.Border.only(right=ft.BorderSide(1, theme.BORDER))
        self._draw()

    def _entries_of(self, group: str) -> list[MenuEntry]:
        """The entries of one group, in the order they were given."""
        return [entry for entry in self.entries if entry.group == group]

    # ------------------------------------------------------- what may change
    def select(self, label: str) -> None:
        """Mark ``label`` as the open one."""
        self.open_label = label
        self._redraw()

    def set_narrow(self, narrow: bool) -> None:
        """Icons only, or with the names; nothing is sent when it is so already."""
        if narrow != self.narrow:
            self.narrow = narrow
            self._redraw()

    def set_badge(self, label: str, badge: Badge | None) -> None:
        """Put a badge on ``label``, or take it away with ``None``."""
        if badge == self.badges.get(label):
            return
        if badge is None:
            del self.badges[label]
        else:
            self.badges[label] = badge
        self._redraw()

    def toggle_advanced(self) -> None:
        """Fold or unfold "Разширени"."""
        self.advanced_open = not self.advanced_open
        self._redraw()

    # --------------------------------------------------------------- drawing
    def _folded_badge(self) -> Badge | None:
        """What the entries of the folded group have, together."""
        inside = [
            (entry.label, self.badges[entry.label])
            for entry in self._entries_of(ADVANCED)
            if entry.label in self.badges
        ]
        if self.advanced_open or not inside:
            return None
        return Badge(
            sum(badge.count for _label, badge in inside),
            "; ".join(f"{label}: {badge.hint}" for label, badge in inside),
            any(badge.urgent for _label, badge in inside),
        )

    def _draw(self) -> None:
        """Set all that depends on the width, the open entry and the badges."""
        self.width = NARROW_MENU if self.narrow else WIDE_MENU
        self.lili_title.visible = not self.narrow
        advanced = self._entries_of(ADVANCED)
        for entry in self.entries:
            line = self.lines[entry.label]
            line.draw(
                self.narrow,
                entry.label == self.open_label,
                self.badges.get(entry.label),
            )
            line.visible = entry not in advanced or self.advanced_open
        self.advanced_line.icon.icon = (
            ft.Icons.EXPAND_LESS if self.advanced_open else ft.Icons.EXPAND_MORE
        )
        holds_open = any(entry.label == self.open_label for entry in advanced)
        self.advanced_line.draw(
            self.narrow, holds_open and not self.advanced_open, self._folded_badge()
        )

    def _redraw(self) -> None:
        """Draw the menu and send it."""
        self._draw()
        safe_update(self)
