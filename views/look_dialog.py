"""The dialog "Цветове": the main colour of the window and the ones of its parts.

A choice is put on the window and saved at once, so what it looks like is seen on the
real thing and on the small sample at the bottom. "Върни както беше" goes back to the
colours from when the dialog was opened, "Стандартни цветове" to the ones the app came
with. Only colours that read well where they go are offered (``SHADES`` of the theme).
"""

from __future__ import annotations

from collections.abc import Callable

import flet as ft

from state.settings import FOLLOW_MAIN, LOOK, NAMES_MUTED, NAMES_OWN, Settings
from views import theme
from views.ui_utils import close_dialog, open_dialog, safe_update

# The rows with dots: field of the settings -> (what it is, what it changes).
PARTS = {
    "color": ("Основен цвят", "Бутоните и рамките"),
    "background": ("Фон и букви", "Целият прозорец"),
    "lili_color": ("Лили", "Каквото пише Лили"),
    "your_color": ("Ти", "Твоите съобщения"),
    "tabs_color": ("Табове", "Отвореният таб"),
}
# What the dialog changes: the sun and the moon have a button of their own.
FIELDS = (*PARTS, "names_color")
FOLLOW_MAIN_LABEL = "Като основния"
# A dot that is not simply a colour says so with a picture on it, chosen or not: "as the
# main one" is in the very shade of the dot of that colour.
DOT_ICONS = {FOLLOW_MAIN: ft.Icons.LINK, "plain": ft.Icons.TEXT_FIELDS}


def choice_label(field: str, choice: str) -> str:
    """What a choice is called: "Тюркоаз", "Като основния", "По-мек"."""
    if field == "background":
        return theme.GROUNDS[choice].label
    return FOLLOW_MAIN_LABEL if choice == FOLLOW_MAIN else theme.SHADES[choice].label


