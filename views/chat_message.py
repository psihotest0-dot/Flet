"""One message of the chat: its text, sources, proposals and buttons (P33).

``ChatView`` makes one ``ChatMessage`` for every message of the conversation and
feeds it the streamed text. What the model wrote passes ``disarm_images`` before it
is drawn (P20); the sources panel gets its strings from ``views.sources``.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

import flet as ft

from api.client import APIClient
from api.errors import APIError
from api.models import Proposal
from state.settings import DEFAULT_DISPLAY_NAME
from views import theme
from views.answer_way import AnswerWayDialog
from views.links import WEB_PREFIXES, link_host, link_question
from views.markdown_safety import disarm_images
from views.proposals import ProposalCard
from views.sources import as_source, source_details, source_snippet, source_title
from views.timeline import when_label
from views.ui_utils import (
    COPY_FAILED_TEXT,
    close_dialog,
    confirm_dialog,
    copy_text,
    describe_error,
    is_mounted,
    is_unexpected,
    open_dialog,
    open_url,
    safe_update,
    show_snackbar,
)

logger = logging.getLogger(__name__)

# Under an answer that "Спри" cut off. The backend keeps only a complete answer, so
# after a reload this one is gone and its question waits for a new one.
STOPPED_NOTE = (
    "Спряно. Недописаният отговор не се запазва — „Опитай отново“ го пише наново."
)
# Before the memories a planned answer used (``remembered`` of the backend).
REMEMBERED_PREFIX = "Лили си спомни: "
# The buttons under an answer that waits for "да" or "не" (``event: awaits_yes``, Ф1),
# and exactly what each sends as the next message: the words the server waits for.
YES_BUTTON, YES_WORD = "Да", "да"
NO_BUTTON, NO_WORD = "Не", "не"
# Under the last answer from passages of the books (Ф4, backend P121): the next message
# asks for what comes next in the same book. "още", not "продължи": the server also takes
# "продължи" for a yes to its task (internal/agent/task_run.go), "още" means only more.
MORE_BUTTON, MORE_WORD = "Още от книгата", "още"
# The ``source_type`` of a passage of a book (search_documents); a memory or a concept
# is not one, and "още" after them reads nothing on.
BOOK_SOURCE_TYPES = {"text", "ocr"}
# 👍/👎 over an answer (P167): data for the tone adapter (P162). A press of the chosen one
# again takes the rating back.
THUMB_UP_TIP, THUMB_DOWN_TIP = "Добър отговор", "Лош отговор"
RATING_BACK_TIP = "Махни оценката"
RATING_GONE_TEXT = (
    "Този отговор вече го няма (заменен или изтрит) — презареди разговора."
)
RATING_FAILED_TEXT = "Оценката не е записана."
# The map of the answer (backend P174): the steps its message went through.
WAY_TIP = "Как стигна до този отговор"
WAY_MISSING_TEXT = (
    "За този отговор няма записан път: даден е, преди сървърът да ги пази, "
    "или вече го няма."
)
WAY_FAILED_TEXT = "Пътят на отговора не можа да се зареди."


class ChatMessage(ft.Column):
    """A component representing a single chat message in the UI."""

    def __init__(
        self,
        role: str,
        text: str,
        sources: list | None = None,
        page: ft.Page | None = None,
        on_regenerate: callable | None = None,
        api_client: APIClient | None = None,
        user_name: str = DEFAULT_DISPLAY_NAME,
        created_at: datetime | None = None,
        remembered: list[str] | None = None,
        on_answer: Callable[[ChatMessage, str], Awaitable[None]] | None = None,
        message_id: str | None = None,
        rating: int | None = None,
        noted: str | None = None,
    ):
        super().__init__()
        # The id of the stored message: an answer can be rated only with one (a streamed
        # answer gets it when the turn has ended, ``set_message_id``).
        self.message_id = message_id
        self.rating = rating or 0
        self._rating_busy = False
        self._way_busy = False
        # What was sent, when this answer failed or was stopped (``chat_turns.FailedTurn``).
        self.failed_turn = None
        # What a "Да" / "Не" button under this answer does: ``on_answer(self, word)``.
        self.on_answer = on_answer
        self.role = role
        # When the message was written; ``None`` when that is not known (it is then
        # not shown, rather than guessed).
        self.created_at = created_at
        self.api_client = api_client
        self.text_value = text
        self.sources = sources or []
        self.page_ref = page
        self.on_regenerate = on_regenerate
        # The line of the chat list that holds this message; the chat sets it when it
        # adds the message, and takes the message out of the list by it.
        self.row: ft.Row | None = None
        self.spacing = 2
        self.horizontal_alignment = (
            ft.CrossAxisAlignment.END if role == "user" else ft.CrossAxisAlignment.START
        )

        self.text_color = theme.YOU if role == "user" else theme.LILI
        self.sender_name = user_name if role == "user" else "Лили"
        self.bgcolor = theme.YOU_BUBBLE if role == "user" else theme.LILI_BUBBLE

        self.md = ft.Markdown(
            value=self._shown(self.text_value),
            selectable=True,
            extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
            code_theme=theme.code_theme(page),
            on_tap_link=self._open_link,
            md_style_sheet=ft.MarkdownStyleSheet(
                p_text_style=ft.TextStyle(color=self.text_color),
            ),
        )

        self.msg_container = ft.Container(
            content=self.md,
            padding=10,
            border_radius=10,
            bgcolor=self.bgcolor,
        )

        self.sender_label = ft.Text(
            value=self.sender_name,
            size=12,
            color=theme.YOUR_NAME if role == "user" else theme.LILI_NAME,
        )

        self.copy_btn = ft.IconButton(
            icon=ft.Icons.COPY,
            icon_size=14,
            tooltip="Копирай",
            on_click=self.copy_to_clipboard,
        )

        self.time_label = ft.Text(
            when_label(created_at) if created_at else "",
            size=11,
            color=theme.FAINT,
            visible=created_at is not None,
        )

        top_controls = [self.sender_label, self.time_label, self.copy_btn]
        if role != "user":
            self.regenerate_btn = ft.IconButton(
                icon=ft.Icons.REFRESH,
                icon_size=14,
                tooltip="Опитай отново",
                on_click=self._handle_regenerate,
                visible=False,
            )
            top_controls.append(self.regenerate_btn)
            self.thumb_up_btn = ft.IconButton(
                icon_size=14, on_click=self._rate_up, visible=False
            )
            self.thumb_down_btn = ft.IconButton(
                icon_size=14, on_click=self._rate_down, visible=False
            )
            self.way_btn = ft.IconButton(
                icon=ft.Icons.ROUTE_OUTLINED,
                icon_size=14,
                tooltip=WAY_TIP,
                on_click=self._show_way,
                visible=False,
            )
            top_controls += [self.thumb_up_btn, self.thumb_down_btn, self.way_btn]
            self._paint_rating()

        # Who answered, as the backend said at the end of the stream; empty until then
        # (the backend says nothing while it has no paid model).
        self.model_label = ft.Text("", size=11, color=theme.FAINT, visible=False)
        if role != "user":
            top_controls.append(self.model_label)

        # The name, the time and the buttons stand over the side the bubble is on.
        self.top_row = ft.Row(
            controls=top_controls,
            alignment=(
                ft.MainAxisAlignment.END
                if role == "user"
                else ft.MainAxisAlignment.START
            ),
        )

        self.sources_row = ft.Row(wrap=True, visible=False)
        # Writes the assistant proposed in this turn; they wait for the user.
        self.proposals_column = ft.Column(spacing=4, visible=False)
        self._proposal_ids: set[int] = set()
        self.bottom_sheet = None
        # A wheel and what it says, under the message while Lili is not writing
        # (thinking, waiting for a tool): so a long silence can be told from a
        # window that has hung.
        self.activity_label = ft.Text("", size=12, color=theme.MUTED)
        self.activity_indicator = ft.Row(
            [
                ft.ProgressRing(
                    width=18, height=18, stroke_width=2.5, color=theme.ACCENT
                ),
                self.activity_label,
            ],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            visible=False,
        )
        self.error_text = ft.Text(
            "", color=theme.PROBLEM, selectable=True, visible=False
        )
        # The person's memories a planned answer used ("Лили си спомни: …"), quietly
        # under the bubble; hidden for every other message.
        self.remembered_label = ft.Text(
            "", size=11, color=theme.MUTED, italic=True, selectable=True, visible=False
        )
        # The event of the future the message told and the backend kept ("📅 Запомних: …",
        # P154), quietly under the bubble; as the stream tells it, and from the history.
        self.noted_label = ft.Text(
            "", size=11, color=theme.MUTED, italic=True, selectable=True, visible=False
        )
        self.stopped_note = ft.Text(
            STOPPED_NOTE, size=11, color=theme.MUTED, visible=False
        )
        # "Да" / "Не" under an answer that waits for one of them; shown only when the
        # stream says so, never for a message read from the history (it keeps no flag).
        self.yes_btn = ft.Button(
            YES_BUTTON, icon=ft.Icons.CHECK, on_click=self._answer_yes
        )
        self.no_btn = ft.OutlinedButton(NO_BUTTON, on_click=self._answer_no)
        self.yes_row = ft.Row([self.yes_btn, self.no_btn], wrap=True, visible=False)
        # "Още от книгата" under the last answer from passages of the books (Ф4).
        self.more_btn = ft.TextButton(
            MORE_BUTTON,
            icon=ft.Icons.MENU_BOOK,
            on_click=self._answer_more,
            visible=False,
        )

        self.controls = [
            self.top_row,
            self.msg_container,
            self.remembered_label,
            self.noted_label,
            self.error_text,
            self.stopped_note,
            self.activity_indicator,
            self.yes_row,
            self.more_btn,
            self.sources_row,
            self.proposals_column,
        ]
        # The sources a stored message came with are drawn with the message: the
        # row goes out in the patch that adds it, without an update of its own.
        self._render_sources()
        self._render_remembered(remembered)
        self._render_noted(noted)

    def _shown(self, text: str) -> str:
        """What the Markdown control draws: Lili's images only as links."""
        return text if self.role == "user" else disarm_images(text)

    async def _open_link(self, e):
        """Open only web/mail links, and a web link only after saying where it goes.

        The text of a link is free, so ``[your bank](https://evil.example)`` looks
        like something it is not: the click names the host first and the link opens
        on a yes (``views.links``). A mail link only opens the mail program.
        """
        url = (getattr(e, "data", None) or "").strip()
        lowered = url.lower()
        if not lowered.startswith((*WEB_PREFIXES, "mailto:")):
            # The scheme only: the rest of the address is the model's text.
            logger.warning(
                "Blocked non-http link (scheme %r).", url.partition(":")[0][:20]
            )
            return
        if lowered.startswith(WEB_PREFIXES):
            if link_host(url) is None:
                logger.warning("Blocked a web link that has no host.")
                return
            if not await confirm_dialog(
                self.page_ref,
                "Отваряне на връзка",
                link_question(url),
                confirm_text="Отвори",
                destructive=False,
            ):
                return
        await open_url(self.page_ref, url)

    async def _handle_regenerate(self, e):
        if self.on_regenerate and self.page_ref:
            self.page_ref.run_task(self.on_regenerate)

    # ------------------------------------------------------------- 👍/👎 (P167)
    def _paint_rating(self) -> None:
        """The thumbs as the rating is: the chosen one filled, both only with an id.

        The button of the map stands by them and needs the same id.
        """
        if not hasattr(self, "thumb_up_btn"):
            return
        shown = bool(self.message_id) and self.api_client is not None
        for button, value, tip, on, off in (
            (
                self.thumb_up_btn,
                1,
                THUMB_UP_TIP,
                ft.Icons.THUMB_UP,
                ft.Icons.THUMB_UP_OUTLINED,
            ),
            (
                self.thumb_down_btn,
                -1,
                THUMB_DOWN_TIP,
                ft.Icons.THUMB_DOWN,
                ft.Icons.THUMB_DOWN_OUTLINED,
            ),
        ):
            chosen = self.rating == value
            button.icon = on if chosen else off
            button.icon_color = theme.ACCENT if chosen else None
            button.tooltip = RATING_BACK_TIP if chosen else tip
            button.visible = shown
        self.way_btn.visible = shown

    def _send_rating(self) -> None:
        """Send the buttons :meth:`_paint_rating` drew."""
        if hasattr(self, "thumb_up_btn"):
            safe_update(self, self.thumb_up_btn, self.thumb_down_btn, self.way_btn)

    def set_message_id(self, message_id: str | None) -> None:
        """The id of the stored answer, known once its turn has ended: the thumbs show."""
        self.message_id = message_id
        self.rating = 0
        self._paint_rating()
        self._send_rating()

    async def _rate_up(self, e) -> None:
        await self.rate(1)

    async def _rate_down(self, e) -> None:
        await self.rate(-1)

    async def rate(self, value: int) -> None:
        """Keep 👍 (1) or 👎 (-1); the chosen one pressed again takes the rating back."""
        if self._rating_busy or not self.message_id or self.api_client is None:
            return
        new = 0 if self.rating == value else value
        self._rating_busy = True
        try:
            await self.api_client.rate_answer(self.message_id, new)
        except Exception as ex:
            if isinstance(ex, APIError) and ex.status == 404:
                logger.info("The answer %s is gone; not rated.", self.message_id[:8])
                self.message_id = None
                self._paint_rating()
                self._send_rating()
                show_snackbar(self.page_ref, RATING_GONE_TEXT)
            else:
                logger.error(
                    "Failed to rate answer %s: %s",
                    self.message_id[:8],
                    ex,
                    exc_info=is_unexpected(ex),
                )
                show_snackbar(
                    self.page_ref, f"{RATING_FAILED_TEXT} {describe_error(ex)}"
                )
            return
        finally:
            self._rating_busy = False
        self.rating = new
        self._paint_rating()
        self._send_rating()

    # ------------------------------------------------- the map of the answer (P174)
    async def _show_way(self, e) -> None:
        """Read the passport of this answer and open its map."""
        message_id = self.message_id
        if self._way_busy or not message_id or self.api_client is None:
            return
        self._way_busy = True
        try:
            way = await self.api_client.get_answer_way(message_id)
        except Exception as ex:
            if isinstance(ex, APIError) and ex.status == 404:
                show_snackbar(self.page_ref, WAY_MISSING_TEXT)
                return
            logger.error(
                "Failed to read the way of answer %s: %s",
                message_id[:8],
                ex,
                exc_info=is_unexpected(ex),
            )
            show_snackbar(self.page_ref, f"{WAY_FAILED_TEXT} {describe_error(ex)}")
            return
        finally:
            self._way_busy = False
        AnswerWayDialog(self.page_ref, way).open()

    def set_regenerate_visible(self, visible: bool):
        """ "Опитай отново" - and "Още от книгата" with it: both are for the last answer."""
        if hasattr(self, "regenerate_btn"):
            self.regenerate_btn.visible = visible
            # Only the button is re-sent, not the whole markdown block.
            safe_update(self, self.regenerate_btn)
            self._show_more(visible)

    @property
    def from_books(self) -> bool:
        """True when the answer has passages of the books among its sources."""
        return any(
            str(as_source(source).get("source_type") or "") in BOOK_SOURCE_TYPES
            for source in self.sources
        )

    def _show_more(self, last: bool) -> None:
        """ "Още от книгата" under the last answer from the books (Ф4).

        Not under one that waits for "да" (the buttons say what comes next), nor under
        one that failed or was stopped: the backend did not keep it, so "още" would go
        on from the answer before it.
        """
        visible = (
            last
            and self.on_answer is not None
            and self.from_books
            and not self.yes_row.visible
            and not self.error_text.visible
            and not self.stopped_note.visible
        )
        if self.more_btn.visible != visible:
            self.more_btn.visible = visible
            safe_update(self, self.more_btn)

    def show_activity_indicator(self, label: str) -> None:
        """Show the wheel with ``label``; a label that changed is the only thing re-sent."""
        if not self.activity_indicator.visible:
            self.activity_label.value = label
            self.activity_indicator.visible = True
            safe_update(self, self.activity_indicator)
        elif self.activity_label.value != label:
            self.activity_label.value = label
            safe_update(self, self.activity_label)

    def hide_activity_indicator(self):
        """Take the wheel and its text away; only a change is sent."""
        if self.activity_indicator.visible:
            self.activity_indicator.visible = False
            safe_update(self, self.activity_indicator)

    def finalize_with_error(self, error_msg: str):
        """Show ``error_msg`` as its own red line under the message.

        The body is Markdown, which does not render inline HTML: the former
        ``<span style='color:red;'>`` was displayed as raw tags.
        """
        self.error_text.value = error_msg
        self.error_text.visible = True
        self.hide_activity_indicator()
        safe_update(self, self.error_text)
        self._show_more(False)

    def show_yes_buttons(self) -> None:
        """Put "Да" and "Не" under the answer: it waits for one of them (Ф1)."""
        if self.role == "user" or self.on_answer is None or self.yes_row.visible:
            return
        self.yes_row.visible = True
        safe_update(self, self.yes_row)
        self._show_more(False)

    def hide_yes_buttons(self) -> None:
        """Take the buttons away: one was pressed, or another message was sent."""
        if self.yes_row.visible:
            self.yes_row.visible = False
            safe_update(self, self.yes_row)

    @property
    def awaits_yes(self) -> bool:
        """True while the buttons "Да" / "Не" are under this answer."""
        return self.yes_row.visible

    async def _answer_yes(self, e):
        await self._answer(YES_WORD)

    async def _answer_no(self, e):
        await self._answer(NO_WORD)

    async def _answer(self, word: str) -> None:
        if self.on_answer is not None and self.yes_row.visible:
            await self.on_answer(self, word)

    async def _answer_more(self, e):
        if self.on_answer is not None and self.more_btn.visible:
            await self.on_answer(self, MORE_WORD)

    def show_stopped_note(self) -> None:
        """Say that this answer was cut off by the user and will not be kept."""
        self.stopped_note.visible = True
        safe_update(self, self.stopped_note)
        self._show_more(False)

    def _render_remembered(self, remembered: list[str] | None) -> bool:
        """Fill the line "Лили си спомни"; ``True`` when it changed."""
        items = [
            m.strip() for m in remembered or [] if isinstance(m, str) and m.strip()
        ]
        if self.role == "user" or not items:
            return False
        self.remembered_label.value = REMEMBERED_PREFIX + " · ".join(items)
        self.remembered_label.visible = True
        return True

    def set_remembered(self, remembered: list[str]) -> None:
        """Show the person's memories this answer used, as the stream told them."""
        if self._render_remembered(remembered):
            safe_update(self, self.remembered_label)

    def _render_noted(self, text: str | None) -> bool:
        """Put the line of the event kept into its label; False when there is none."""
        text = text.strip() if isinstance(text, str) else ""
        if self.role == "user" or not text:
            return False
        self.noted_label.value = text
        self.noted_label.visible = True
        return True

    def set_noted(self, text: str) -> None:
        """Show the event of the future the backend kept from the person's message."""
        if self._render_noted(text):
            safe_update(self, self.noted_label)

    def set_model(self, who: dict) -> None:
        """Show who gave this answer: the cloud (with the model) or this computer."""
        if self.role == "user" or not isinstance(who, dict):
            return
        provider = who.get("provider")
        if provider == "local":
            text, tip = "🏠 на този компютър", "Отговори локалният модел"
        elif isinstance(provider, str) and provider:
            model = who.get("model")
            name = model if isinstance(model, str) and model else provider
            text, tip = f"☁ {name}", "Отговори платеният модел в облака"
        else:
            return
        self.model_label.value = text
        self.model_label.tooltip = tip
        self.model_label.visible = True
        safe_update(self, self.model_label)

    def add_proposals(self, proposals: list):
        """Show a card for each write the assistant proposed in this turn.

        Entries the backend sent in an unexpected shape are skipped, and so is a
        proposal that already has its card (a regenerated answer repeats it).
        """
        if not proposals or self.api_client is None:
            return

        added = False
        for item in proposals:
            try:
                proposal = Proposal(**item) if isinstance(item, dict) else None
            except ValueError as ex:
                logger.warning("Ignoring a malformed proposal: %s", ex)
                continue
            if proposal is None or proposal.id in self._proposal_ids:
                continue
            self._proposal_ids.add(proposal.id)
            self.proposals_column.controls.append(
                ProposalCard(proposal, self.api_client, page=self.page_ref)
            )
            added = True

        if added:
            self.proposals_column.visible = True
            safe_update(self, self.proposals_column)

    async def copy_to_clipboard(self, e):
        """Copy the text of the message as it was written, and say so."""
        # The text as it was written, images included.
        if await copy_text(self.page_ref, self.text_value):
            open_dialog(
                self.page_ref,
                ft.SnackBar(
                    content=ft.Text("Копирано"),
                    duration=2000,
                ),
            )
        else:
            # Like the other copy buttons: a click that did nothing says so.
            show_snackbar(self.page_ref, COPY_FAILED_TEXT)

    def restyle(self) -> None:
        """Give the code blocks the colours that fit the theme that is on now."""
        self.md.code_theme = theme.code_theme(self.page_ref)
        safe_update(self, self.md)

    def append_text(self, text: str):
        """Append streamed text; only the Markdown control is sent to the client.

        The whole text is disarmed again, not the new piece: a chunk can end in
        the middle of ``![alt](url)``.
        """
        self.text_value += text
        self.md.value = self._shown(self.text_value)
        safe_update(self, self.md)

    def replace_text(self, text: str) -> None:
        """Show ``text`` in place of all that was streamed: the answer as it is stored.

        A turn asked again streamed its first answer, a line under it and the second;
        the history keeps only the second (``event: replace``).
        """
        self.text_value = text
        self.md.value = self._shown(self.text_value)
        safe_update(self, self.md)

    @staticmethod
    def _source_key(source) -> tuple:
        source = as_source(source)
        return (source_title(source), source_snippet(source))

    def add_sources(self, sources: list):
        """Add the sources the message does not have yet and draw their chips."""
        if not sources:
            return

        if sources is not self.sources:
            known = {self._source_key(src) for src in self.sources}
            new_sources = [src for src in sources if self._source_key(src) not in known]
            if not new_sources:
                # The same references arrived twice - nothing to redraw.
                return
            self.sources.extend(new_sources)

        self._render_sources()
        if is_mounted(self.sources_row):
            safe_update(self, self.sources_row)
        else:
            # The message is not on screen yet: its own first update sends the row.
            safe_update(self)

    def _render_sources(self) -> None:
        """Build one chip for every file among ``self.sources``; no update is sent."""
        if not self.sources:
            return
        self.sources_row.controls.clear()
        self.sources_row.controls.append(
            ft.Text("Източници:", size=12, color=theme.MUTED)
        )

        # Group sources by filename
        grouped_sources = {}
        for src in self.sources:
            grouped_sources.setdefault(source_title(as_source(src)), []).append(src)

        for title, file_sources in grouped_sources.items():
            count = len(file_sources)
            label_text = f"{title} ({count})" if count > 1 else title
            short_label = (
                (label_text[:20] + "..") if len(label_text) > 20 else label_text
            )

            chip = ft.Chip(
                label=ft.Text(short_label, size=12),
                leading=ft.Icon(ft.Icons.INSERT_DRIVE_FILE, size=14),
                on_click=lambda e, file_sources=file_sources: self.open_sources_panel(
                    file_sources
                ),
            )
            self.sources_row.controls.append(chip)

        self.sources_row.visible = True

    def open_sources_panel(self, sources_to_display: list | None = None):
        """Show the passages of ``sources_to_display`` in a panel (``None``: of all
        sources)."""
        if not self.page_ref:
            return

        display_list = (
            sources_to_display if sources_to_display is not None else self.sources
        )

        list_view = ft.ListView(expand=True, spacing=10, padding=20)

        list_view.controls.append(
            ft.Text("Източници (RAG)", size=20, weight=ft.FontWeight.BOLD)
        )

        for src in map(as_source, display_list):
            title = source_title(src)
            snippet = source_snippet(src)

            item = ft.Container(
                content=ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Text(title, weight=ft.FontWeight.BOLD, size=16),
                                ft.Text(
                                    source_details(src),
                                    size=12,
                                    color=theme.MUTED,
                                ),
                            ]
                        ),
                        ft.Text(snippet, selectable=True, size=14),
                    ]
                ),
                bgcolor=theme.CARD,
                padding=15,
                border_radius=10,
                border=ft.Border.all(1, theme.BORDER),
            )
            list_view.controls.append(item)

        if self.bottom_sheet is not None:
            close_dialog(self.bottom_sheet)

        self.bottom_sheet = ft.BottomSheet(
            content=ft.Container(
                content=list_view,
                padding=10,
                height=400,
            ),
        )
        open_dialog(self.page_ref, self.bottom_sheet)
