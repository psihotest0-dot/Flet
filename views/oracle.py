"""The "Бот" tab: the journal of what the trading bot asked the Oracle.

The bot asks the backend for a verdict on every signal (``APPROVE``, ``VETO`` or
``HOLD``) and the backend writes the question and the answer to a journal. This
tab only reads that journal: it neither calls the bot nor the model. In shadow
mode the bot ignores the verdicts, so the journal is the whole result.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime

import flet as ft

from api.client import APIClient
from api.models import OracleDecision, OracleDecisionPage
from views import theme
from views.ui_utils import PollingTab, error_detail, is_unexpected, safe_update

logger = logging.getLogger(__name__)

PAGE_SIZE = 50
# How often the newest decisions are fetched while the tab is visible.
POLL_INTERVAL = 10.0
# The backend's own pattern for a stock symbol (internal/oracle/request.go); a
# symbol that does not match would only come back as a 400.
SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9./-]{0,14}$")
REASON_WIDTH = 340

STATUS_FAILED = "failed"

# The evaluation of the Oracle is pre-registered in the bot's repo
# (docs/oracle-provider-task.md, section 5): only shadow-mode signals from the
# day the Oracle was switched on count, probes do not, and there is no verdict
# before 30 APPROVE and 30 VETO with a final answer and 80 % availability. The
# availability is about the backend and the model being there: a HOLD is a reply (the
# bot's judge, oracle/judge.py, count()), only a signal with no reply lowers it. A new
# model or prompt starts a new period - change EVALUATION_START then, by hand.
EVALUATION_START = datetime(2026, 11, 6, 16, 0, tzinfo=UTC)
SHADOW_MODE = "shadow"
PROBE_VERSION = "oracle-probe"
FINAL_VERDICTS = ("APPROVE", "VETO")
APPROVE_TARGET = 30
VETO_TARGET = 30
AVAILABILITY_TARGET = 0.8
# The most the backend sends in one page; the progress block reads the journal
# from the newest row back to EVALUATION_START.
PROGRESS_PAGE_SIZE = 200
# What a poll asks for once the counters are built: a few rows are new at most, and
# the read goes on to older pages by itself if all of them are.
PROGRESS_POLL_PAGE_SIZE = 20
PROGRESS_LABEL_WIDTH = 90
PROGRESS_BAR_WIDTH = 260

# Verdict -> (label, colour, what it means).
VERDICTS = {
    "APPROVE": ("APPROVE", theme.OK, "Моделът би пуснал сделката."),
    "VETO": ("VETO", theme.PROBLEM, "Моделът би спрял сделката."),
    "HOLD": (
        "HOLD",
        theme.ATTENTION,
        "Моделът не дава окончателен отговор; ботът може да попита пак, докато "
        "сигналът важи.",
    ),
}
FAILED_VERDICT = (
    "Неуспех",
    theme.ATTENTION,
    "Няма вердикт: заявката към модела не е завършила с годен отговор.",
)

MODES = {
    "shadow": ("сенчест", "Ботът само записва отговора и не го следва."),
    "active": ("активен", "Ботът следва отговора на Oracle."),
}

# Where the verdict of a row that did not reach the model came from (``served_from``) ->
# (label for the "Отговор след" column, what it means).
SERVED = {
    "cache": (
        "от кеша",
        "Моделът не е питан за този ред: вердиктът е на отговор, даден преди малко "
        "за същия сигнал (обикновено на друг контейнер на бота).",
    ),
    "joined": (
        "общ отговор",
        "Моделът не е питан за този ред: заявката е изчакала отговора на същия "
        "сигнал, който вече е бил на път (обикновено от друг контейнер на бота).",
    ),
}

# The programs of the bot that ask (``caller``) -> what each of them is.
CALLERS = {
    "trader": "цикълът на бота със симулирани поръчки",
    "observer": "наблюдателят: следи стотици акции и не пуска поръчки",
    "paper3": "третата книжна сметка: поръчките ѝ следват отговора",
    "fractional": "опитът с части от акции: поръчките му следват отговора",
}

ACTIVE_MODE = "active"

LENGTH_FINISH_REASON = "length"


def verdict_cell(decision: OracleDecision) -> tuple[str, str, str]:
    """``(label, colour, tooltip)`` of the verdict column.

    A failed question has no verdict at all; the label says so instead of
    leaving the cell blank. A word that is not one of the three is shown as it
    came, so a verdict added to the backend later is not hidden.
    """
    if decision.status == STATUS_FAILED:
        return FAILED_VERDICT
    verdict = (decision.verdict or "").strip()
    if verdict in VERDICTS:
        return VERDICTS[verdict]
    return verdict or "—", theme.MUTED, "Непознат вердикт."


def mode_cell(mode: str | None, caller: str | None = None) -> tuple[str, str]:
    """``(label, tooltip)`` of the mode column, with who asked: "активен · paper3".

    An unknown mode and an unknown name are shown as they came; a row without a name
    (from before the bot gave one) has only its mode.
    """
    key = (mode or "").strip()
    label, meaning = MODES.get(key, (key, ""))
    name = (caller or "").strip()
    if not name:
        return label, meaning
    who = f"Пита {name}" + (f": {CALLERS[name]}." if name in CALLERS else ".")
    return (
        " · ".join(part for part in (label, name) if part),
        "\n".join(part for part in (meaning, who) if part),
    )


def format_time(value: datetime | None) -> str:
    """The time of a decision in the reader's own time zone."""
    if value is None:
        return ""
    return value.astimezone().strftime("%d.%m %H:%M:%S")


