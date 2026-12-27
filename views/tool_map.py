"""The map of the tools: everything Lili works with, in one list (the backend's P182).

Four groups: the tools of the model, the answers of the code, the steps every message
goes through and what she does by herself. The backend counts the uses from the
passports of the answers and says how a message comes to each and what the review of
the tools found; here is only how it looks. An entry opens to its details, and "Виж
отговорите" shows the answers it took part in (``views/ways.py``).

The functions over ``ToolMapView`` are pure: they turn an entry into sentences.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import flet as ft

from api.client import APIClient
from api.models import MapEntry, MapGroup, ToolMap
from views import theme
from views.answer_way import STATES, TOOL_RESULTS, StateLook, seconds_text
from views.read_tab import LIST_WIDTH, ReadTab, muted, section
from views.timeline import when_label
from views.ui_utils import safe_update

TITLE = "Инструментите на Лили"
ABOUT_TEXT = (
    "Всичко, с което работи: как се стига до него, колко пъти се е включило и какво "
    "показа прегледът му. Инструментите се броят и от по-стария запис. Натисни ред, за "
    "да видиш подробностите."
)
OLD_BACKEND_TEXT = "Бекендът още няма карта — рестартирай го с новия код."
NOTHING_TEXT = "Няма нищо такова."
WAYS_LABEL = "Виж отговорите"

# ``MapEntry.kind`` of the entries that are no step.
TOOL_KIND = "tool"
CODE_KIND = "code"

# ``MapEntry.state``: what the review of the tools says.
REVIEW = {
    "works": StateLook(ft.Icons.CHECK_CIRCLE, theme.OK, "мерено, работи"),
    "weak": StateLook(
        ft.Icons.WARNING_AMBER, theme.ATTENTION, "мерено, има слабо място"
    ),
    "unmeasured": StateLook(ft.Icons.HELP_OUTLINE, theme.FAINT, "не е мерено отделно"),
}
SWITCHED_OFF = StateLook(ft.Icons.POWER_OFF_OUTLINED, theme.FAINT, "изключено")

# How a use ended that the user would want to see: a tool that failed or was called
# wrong, a step that could not do its work.
BAD_ENDS = ("failed", "bad_args")

# The windows of the counts: the choice, its words, its days (``None``: everything).
PERIODS = {
    "all": ("От началото", None),
    "30": ("Последните 30 дни", 30),
    "7": ("Последните 7 дни", 7),
}


def bad_ends(entry: MapEntry) -> int:
    """How many times it did not go well."""
    return sum((entry.results or {}).get(end, 0) for end in BAD_ENDS)


def own_calls(entry: MapEntry) -> int:
    """How many of the counted calls of a tool Lili chose herself.

    The backend counts the answers in which the code required the tool in the first
    round; what is left is hers. The calls from before the passports are not known.
    """
    if entry.kind != TOOL_KIND:
        return 0
    return max(0, sum((entry.results or {}).values()) - (entry.forced or 0))


@dataclass(frozen=True)
class Choice:
    """A filter of the map: its words and which entries it leaves."""

    label: str
    keeps: Callable[[MapEntry], bool]


SHOW_ALL = "all"
CHOICES = {
    SHOW_ALL: Choice("Всичко", lambda entry: True),
    "used": Choice("Ползвани", lambda entry: entry.used > 0),
    "own": Choice("Избрани от нея", lambda entry: own_calls(entry) > 0),
    "unused": Choice("Неползвани", lambda entry: entry.on and not entry.used),
    "failed": Choice("С грешки", lambda entry: bad_ends(entry) > 0),
    "weak": Choice("Със слабо място", lambda entry: entry.state == "weak"),
    "unmeasured": Choice("Немерени", lambda entry: entry.state == "unmeasured"),
    "off": Choice("Изключени", lambda entry: not entry.on),
}


def times_text(count: int) -> str:
    """ "1 път", "12 пъти"."""
    return "1 път" if count == 1 else f"{count} пъти"


def used_line(entry: MapEntry) -> str:
    """How many times and when last: "12 пъти · последно вчера 14:05"."""
    if not entry.used:
        return "още не е ползвано"
    line = times_text(entry.used)
    if entry.last:
        line += f" · последно {when_label(entry.last)}"
    return line


def chosen_line(entry: MapEntry) -> str:
    """Who chose the tool: "сама 9, от кода 1" ("" for what no answer has called)."""
    if entry.kind != TOOL_KIND or not entry.results:
        return ""
    return f"сама {own_calls(entry)}, от кода {entry.forced or 0}"


def look_of(entry: MapEntry) -> StateLook:
    """The mark of an entry; a state this client does not know shows its own name."""
    if not entry.on:
        return SWITCHED_OFF
    return REVIEW.get(entry.state) or StateLook(
        ft.Icons.HELP_OUTLINE, theme.ATTENTION, entry.state
    )


def day_text(day: str) -> str:
    """ "2026-12-23" as "23.12.2026"; what is no date stays as it is."""
    try:
        return f"{date.fromisoformat(day):%d.%m.%Y}"
    except ValueError:
        return day


def measured_line(entry: MapEntry) -> str:
    """When it was measured and what came out; "" for never."""
    if not entry.measured:
        return ""
    line = f"Мерено на {day_text(entry.measured)}"
    return f"{line}: {entry.score}" if entry.score else line


def results_line(entry: MapEntry) -> str:
    """How its uses ended: "Завърши: добре 12, не успя 1" ("" when it is not counted)."""
    if not entry.results:
        return ""
    if entry.kind == TOOL_KIND:
        words = {**TOOL_RESULTS, "ok": "добре"}
    else:
        words = {state: look.word for state, look in STATES.items()}
    ends = sorted(entry.results.items(), key=lambda end: -end[1])
    said = ", ".join(f"{words.get(end, end)} {count}" for end, count in ends)
    line = f"При отговорите: {said}"
    if entry.forced:
        line += f"; кодът я задължи {times_text(entry.forced)}"
    return f"{line}."


def has_ways(entry: MapEntry) -> bool:
    """Whether there are answers to show: a use counted in the passports."""
    if entry.kind == CODE_KIND:
        return entry.used > 0
    if entry.kind == TOOL_KIND:
        return bool(entry.results)
    ends = entry.results or {}
    return ends.get("used", 0) + ends.get("failed", 0) > 0


def map_line(tools: ToolMap) -> str:
    """What was counted: "Преброени 37 отговора от 21.12.2026 · включиха се 41 от 109"."""
    entries = [entry for group in tools.groups for entry in group.entries]
    used = sum(entry.used > 0 for entry in entries)
    line = "Преброен 1 отговор"
    if tools.answers != 1:
        line = f"Преброени {tools.answers} отговора"
    if tools.first:
        line += f" от {tools.first.astimezone():%d.%m.%Y}"
    return f"{line} · включиха се {used} от {len(entries)}"


class ToolMapView(ReadTab):
    """The map with its two choices: the window of the counts and what is shown."""

    TITLE = TITLE
    ABOUT = ABOUT_TEXT
    WHAT = "на картата"
    OLD_BACKEND_TEXT = OLD_BACKEND_TEXT

    def __init__(
        self,
        page: ft.Page,
        api_client: APIClient,
        on_ways: Callable[[MapEntry], None],
    ):
        super().__init__(page, api_client)
        self.on_ways = on_ways
        # The entries that are open: they stay so when the list is drawn again.
        self._open: set[tuple[str, str]] = set()
        self.period = ft.Dropdown(
            label="Период",
            value="all",
            options=[
                ft.DropdownOption(key, label) for key, (label, _d) in PERIODS.items()
            ],
            width=210,
            dense=True,
            on_select=self.on_refresh_click,
        )
        self.choice = ft.Dropdown(
            label="Покажи",
            value=SHOW_ALL,
            options=[
                ft.DropdownOption(key, choice.label) for key, choice in CHOICES.items()
            ],
            width=230,
            dense=True,
            on_select=self._on_choice,
        )
        self.content.controls.insert(
            1,
            ft.Container(
                ft.Row([self.period, self.choice], wrap=True),
                # The names of the two stand on their upper edge.
                padding=ft.Padding.only(top=6),
            ),
        )

    async def fetch(self) -> ToolMap:
        """The map for the period that is chosen."""
        _label, days = PERIODS[self.period.value]
        return await self.api_client.get_tool_map(days)

    def render(self, data: ToolMap) -> tuple[str, list[ft.Control]]:
        """The groups, with the entries the filter leaves."""
        keeps = CHOICES[self.choice.value].keeps
        controls: list[ft.Control] = []
        for group in data.groups:
            controls += self._group(group, [e for e in group.entries if keeps(e)])
        return map_line(data), controls or [muted(NOTHING_TEXT)]

    def _on_choice(self, e) -> None:
        """Another choice needs no request: what was read is drawn again."""
        if self.data is None:
            return
        self.count.value, self.list_column.controls = self.render(self.data)
        safe_update(self, self.count, self.list_column)

    def _group(self, group: MapGroup, shown: list[MapEntry]) -> list[ft.Control]:
        """The heading of a group and its entries; the steps also by their part."""
        if not shown:
            return []
        controls: list[ft.Control] = [
            section(f"{group.title} ({len(shown)})"),
            muted(group.about),
        ]
        part = None
        for entry in shown:
            if entry.part and entry.part != part:
                part = entry.part
                controls.append(ft.Text(part, weight=ft.FontWeight.BOLD))
            controls.append(self._entry(entry))
        return controls

    def _entry(self, entry: MapEntry) -> ft.Container:
        """An entry: its mark, its name, its uses, and the details when it is open."""
        look, key = look_of(entry), (entry.kind, entry.id)
        failed = bad_ends(entry)
        counts = [
            muted(line) for line in (used_line(entry), chosen_line(entry)) if line
        ]
        if failed:
            counts.append(
                ft.Text(f"не успя {times_text(failed)}", size=12, color=theme.PROBLEM)
            )
        return ft.Container(
            ft.ExpansionTile(
                leading=ft.Icon(look.icon, color=look.color, tooltip=look.word),
                title=ft.Text(entry.title),
                subtitle=ft.Row(counts, spacing=12, wrap=True),
                controls=self._details(entry, look),
                controls_padding=ft.Padding.only(left=16, right=16, bottom=12),
                expanded_cross_axis_alignment=ft.CrossAxisAlignment.START,
                expanded=key in self._open,
                dense=True,
                shape=ft.RoundedRectangleBorder(radius=8),
                on_change=lambda e: self._on_open(key, bool(e.data)),
            ),
            width=LIST_WIDTH,
            bgcolor=theme.CARD,
            border_radius=8,
        )

    def _on_open(self, key: tuple[str, str], is_open: bool) -> None:
        """Remember which entries are open: they stay so when the map is read again."""
        (self._open.add if is_open else self._open.discard)(key)

    def _details(self, entry: MapEntry, look: StateLook) -> list[ft.Control]:
        """What an open entry says: the way to it, the counts and what the review
        found.
        """
        lines = [
            (entry.road and f"Как се стига дотук: {entry.road}", None),
            (results_line(entry), None),
            (
                entry.mean_ms and f"Отнема средно {seconds_text(entry.mean_ms)}.",
                None,
            ),
            (measured_line(entry), theme.MUTED),
            (entry.found and f"Намерено и поправено: {entry.found}", theme.MUTED),
            (entry.left and f"Още слабо: {entry.left}", theme.ATTENTION),
            (look.word.capitalize() + "." if not entry.on else "", theme.ATTENTION),
        ]
        controls: list[ft.Control] = [
            ft.Text(line, size=13, color=color, selectable=True)
            for line, color in lines
            if line
        ]
        if has_ways(entry):
            controls.append(
                ft.TextButton(
                    WAYS_LABEL,
                    icon=ft.Icons.ROUTE,
                    on_click=lambda e: self.on_ways(entry),
                )
            )
        return controls or [muted(look.word)]