class LookDialog:
    """See the module. ``change`` saves the fields it is given and recolours the window.

    It returns ``False`` when they were not saved (and has said so); the settings it
    works on are the ones of the app, so the dialog only draws what is in them.
    """

    def __init__(self, page: ft.Page, settings: Settings, change: Callable[..., bool]):
        self.page = page
        self.settings = settings
        self._change = change
        self._before = self._now()
        # field -> colour -> its dot. Made once and changed in place: a dot replaced
        # after each choice would take a click that is on its way with it.
        self.dots: dict[str, dict[str, ft.Container]] = {
            field: {color: self._dot(field, color) for color in LOOK[field][1]}
            for field in PARTS
        }
        # field -> the name of what is chosen, under the title of the row.
        self.chosen = {
            field: ft.Text("", size=12, color=theme.MUTED) for field in PARTS
        }

        self.names_switch = ft.Switch(
            label="Имената в цвета на всеки",
            tooltip="Иначе „Ти“ и „Лили“ над съобщенията са сиви.",
            on_change=self._on_names_change,
        )
        self.rows = ft.Column(
            [self._row(field) for field in PARTS], spacing=10, tight=True
        )
        self.sample = self._sample()
        self.undo_btn = ft.TextButton("Върни както беше", on_click=self._undo)
        self.default_btn = ft.TextButton(
            "Стандартни цветове", on_click=self._use_defaults
        )
        self.dialog = ft.AlertDialog(
            modal=True,
            # A scroll of the dialog, not of the column: that one takes all the height.
            scrollable=True,
            title=ft.Text("Цветове"),
            content=ft.Column(
                [self.rows, self.names_switch, self.sample],
                spacing=14,
                tight=True,
                width=480,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
            actions=[
                self.default_btn,
                self.undo_btn,
                ft.TextButton("Готово", on_click=lambda e: close_dialog(self.dialog)),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )

    def open(self) -> None:
        """Show the dialog and remember the colours of now, for "Върни както беше"."""
        self._before = self._now()
        self._draw()
        open_dialog(self.page, self.dialog)

    # -------------------------------------------------------------- choices
    def _now(self) -> dict[str, str]:
        """The fields the dialog changes, as they are now."""
        return {field: getattr(self.settings, field) for field in FIELDS}

    def _choose(self, **wanted: str) -> None:
        """Change what is different from now; the dialog then shows what is saved."""
        now = self._now()
        wanted = {
            field: value for field, value in wanted.items() if value != now[field]
        }
        if wanted:
            self._change(**wanted)
        self._draw()
        safe_update(self.dialog)

    def _on_names_change(self, e) -> None:
        """The switch "Имената в цвета на всеки"."""
        self._choose(names_color=NAMES_OWN if self.names_switch.value else NAMES_MUTED)

    def _undo(self, e) -> None:
        """ "Върни както беше": as when the dialog was opened."""
        self._choose(**self._before)

    def _use_defaults(self, e) -> None:
        """ "Стандартни цветове", from ``LOOK``."""
        self._choose(**{field: LOOK[field][0] for field in FIELDS})

    # -------------------------------------------------------------- drawing
    def _draw(self) -> None:
        """The dots and the buttons as the settings are now (nothing is sent)."""
        now = self._now()
        for field, dots in self.dots.items():
            self.chosen[field].value = choice_label(field, now[field])
            for choice, dot in dots.items():
                on = choice == now[field]
                dot.border = ft.Border.all(2, ft.Colors.ON_SURFACE) if on else None
                if field == "background":
                    shades = theme.ground_shades(choice, self.settings)
                    dot.bgcolor = shades["surface"]
                    dot.content.color = shades["on_surface"]
                    # Two of them are nearly the colour of the dialog.
                    dot.border = dot.border or ft.Border.all(1, ft.Colors.OUTLINE)
                else:
                    dot.bgcolor = theme.shade(choice, self.settings)
                    dot.content.visible = on or choice in DOT_ICONS
        self.names_switch.value = now["names_color"] == NAMES_OWN
        self.undo_btn.disabled = now == self._before
        self.default_btn.disabled = all(
            value == LOOK[field][0] for field, value in now.items()
        )
        self.your_sample_name.value = self.settings.display_name

    def _row(self, field: str) -> ft.Row:
        """One line: what is coloured, the colour chosen and the dots."""
        title, about = PARTS[field]
        return ft.Row(
            [
                ft.Column(
                    [ft.Text(title, tooltip=about), self.chosen[field]],
                    spacing=0,
                    tight=True,
                    width=120,
                ),
                ft.Row(
                    list(self.dots[field].values()), spacing=8, wrap=True, expand=True
                ),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def _dot(self, field: str, color: str) -> ft.Container:
        """One colour to choose; ``_draw`` gives it its shade and the ring if it is on.

        A background is a longer one, with letters on it.
        """
        ground = field == "background"
        icon = DOT_ICONS.get(color, ft.Icons.CHECK)
        return ft.Container(
            ft.Text("Аа", size=13)
            if ground
            else ft.Icon(icon, size=16, color=ft.Colors.SURFACE),
            width=64 if ground else 28,
            height=28,
            border_radius=14,
            alignment=ft.Alignment.CENTER,
            tooltip=choice_label(field, color),
            on_click=lambda e: self._choose(**{field: color}),
        )

    def _sample(self) -> ft.Container:
        """A tab, a question and an answer, drawn with the roles the chat uses."""
        self.your_sample_name = ft.Text("", size=12, color=theme.YOUR_NAME)
        return ft.Container(
            ft.Column(
                [
                    ft.Row(
                        [
                            ft.Container(
                                ft.Text(
                                    "Чат", color=theme.TAB, weight=ft.FontWeight.W_500
                                ),
                                padding=ft.Padding.only(bottom=4),
                                border=ft.Border.only(
                                    bottom=ft.BorderSide(2, theme.TAB)
                                ),
                            ),
                            ft.Container(
                                ft.Text("Памет", color=theme.MUTED),
                                padding=ft.Padding.only(bottom=6),
                            ),
                        ],
                        spacing=20,
                    ),
                    self._sample_message(
                        self.your_sample_name,
                        "Какво ме чака днес?",
                        theme.YOU,
                        theme.YOU_BUBBLE,
                        ft.CrossAxisAlignment.END,
                    ),
                    self._sample_message(
                        ft.Text("Лили", size=12, color=theme.LILI_NAME),
                        "Две срещи и една сметка за плащане.",
                        theme.LILI,
                        theme.LILI_BUBBLE,
                        ft.CrossAxisAlignment.START,
                    ),
                ],
                spacing=6,
                tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
            padding=12,
            border_radius=8,
            bgcolor=ft.Colors.SURFACE,
            border=ft.Border.all(1, theme.BORDER),
        )

    @staticmethod
    def _sample_message(
        name: ft.Text, text: str, color: str, bubble: str, side: ft.CrossAxisAlignment
    ) -> ft.Column:
        """A message of the sample at the bottom of the dialog."""
        return ft.Column(
            [
                name,
                ft.Container(
                    ft.Text(text, color=color),
                    padding=10,
                    border_radius=10,
                    bgcolor=bubble,
                ),
            ],
            spacing=2,
            tight=True,
            horizontal_alignment=side,
        )