def format_latency(milliseconds: int | None) -> str:
    """How long the model took: "740 ms", "1.1 s"; empty when it is not known."""
    if milliseconds is None:
        return ""
    if milliseconds < 1000:
        return f"{milliseconds} ms"
    return f"{milliseconds / 1000:.1f} s"


def latency_cell(decision: OracleDecision) -> tuple[str, str]:
    """``(text, tooltip)`` of the "Отговор след" column.

    A row that did not reach the model has no time of its own; saying "0 ms" would
    read as a very fast answer, so it says where its verdict came from. A source the
    tab does not know is shown as it came.
    """
    source = (decision.served_from or "").strip()
    if not source:
        return format_latency(decision.latency_ms), ""
    if source in SERVED:
        return SERVED[source]
    return source, "Моделът не е питан за този ред."


def reason_text(decision: OracleDecision) -> str:
    """What the reason column says: the model's reason, or why there is no verdict."""
    if decision.status == STATUS_FAILED:
        return decision.error or "Неизвестна грешка"
    return decision.reason or ""


def decision_details(decision: OracleDecision) -> str:
    """The tooltip of a row: the ids to find it in the logs, and how it was made."""
    lines = []
    if decision.signal_id:
        lines.append(f"Сигнал: {decision.signal_id}")
    if decision.request_id:
        lines.append(f"Заявка: {decision.request_id}")
    if decision.model:
        lines.append(f"Модел: {decision.model}")
    if decision.prompt_version:
        lines.append(f"Промпт: {decision.prompt_version}")
    if decision.served_from:
        lines.append(
            "Вердиктът е взет от по-ранен отговор на същия сигнал "
            f"({SERVED.get(decision.served_from, (decision.served_from,))[0]}); "
            "моделът не е питан за този ред"
        )
    if decision.attempts:
        lines.append(f"Опити: {decision.attempts}")
    if not decision.served_from and (
        decision.prompt_tokens is not None or decision.completion_tokens is not None
    ):
        lines.append(
            f"Токени: {decision.prompt_tokens or 0} вход, "
            f"{decision.completion_tokens or 0} изход"
        )
    if decision.finish_reason:
        cut = (
            " (отговорът е отрязан)"
            if decision.finish_reason == LENGTH_FINISH_REASON
            else ""
        )
        lines.append(f"Край на отговора: {decision.finish_reason}{cut}")
    if decision.status == STATUS_FAILED and decision.error:
        lines.append(f"Грешка: {decision.error}")
    return "\n".join(lines)


