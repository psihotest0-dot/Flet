"""The map of an answer: every step the message met on the server (backend P174).

The backend keeps a passport of each answer - names and numbers, no text. The words of
a step come from it, so a step added there shows here with nothing to change; what is
known by hand is only how a state and a result look. The functions over ``WayMap`` are
pure: they turn the numbers into sentences.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import flet as ft

from api.errors import APIError
from api.models import AnswerMistake, AnswerWay, WayFact, WayRound, WayStep, WayTool
from views import theme
from views.timeline import full_label
from views.ui_utils import (
    close_dialog,
    describe_error,
    is_unexpected,
    open_dialog,
    safe_update,
    show_snackbar,
)

logger = logging.getLogger(__name__)

WAY_TITLE = "Пътят на отговора"
ONLY_USED_LABEL = "Само това, което се включи"
MISTAKE_LABEL = "Тук сбърка"
MISTAKE_WHAT_TEXT = "Какво сбърка?"
MISTAKE_KIND_TEXT = "Какво беше съобщението ти?"
MISTAKE_HINT = "Записва се веднага; второ натискане го маха."
MISTAKE_GONE_TEXT = "Този отговор вече го няма (заменен или изтрит)."
MISTAKE_FAILED_TEXT = "Отбелязването не се запази."

# Keeps the mark of an answer (what, kind) and tells whether it was kept.
Marker = Callable[[str, str], Awaitable[bool]]


@dataclass(frozen=True)
class StateLook:
    """How a state of a step looks: its mark, the colour of the mark, and its word."""

    icon: ft.IconData
    color: str
    word: str


# ``WayStep.state``. The word of a step that did its work is only a tooltip: the
# mark says it.
STATES = {
    "used": StateLook(ft.Icons.CHECK_CIRCLE, theme.OK, "включи се"),
    "no": StateLook(ft.Icons.REMOVE_CIRCLE_OUTLINE, theme.FAINT, "нямаше работа"),
    "failed": StateLook(ft.Icons.ERROR_OUTLINE, theme.PROBLEM, "не успя"),
    "skipped": StateLook(ft.Icons.SKIP_NEXT, theme.FAINT, "не се стигна дотам"),
    "off": StateLook(ft.Icons.POWER_OFF_OUTLINED, theme.FAINT, "изключена"),
}
# The states of a step that took part: what is left when the rest is hidden.
TOOK_PART = {"used", "failed"}

# ``WayTool.result``; nothing is written for a call that went well.
TOOL_RESULTS = {
    "ok": "",
    "refused": "отказано",
    "failed": "не успя",
    "bad_args": "сгрешена заявка",
    "duplicate": "повторена, не се изпълни",
}

# ``WayRound.end`` that is worth a word; "stop" and "tool_calls" are the usual ones.
ROUND_ENDS = {
    "length": "стигна тавана на дължината",
    "silent": "замълча",
    "runaway": "зацикли",
    "error": "прекъсна с грешка",
}


def seconds_text(ms: int) -> str:
    """A time in words: "под 0,1 сек", "1,4 сек", "1 мин 5 сек"."""
    if ms < 100:
        return "под 0,1 сек"
    # To the tenth first, so that 59 960 ms is a minute and not "60,0 сек".
    tenths = round(ms / 100)
    if tenths < 600:
        return f"{tenths // 10},{tenths % 10} сек"
    minutes, seconds = divmod(round(ms / 1000), 60)
    return f"{minutes} мин {seconds} сек"


def time_line(way: AnswerWay) -> str:
    """How long the answer took, and where the time went when a model wrote it."""
    text = f"Отговорът отне {seconds_text(way.whole_ms)}"
    if way.rounds:
        text += f": подготовка {seconds_text(way.prepare_ms)}"
        if way.first_text_ms:
            text += f", първите думи след {seconds_text(way.first_text_ms)}"
    return text + "."


def writer_line(way: AnswerWay) -> str:
    """Who gave the answer: the code (and which answer of it) or the model; "" if unknown."""
    if way.code:
        titles = (
            step.what_title
            for part in way.parts
            for step in part.steps
            if step.what == way.code
        )
        return f"Отговори кодът, без модел: {next(titles, None) or way.code}."
    return f"Писа го {way.model}." if way.model else ""


def facts_line(way: AnswerWay) -> str:
    """What was special about the message, "" for a plain one."""
    titles = [fact.title for fact in way.facts or []]
    return f"При това съобщение: {', '.join(titles)}." if titles else ""


def version_line(way: AnswerWay) -> str:
    """When the answer was given and by which version of the server."""
    commit = way.version.commit[:7]
    text = full_label(way.at)
    if commit:
        text += f" · версия на сървъра {commit}"
        if way.version.uncommitted:
            text += " с незаписани промени"
    return text


def count_line(way: AnswerWay) -> str:
    """How many of the steps took part."""
    steps = [step for part in way.parts for step in part.steps]
    took_part = sum(step.state in TOOK_PART for step in steps)
    return f"Включиха се {took_part} от {len(steps)} стъпки."


def step_text(step: WayStep) -> str:
    """A step in one line: its name, what it chose, how many things and how long."""
    text = step.title
    if chosen := step.what_title or step.what:
        text += f": {chosen}"
    if step.n:
        text += f" ({step.n})"
    if step.ms:
        text += f" – {seconds_text(step.ms)}"
    return text


def state_look(state: str) -> StateLook:
    """The look of ``state``; one this client does not know yet shows its own name."""
    return STATES.get(state) or StateLook(ft.Icons.HELP_OUTLINE, theme.ATTENTION, state)


def tool_text(tool: WayTool) -> str:
    """A call of a tool: its name, its time and - if it did not go well - how it ended."""
    text = f"{tool.title} – {seconds_text(tool.ms)}"
    result = TOOL_RESULTS.get(tool.result, tool.result)
    return f"{text}, {result}" if result else text


def round_text(number: int, asked: WayRound, names: dict[str, str]) -> str:
    """One request to the model: its time, its tokens, what it called and how it ended.

    ``names`` are the names of the tools by their id.
    """
    pieces = [seconds_text(asked.ms)]
    if asked.thinking:
        pieces.append("с мислене")
    if asked.tokens_in:
        pieces.append(f"прочете {asked.tokens_in} токена")
    if asked.tokens_out:
        pieces.append(f"написа {asked.tokens_out}")
    if asked.calls:
        called = ", ".join(names.get(name, name) for name in asked.calls)
        pieces.append(f"поиска: {called}")
    if asked.end in ROUND_ENDS:
        pieces.append(ROUND_ENDS[asked.end])
    return f"{number}. {', '.join(pieces)}"


def read_line(mistake: AnswerMistake) -> str:
    """What the server took the message for, "" when it did not read its kind."""
    titles = {kind.id: kind.title for kind in mistake.kinds}
    read = titles.get(mistake.read_kind, mistake.read_kind)
    return f"Лили го взе за: {read}." if read else ""


def mistake_marker(page: ft.Page | None, api_client, message_id: str) -> Marker:
    """The :data:`Marker` of an answer: a failure is said on the page."""

    async def mark(what: str, kind: str) -> bool:
        try:
            await api_client.mark_mistake(message_id, what, kind)
        except Exception as ex:
            if isinstance(ex, APIError) and ex.status == 404:
                logger.info("The answer %s is gone; not marked.", message_id[:8])
                show_snackbar(page, MISTAKE_GONE_TEXT)
                return False
            logger.error(
                "Failed to mark answer %s: %s",
                message_id[:8],
                ex,
                exc_info=is_unexpected(ex),
            )
            show_snackbar(page, f"{MISTAKE_FAILED_TEXT} {describe_error(ex)}")
            return False
        return True

    return mark


class MistakeBox(ft.Column):
    """ "Тук сбърка": what was wrong in the answer and what the message really was.

    One choice of each row, kept at once. The rows are closed until the button is
    pressed, unless the answer is marked already.
    """

    def __init__(self, mistake: AnswerMistake, mark: Marker):
        super().__init__(spacing=6, tight=True)
        self.mistake = mistake
        self.mark = mark
        self._marking = False
        self.button = ft.TextButton(
            MISTAKE_LABEL, icon=ft.Icons.FLAG_OUTLINED, on_click=self._on_open
        )
        self.whats = self._chips(mistake.whats, "what")
        self.kinds = self._chips(mistake.kinds, "kind")
        self.rows = ft.Column(
            [
                ft.Text(MISTAKE_WHAT_TEXT, size=13),
                self.whats,
                ft.Text(
                    " ".join(filter(None, (MISTAKE_KIND_TEXT, read_line(mistake)))),
                    size=13,
                ),
                self.kinds,
                ft.Text(MISTAKE_HINT, size=11, color=theme.MUTED),
            ],
            spacing=6,
            tight=True,
            visible=bool(mistake.what or mistake.kind),
        )
        self.controls = [self.button, self.rows]

    def _chips(self, choices: list[WayFact], field: str) -> ft.Row:
        """One line of choices; the one that is kept is marked."""
        chosen = getattr(self.mistake, field)
        return ft.Row(
            [
                ft.Chip(
                    label=ft.Text(choice.title, size=12),
                    data=choice.id,
                    selected=choice.id == chosen,
                    on_select=lambda e, id=choice.id: self.choose(field, id),
                )
                for choice in choices
            ],
            wrap=True,
            spacing=6,
            run_spacing=6,
        )

    def _on_open(self, e) -> None:
        """The button "Тук сбърка" shows the choices and hides them."""
        self.rows.visible = not self.rows.visible
        safe_update(self, self.rows)

    async def choose(self, field: str, choice: str) -> None:
        """Keep ``choice`` for ``field`` ("what" or "kind"); the chosen one again goes."""
        if not self._marking:
            self._marking = True
            new = "" if getattr(self.mistake, field) == choice else choice
            marked = self.mistake.model_copy(update={field: new})
            try:
                if await self.mark(marked.what, marked.kind):
                    self.mistake = marked
            finally:
                self._marking = False
        # A chip has drawn its own press already: what is kept decides how it looks.
        for row, chosen in (
            (self.whats, self.mistake.what),
            (self.kinds, self.mistake.kind),
        ):
            for chip in row.controls:
                chip.selected = chip.data == chosen
        safe_update(self, self.whats, self.kinds)


class WayMap(ft.Column):
    """The whole map of an answer; a switch leaves only the steps that took part.

    The dialog of the chat and the tab "Карти" show it. With ``mark`` it has the button
    "Тук сбърка".
    """

    def __init__(self, way: AnswerWay, mark: Marker | None = None, **column):
        super().__init__(scroll=ft.ScrollMode.AUTO, spacing=8, **column)
        self.way = way
        self.mistake_box = (
            MistakeBox(way.mistake, mark) if way.mistake and mark else None
        )
        self.only_used = ft.Switch(
            label=ONLY_USED_LABEL, value=False, on_change=self._on_switch
        )
        self.steps = ft.Column(spacing=4)
        head = [
            ft.Text(line, selectable=True)
            for line in (time_line(way), writer_line(way), facts_line(way))
            if line
        ]
        self.controls = [
            *head,
            *([self.mistake_box] if self.mistake_box else []),
            ft.Text(count_line(way), color=theme.MUTED),
            self.only_used,
            self.steps,
            *self._work(),
            ft.Text(version_line(way), size=11, color=theme.MUTED, selectable=True),
        ]
        self._draw_steps()

    def _work(self) -> list[ft.Control]:
        """The calls of tools and the requests to the model, each under its heading."""
        tools, rounds = self.way.tools or [], self.way.rounds or []
        names = {tool.name: tool.title for tool in tools}
        controls: list[ft.Control] = []
        if tools:
            controls.append(_heading("Инструментите един по един"))
            controls += [ft.Text(tool_text(tool), size=13) for tool in tools]
        if rounds:
            controls.append(_heading("Питанията към модела"))
            controls += [
                ft.Text(round_text(number, asked, names), size=13)
                for number, asked in enumerate(rounds, start=1)
            ]
        return controls

    def _draw_steps(self) -> None:
        """Fill the list by the switch; a part with nothing to show has no heading."""
        controls: list[ft.Control] = []
        for part in self.way.parts:
            steps = [
                step
                for step in part.steps
                if not self.only_used.value or step.state in TOOK_PART
            ]
            if steps:
                controls.append(_heading(part.title))
                controls += [_step_row(step) for step in steps]
        self.steps.controls = controls

    def _on_switch(self, e) -> None:
        """The switch "Само това, което се включи"."""
        self._draw_steps()
        safe_update(self, self.steps)


class AnswerWayDialog:
    """The dialog with the map of one answer, over the chat."""

    def __init__(
        self, page: ft.Page | None, way: AnswerWay, mark: Marker | None = None
    ):
        self.page_ref = page
        self.map = WayMap(way, mark, height=520, width=620)
        self.dialog = ft.AlertDialog(
            title=ft.Text(WAY_TITLE),
            content=self.map,
            actions=[
                ft.TextButton("Затвори", on_click=lambda e: close_dialog(self.dialog))
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )

    def open(self) -> None:
        """Show the dialog on the page."""
        open_dialog(self.page_ref, self.dialog)


def _heading(text: str) -> ft.Text:
    """The title of a part of the map."""
    return ft.Text(text, weight=ft.FontWeight.BOLD)


def _step_row(step: WayStep) -> ft.Row:
    """The mark of the state, the step, and the word of a state other than "used"."""
    look = state_look(step.state)
    took_part = step.state in TOOK_PART
    controls: list[ft.Control] = [
        ft.Icon(look.icon, size=16, color=look.color, tooltip=look.word),
        ft.Text(
            step_text(step),
            size=13,
            color=None if took_part else theme.MUTED,
            expand=True,
        ),
    ]
    if step.state != "used":
        controls.append(ft.Text(look.word, size=11, color=look.color))
    return ft.Row(controls, spacing=8)