@dataclass(frozen=True)
class Progress:
    """Where the evaluation stands: counts only, never how a trade ended.

    ``asked`` is the number of signals the model was asked about, ``answered``
    those that got a final answer (``APPROVE`` or ``VETO``), ``no_reply`` those whose
    last word is a failed call; the rest were left on ``HOLD``. ``probes_unmarked``
    is true while no row says what version of signal it was, so the probes of the
    first day cannot be told from real signals yet.
    """

    asked: int = 0
    answered: int = 0
    approve: int = 0
    veto: int = 0
    no_reply: int = 0
    probes_unmarked: bool = False
    # Outside the evaluation: signals asked in active mode (the bot's paper container
    # that follows the verdict), and how many of them only had the verdict of the
    # shadow question repeated (none of their rows reached the model).
    active: int = 0
    active_from_shadow: int = 0

    @property
    def availability(self) -> float | None:
        """Share of the signals that got a reply (a ``HOLD`` is one); ``None`` before any."""
        return self.replied / self.asked if self.asked else None

    @property
    def replied(self) -> int:
        """The signals the model said something about: ``APPROVE``, ``VETO`` or ``HOLD``."""
        return self.asked - self.no_reply

    @property
    def reached(self) -> bool:
        """Whether every bar of the pre-registered minimum is met."""
        availability = self.availability
        return (
            self.approve >= APPROVE_TARGET
            and self.veto >= VETO_TARGET
            and availability is not None
            and availability >= AVAILABILITY_TARGET
        )


def count_progress(decisions) -> Progress:
    """Count the journal the way the bot's judge does (``judge-oracle``).

    The unit is the signal, not the question: the model is asked again about a
    ``HOLD`` on every tick. A signal counts once, by its latest *final* answer
    (so ``HOLD`` then ``APPROVE`` is an ``APPROVE``, and a later ``HOLD`` does not
    take a final answer back). Only shadow-mode rows from ``EVALUATION_START``
    count, and the probes (``signal_version`` ``oracle-probe``) do not. A signal
    that never got a final answer still counts as asked; it had no reply only when the
    newest of its rows is a failed call.

    A shadow row that did not reach the model (``served_from``) is the row of a
    signal the bot's active container asked first: its verdict is the one that
    call got, and the signal counts here once, like any other. The active-mode
    rows are counted apart (``active``), outside the evaluation.
    """
    newest: dict[str, OracleDecision] = {}
    final: dict[str, OracleDecision] = {}
    versions_known = False
    # Active-mode signals -> whether one of their rows reached the model.
    active: dict[str, bool] = {}
    for decision in decisions:
        if (
            decision.mode == ACTIVE_MODE
            and decision.signal_id
            and decision.created_at is not None
            and decision.created_at >= EVALUATION_START
            and decision.signal_version != PROBE_VERSION
        ):
            active[decision.signal_id] = active.get(decision.signal_id, False) or (
                not decision.served_from
            )
        if (
            decision.mode != SHADOW_MODE
            or not decision.signal_id
            or decision.created_at is None
            or decision.created_at < EVALUATION_START
        ):
            continue
        if decision.signal_version == PROBE_VERSION:
            versions_known = True
            continue
        if decision.signal_version:
            versions_known = True
        last = newest.get(decision.signal_id)
        if last is None or decision.id > last.id:
            newest[decision.signal_id] = decision
        if decision.status == STATUS_FAILED or decision.verdict not in FINAL_VERDICTS:
            continue
        latest = final.get(decision.signal_id)
        if latest is None or decision.id > latest.id:
            final[decision.signal_id] = decision
    verdicts = [decision.verdict for decision in final.values()]
    return Progress(
        asked=len(newest),
        answered=len(final),
        approve=verdicts.count("APPROVE"),
        veto=verdicts.count("VETO"),
        no_reply=sum(
            1
            for signal_id, last in newest.items()
            if signal_id not in final and last.status == STATUS_FAILED
        ),
        probes_unmarked=bool(newest) and not versions_known,
        active=len(active),
        active_from_shadow=sum(
            1 for reached_model in active.values() if not reached_model
        ),
    )


def active_note_text(progress: Progress) -> str:
    """The line under the counters about the active-mode questions, which they do not count."""
    if not progress.active:
        return "Активен режим (извън оценката): още няма въпроси."
    noun = "сигнал" if progress.active == 1 else "сигнала"
    text = f"Активен режим (извън оценката): {progress.active} {noun}"
    if progress.active_from_shadow:
        text += (
            f", за {progress.active_from_shadow} от тях вердиктът е от сенчестия въпрос"
        )
    return text + "."


class OracleView(PollingTab, ft.Container):
    """The journal of the Oracle: a filterable table, newest decision first."""

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__()
        # ``Control.page`` is read-only and raises until the view is on the page;
        # the page the app was started with is kept under its own name.
        self.page_ref = page
        self.api_client = api_client
        self.expand = True
        self.alignment = ft.Alignment.TOP_CENTER

        # Newest first, like the backend sends them.
        self.decisions: list[OracleDecision] = []
        self._next_before_id = 0
        self._symbol: str | None = None
        # Raised by every full reload. A response that started before a reload
        # (another symbol, the button) belongs to a list that is gone.
        self._generation = 0
        self._loading_more = False
        self._init_polling()
        self._poll_failed = False
        self._progress_failed = False
        # True once the counters were read; until then a poll has to build them.
        self._progress_ready = False
        # Every journal row since EVALUATION_START, by id: the evaluation counts
        # signals, so it needs more than the 50 rows of the table.
        self._progress_rows: dict[int, OracleDecision] = {}
        self._progress_lock = asyncio.Lock()

        self.symbol_field = ft.TextField(
            label="Символ",
            hint_text="напр. AAPL",
            width=150,
            dense=True,
            capitalization=ft.TextCapitalization.CHARACTERS,
            on_submit=self.on_filter_submit,
            on_change=self.on_symbol_change,
        )
        self.filter_btn = ft.IconButton(
            icon=ft.Icons.SEARCH,
            tooltip="Покажи само този символ (празно = всички)",
            on_click=self.on_filter_submit,
        )
        self.refresh_btn = ft.Button(
            "Обнови",
            icon=ft.Icons.REFRESH,
            on_click=self.on_refresh_click,
        )
        self.progress = ft.ProgressRing(
            width=16, height=16, stroke_width=2, visible=False
        )

        self.intro_text = ft.Text(
            "Решенията на Oracle за сигналите на трейдинг бота. "
            "В сенчест режим ботът само записва отговорите и не ги следва.",
            size=12,
            color=theme.MUTED,
        )
        self.approve_bar, self.approve_value, approve_row = self._progress_row(
            "APPROVE"
        )
        self.veto_bar, self.veto_value, veto_row = self._progress_row("VETO")
        self.availability_bar, self.availability_value, availability_row = (
            self._progress_row("Наличност")
        )
        self.progress_status = ft.Text("", size=12)
        self.active_note = ft.Text("", size=12, color=theme.MUTED)
        self.probes_note = ft.Text(
            "Пробните сигнали още не се изключват (бекендът не праща версията на "
            "сигнала) — числата може да са завишени.",
            size=12,
            color=theme.ATTENTION,
            visible=False,
        )
        self.progress_error = ft.Text("", size=12, color=theme.PROBLEM, visible=False)
        self.progress_block = ft.Container(
            content=ft.Column(
                [
                    ft.Text("Към минимума на оценката", weight=ft.FontWeight.BOLD),
                    ft.Text(
                        "От журнала на бекенда: сенчест режим от "
                        f"{EVALUATION_START:%d.%m.%Y %H:%M} UTC, без проби. Присъдата е "
                        "на judge-oracle на бота, не на този панел: тук числата могат да "
                        "са по-високи, защото ботът записва „failed“ след своя таймаут, "
                        "а бекендът го води като „answered“, и защото съдията не брои "
                        "сигналите, питани след срока им.",
                        size=12,
                        color=theme.MUTED,
                    ),
                    approve_row,
                    veto_row,
                    availability_row,
                    self.progress_status,
                    self.active_note,
                    self.probes_note,
                    self.progress_error,
                ],
                spacing=4,
                tight=True,
            ),
            padding=10,
            border_radius=8,
            border=ft.Border.all(1, theme.BORDER),
        )
        self.updated_text = ft.Text("", size=12, color=theme.MUTED)
        self.error_text = ft.Text("", size=12, color=theme.PROBLEM, visible=False)
        self.empty_text = ft.Text("", color=theme.MUTED, visible=False)

        self.data_table = ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("Време")),
                ft.DataColumn(ft.Text("Символ")),
                ft.DataColumn(ft.Text("Вердикт")),
                ft.DataColumn(ft.Text("Причина")),
                ft.DataColumn(ft.Text("Режим")),
                ft.DataColumn(ft.Text("Отговор след")),
            ],
            rows=[],
        )
        self.more_btn = ft.TextButton(
            "Покажи по-стари",
            icon=ft.Icons.EXPAND_MORE,
            visible=False,
            on_click=self.on_more_click,
        )

        self.content = ft.Column(
            controls=[
                ft.Row(
                    [
                        self.symbol_field,
                        self.filter_btn,
                        self.refresh_btn,
                        self.progress,
                    ],
                    alignment=ft.MainAxisAlignment.CENTER,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.intro_text,
                self.progress_block,
                self.updated_text,
                self.error_text,
                ft.Column(
                    [
                        ft.Row(
                            [self.data_table],
                            scroll=ft.ScrollMode.ADAPTIVE,
                            # A scrollable row is as wide as the tab; without this the
                            # table sits at its left edge instead of in the middle.
                            alignment=ft.MainAxisAlignment.CENTER,
                        ),
                        self.empty_text,
                        self.more_btn,
                    ],
                    scroll=ft.ScrollMode.ADAPTIVE,
                    expand=True,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            expand=True,
        )

    # -------------------------------------------------------------- lifecycle
    def _load_job(self):
        """For ``PollingTab``: the table and the progress block."""
        return self.refresh

    def _poll_job(self):
        """For ``PollingTab``: the new decisions, while the tab is seen."""
        return self.poll

    # ----------------------------------------------------------------- events
    async def on_refresh_click(self, e):
        """The button "Обнови"."""
        # What stands in the field is what the table shows: a filter that was kept
        # after its text was deleted would make "Обнови" look broken.
        if not self._apply_symbol_field():
            return
        await self.refresh()

    async def on_filter_submit(self, e):
        """Enter in the field, or the search button: show only that symbol."""
        if not self._apply_symbol_field():
            return
        await self.load()

    async def on_symbol_change(self, e):
        """Emptying the field is "every symbol": there is no need to press search for it.

        Typing a symbol does not ask the backend on every key; that waits for Enter
        or the search button.
        """
        if (self.symbol_field.value or "").strip():
            return
        self.symbol_field.error = None
        safe_update(self, self.symbol_field)
        if self._symbol is not None:
            self._symbol = None
            await self.load()

    def _apply_symbol_field(self) -> bool:
        """Make the field the filter. ``False`` (and a complaint) if it is not a symbol."""
        symbol = (self.symbol_field.value or "").strip().upper()
        if symbol and not SYMBOL_PATTERN.match(symbol):
            self.symbol_field.error = "Невалиден символ (напр. AAPL, BRK.B)"
            safe_update(self, self.symbol_field)
            return False
        self.symbol_field.error = None
        self.symbol_field.value = symbol
        safe_update(self, self.symbol_field)
        self._symbol = symbol or None
        return True

    async def on_more_click(self, e):
        """The button "Покажи по-стари"."""
        await self.load_more()

    # ------------------------------------------------------------------- data
    async def refresh(self, *_args):
        """Read the whole tab again: the table and the progress block."""
        await asyncio.gather(self.load(), self.refresh_progress(rebuild=True))

    async def load(self, *_args):
        """Read the newest page again for the current symbol and start the list over."""
        self._generation += 1
        generation = self._generation
        self._loading_more = False
        self._set_loading(True)
        try:
            page = await self.api_client.list_oracle_decisions(
                limit=PAGE_SIZE, symbol=self._symbol
            )
        except Exception as ex:
            if generation == self._generation:
                logger.error(
                    "Failed to load the Oracle journal: %s",
                    ex,
                    exc_info=is_unexpected(ex),
                )
                self._set_error(f"Грешка при зареждане на журнала: {error_detail(ex)}")
                # An older page that was on its way belonged to the reload that failed;
                # the list on screen stays, and so must its button.
                self.more_btn.disabled = False
                safe_update(self, self.more_btn)
            return
        finally:
            if generation == self._generation:
                self._set_loading(False)

        if generation != self._generation:
            return
        self._show_first_page(page)

    async def load_more(self, *_args):
        """Add the page of older decisions after the ones on screen."""
        if self._loading_more or not self._next_before_id:
            return
        generation = self._generation
        self._loading_more = True
        self.more_btn.disabled = True
        safe_update(self, self.more_btn)
        try:
            page = await self.api_client.list_oracle_decisions(
                limit=PAGE_SIZE, before_id=self._next_before_id, symbol=self._symbol
            )
        except Exception as ex:
            if generation == self._generation:
                logger.error(
                    "Failed to load older Oracle decisions: %s",
                    ex,
                    exc_info=is_unexpected(ex),
                )
                self._set_error(f"Грешка при зареждане на журнала: {error_detail(ex)}")
            return
        finally:
            if generation == self._generation:
                self._loading_more = False
                self.more_btn.disabled = False
                safe_update(self, self.more_btn)

        if generation != self._generation:
            return
        known = {decision.id for decision in self.decisions}
        self.decisions.extend(d for d in page.decisions if d.id not in known)
        self._next_before_id = page.next_before_id
        self._show_loaded()

    async def poll(self, *_args):
        """Bring the new decisions every ``POLL_INTERVAL`` seconds while the tab is
        open."""
        while self._polling:
            await asyncio.sleep(POLL_INTERVAL)
            if not self._polling:
                break
            try:
                saw_new_rows = await self.refresh_newest()
                # With no symbol the table shows the very journal the counters
                # count, so a table with nothing new says the counters have nothing
                # new either: that poll is one request, not two. A symbol filter
                # hides the rows of the others, so there the counters are asked.
                if (
                    saw_new_rows
                    or self._symbol is not None
                    or self._progress_failed
                    or not self._progress_ready
                ):
                    await self.refresh_progress()
            except Exception as ex:
                # One line when it starts to fail, not one per poll while the
                # backend is down; the tab itself says that it is stale.
                if not self._poll_failed:
                    logger.warning(
                        "Could not refresh the Oracle journal: %s",
                        ex,
                        exc_info=is_unexpected(ex),
                    )
                self._poll_failed = True
                self._set_error(f"Журналът не може да се обнови: {error_detail(ex)}")
            else:
                self._poll_failed = False

    async def refresh_newest(self) -> bool:
        """Put the decisions that arrived since the last look on top of the list.

        Older pages the reader has opened stay where they are. If a whole page of
        new decisions arrived, the list would have a hole between them and the
        old ones, so it starts over from the newest page instead.

        Returns whether there were new decisions (``False`` also for an answer
        that belongs to a list that is gone).
        """
        generation = self._generation
        page = await self.api_client.list_oracle_decisions(
            limit=PAGE_SIZE, symbol=self._symbol
        )
        if generation != self._generation:
            return False

        newest = self.decisions[0].id if self.decisions else 0
        fresh = [d for d in page.decisions if d.id > newest]
        if not fresh:
            # Nothing new, but the backend answered: the tab is not stale any more.
            self._set_error(None)
            self._touch()
            return False

        if not self.decisions or (
            len(fresh) == len(page.decisions) and page.next_before_id
        ):
            self._show_first_page(page)
            return True

        self.decisions = fresh + self.decisions
        self._show_loaded()
        return True

    async def refresh_progress(self, rebuild: bool = False):
        """Bring the evaluation counters up to date.

        ``rebuild`` reads the journal back to ``EVALUATION_START``; otherwise only
        the rows newer than the newest one already known are read. A failure is
        shown in the block (the old numbers stay) and never raised: the table has
        its own error line.
        """
        async with self._progress_lock:
            newest = (
                0 if rebuild or not self._progress_rows else max(self._progress_rows)
            )
            # Building the counters reads back to EVALUATION_START in big pages;
            # keeping them up to date asks for a few rows.
            page_size = PROGRESS_PAGE_SIZE if newest == 0 else PROGRESS_POLL_PAGE_SIZE
            try:
                fresh = await self._read_journal_since(newest, page_size)
            except Exception as ex:
                if not self._progress_failed:
                    logger.warning(
                        "Could not read the Oracle journal for the counters: %s",
                        ex,
                        exc_info=is_unexpected(ex),
                    )
                self._progress_failed = True
                self.progress_error.value = (
                    f"Броячите не могат да се обновят: {error_detail(ex)}"
                )
                self.progress_error.visible = True
                safe_update(self, self.progress_error)
                return
            self._progress_failed = False
            self._progress_ready = True
            if rebuild:
                self._progress_rows = {}
            self._progress_rows.update({decision.id: decision for decision in fresh})
            self.progress_error.visible = False
            self._show_progress(count_progress(self._progress_rows.values()))

    async def _read_journal_since(
        self, newest_known_id: int, page_size: int = PROGRESS_PAGE_SIZE
    ) -> list[OracleDecision]:
        """The journal rows after ``newest_known_id`` and not before ``EVALUATION_START``.

        Pages of ``page_size`` rows; the read goes on to the older page while every
        row of the last one was still new.
        """
        rows: list[OracleDecision] = []
        before_id: int | None = None
        while True:
            page = await self.api_client.list_oracle_decisions(
                limit=page_size, before_id=before_id
            )
            for decision in page.decisions:
                if decision.id <= newest_known_id or (
                    decision.created_at is not None
                    and decision.created_at < EVALUATION_START
                ):
                    return rows
                rows.append(decision)
            next_id = page.next_before_id
            # A page id that does not go back would read the same page forever.
            if not next_id or (before_id is not None and next_id >= before_id):
                return rows
            before_id = next_id

    # ----------------------------------------------------------------- screen
    @staticmethod
    def _progress_row(label: str) -> tuple[ft.ProgressBar, ft.Text, ft.Row]:
        """One line of the progress block: what is counted, a bar and a number."""
        bar = ft.ProgressBar(value=0, width=PROGRESS_BAR_WIDTH, color=theme.ACCENT)
        value = ft.Text("", size=12)
        row = ft.Row(
            [ft.Text(label, width=PROGRESS_LABEL_WIDTH), bar, value],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        return bar, value, row

    def _show_progress(self, progress: Progress) -> None:
        """Draw the counters. Only counts - never how a vetoed trade ended."""
        for bar, value, count, target in (
            (self.approve_bar, self.approve_value, progress.approve, APPROVE_TARGET),
            (self.veto_bar, self.veto_value, progress.veto, VETO_TARGET),
        ):
            bar.value = min(count / target, 1)
            bar.color = theme.OK if count >= target else theme.ACCENT
            value.value = f"{count} / {target}"

        availability = progress.availability
        if availability is None:
            self.availability_bar.value = 0
            self.availability_bar.color = theme.ACCENT
            self.availability_value.value = "още няма сигнали"
        else:
            self.availability_bar.value = availability
            self.availability_bar.color = (
                theme.OK if availability >= AVAILABILITY_TARGET else theme.ATTENTION
            )
            self.availability_value.value = (
                f"{availability * 100:.0f} % (отговор за {progress.replied} от "
                f"{progress.asked} сигнала) · цел поне {AVAILABILITY_TARGET * 100:.0f} %"
            )

        self.progress_status.value = (
            "Минимумът е достигнат; присъда дава judge-oracle на бота."
            if progress.reached
            else "Под минимума няма присъда: събирането продължава."
        )
        self.active_note.value = active_note_text(progress)
        self.probes_note.visible = progress.probes_unmarked
        safe_update(
            self,
            self.approve_bar,
            self.approve_value,
            self.veto_bar,
            self.veto_value,
            self.availability_bar,
            self.availability_value,
            self.progress_status,
            self.active_note,
            self.probes_note,
            self.progress_error,
        )

    def _show_first_page(self, page: OracleDecisionPage) -> None:
        """Start the list over with ``page``, the newest one."""
        self.decisions = list(page.decisions)
        self._next_before_id = page.next_before_id
        # A "Покажи по-стари" still on its way must not leave the button off for the new
        # list: after a reload its answer is dropped, and a click while it is still
        # coming is ignored (``_loading_more``).
        self.more_btn.disabled = False
        self._show_loaded()

    def _show_loaded(self) -> None:
        """Draw ``self.decisions`` and everything around the table."""
        self._poll_failed = False
        self._set_error(None)
        self.update_table()
        self.more_btn.visible = bool(self._next_before_id)
        if self.decisions:
            self.empty_text.visible = False
        else:
            self.empty_text.value = (
                f"Няма решения за {self._symbol}."
                if self._symbol
                else "Още няма решения. Журналът се пълни, когато ботът пита Oracle."
            )
            self.empty_text.visible = True
        self._touch(self.more_btn, self.empty_text, self.data_table)

    def _touch(self, *dirty: ft.Control) -> None:
        """Say when the tab was read last, and send that with ``dirty``."""
        self.updated_text.value = f"Обновено в {datetime.now():%H:%M:%S}"
        safe_update(self, self.updated_text, *dirty)

    def _set_loading(self, loading: bool) -> None:
        """The wheel while the table is being read."""
        self.progress.visible = loading
        safe_update(self, self.progress)

    def _set_error(self, message: str | None) -> None:
        """The red line over the table; ``None`` hides it."""
        self.error_text.value = message or ""
        self.error_text.visible = bool(message)
        safe_update(self, self.error_text)

    def update_table(self) -> None:
        """Draw a row for each decision; no update is sent."""
        self.data_table.rows = [self._row(decision) for decision in self.decisions]

    def _row(self, decision: OracleDecision) -> ft.DataRow:
        """One decision; the reason is plain text, for a model that read news wrote it."""
        label, color, meaning = verdict_cell(decision)
        details = decision_details(decision)
        verdict = ft.Text(
            label,
            color=color,
            weight=ft.FontWeight.BOLD,
            tooltip=f"{meaning}\n{details}" if details else meaning,
        )
        reason = reason_text(decision)
        reason_cell = ft.Text(
            reason,
            width=REASON_WIDTH,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
            color=theme.ATTENTION if decision.status == STATUS_FAILED else None,
            tooltip=reason or None,
        )
        mode_label, mode_meaning = mode_cell(decision.mode, decision.caller)
        latency_text, latency_meaning = latency_cell(decision)
        return ft.DataRow(
            cells=[
                ft.DataCell(ft.Text(format_time(decision.created_at))),
                ft.DataCell(ft.Text(decision.symbol or "")),
                ft.DataCell(verdict),
                ft.DataCell(reason_cell),
                ft.DataCell(ft.Text(mode_label, tooltip=mode_meaning or None)),
                ft.DataCell(
                    ft.Text(
                        latency_text,
                        italic=bool(decision.served_from),
                        tooltip=latency_meaning or None,
                    )
                ),
            ]
        )
