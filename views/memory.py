"""Memory view component for managing AI agent memory."""

from __future__ import annotations

import asyncio
import logging

import flet as ft
import httpx

from api.client import APIClient
from api.errors import APIError
from api.limits import (
    DEFAULT_IMPORTANCE,
    MAX_CONTENT_BYTES,
    MAX_IMPORTANCE,
    MIN_IMPORTANCE,
    content_size,
)
from api.models import MEMORY_ACTIVE, MEMORY_CANDIDATE, STYLE_KIND
from views import theme
from views.proposals import proposal_cards
from views.read_tab import LIST_WIDTH
from views.ui_utils import (
    close_dialog,
    confirm_dialog,
    delete_on_backend,
    error_detail,
    is_unexpected,
    open_dialog,
    safe_update,
    show_snackbar,
)

logger = logging.getLogger(__name__)

FILTER_ALL = "Всички"
FILTER_DEBOUNCE = 0.2
# The list of the notes on how to talk (``STYLE_KIND`` of a rule).
STYLE_TITLE = "Как говорим ние двамата"

# What the status of a memory is called on its card, and in which colour. A candidate is
# what the backend found in the conversations by itself: Lili does not use it yet.
STATUS_VIEW = {
    MEMORY_ACTIVE: ("активен", theme.MUTED),
    MEMORY_CANDIDATE: ("чака активиране", theme.ATTENTION),
}

# Status of a memory the user types in by hand. It states a fact on purpose, so
# it takes effect right away instead of waiting as a "candidate" for activation.
NEW_MEMORY_STATUS = MEMORY_ACTIVE
IMPORTANCE_OPTIONS = [str(value) for value in range(MIN_IMPORTANCE, MAX_IMPORTANCE + 1)]


def importance_or_default(value: int | None) -> int:
    """The importance to send for a memory.

    The backend answers 400 to anything outside 1-10, so a missing value (or a
    legacy 0) falls back to the default instead of being sent as is.
    """
    if value is not None and MIN_IMPORTANCE <= value <= MAX_IMPORTANCE:
        return value
    return DEFAULT_IMPORTANCE


def too_long_message(text: str) -> str | None:
    """Why ``text`` cannot be saved as a memory, or ``None`` when it fits.

    The backend measures bytes, not letters, and answers with "at most 32000
    characters" - which reads as if a Cyrillic text of 20000 letters were fine.
    """
    size = content_size(text)
    if size <= MAX_CONTENT_BYTES:
        return None
    return (
        f"Текстът е твърде дълъг: {size} от най-много {MAX_CONTENT_BYTES} байта "
        "(една кирилска буква е 2 байта). Съкрати го."
    )


def fact_key_tooltip(memory) -> str | None:
    """Tooltip naming the fact a memory belongs to (set by the consolidation job)."""
    fact_key = (memory.metadata or {}).get("fact_key")
    return f"fact_key: {fact_key}" if fact_key else None


def importance_dropdown(value: int | None, **kwargs) -> ft.Dropdown:
    """A dropdown with every importance; ``kwargs`` go to the control."""
    return ft.Dropdown(
        options=[ft.DropdownOption(option) for option in IMPORTANCE_OPTIONS],
        value=str(importance_or_default(value)),
        dense=True,
        **kwargs,
    )


def status_view(memory) -> tuple[str, str]:
    """``(words, colour)`` of the status of a memory."""
    return STATUS_VIEW.get(memory.status, (memory.status or "", theme.MUTED))


class MemoryCard(ft.Container):
    """The card of one memory, which owns its inline edit state.

    Editing or saving a memory changes only the controls of its card and re-sends
    just those; the list is not built again.
    """

    def __init__(self, memory, view: MemoryView):
        super().__init__(padding=10, border_radius=8, bgcolor=theme.CARD)
        self.memory = memory
        self.view = view
        self._saving = False

        self.content_text = ft.Text(
            memory.content or "", tooltip=fact_key_tooltip(memory), selectable=True
        )
        self.content_text_container = ft.Container(content=self.content_text)

        self.content_field = ft.TextField(
            value=memory.content or "",
            multiline=True,
            min_lines=2,
            max_lines=5,
        )
        self.content_field_container = ft.Container(
            content=self.content_field, visible=False
        )

        self.importance_text = ft.Text(
            self._importance_label(memory),
            size=12,
            color=theme.MUTED,
            tooltip="От 1 (дреболия) до 10 (критично)",
        )
        self.importance_dropdown = importance_dropdown(
            memory.importance, label="Важност", width=110, visible=False
        )

        self.edit_btn = ft.IconButton(
            icon=ft.Icons.EDIT, tooltip="Редактирай", on_click=self._edit
        )
        self.save_btn = ft.IconButton(
            icon=ft.Icons.SAVE, tooltip="Запази", visible=False, on_click=self._save
        )
        self.cancel_btn = ft.IconButton(
            icon=ft.Icons.CANCEL, tooltip="Отказ", visible=False, on_click=self._cancel
        )
        self.delete_btn = ft.IconButton(
            icon=ft.Icons.DELETE_OUTLINE, tooltip="Изтрий", on_click=self._delete
        )
        self.activate_btn = ft.IconButton(
            icon=ft.Icons.CHECK,
            icon_color=theme.OK,
            tooltip="Активирай: Лили започва да го ползва",
            visible=memory.status == MEMORY_CANDIDATE,
            on_click=self._activate,
        )
        words, color = status_view(memory)
        self.status_text = ft.Text(words, size=12, color=color)

        self.content = ft.Column(
            [
                self.content_text_container,
                self.content_field_container,
                ft.Row(
                    [
                        self.importance_text,
                        self.importance_dropdown,
                        # Takes what the others leave: the buttons stand at the end.
                        ft.Container(self.status_text, expand=True),
                        self.activate_btn,
                        self.edit_btn,
                        self.save_btn,
                        self.cancel_btn,
                        self.delete_btn,
                    ],
                    spacing=10,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=8,
            tight=True,
            # The field of an open edit is as wide as the card.
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )

    @staticmethod
    def _importance_label(memory) -> str:
        """ "Важност 3", or nothing when the memory has none."""
        return "" if memory.importance is None else f"Важност {memory.importance}"

    # ------------------------------------------------------------- edit state
    def _set_editing(self, editing: bool):
        """Go between reading the memory and changing it."""
        self.content_text_container.visible = not editing
        self.content_field_container.visible = editing
        self.importance_text.visible = not editing
        self.importance_dropdown.visible = editing
        self.edit_btn.visible = not editing
        self.save_btn.visible = editing
        self.cancel_btn.visible = editing
        safe_update(
            self.view,
            self.content_text_container,
            self.content_field_container,
            self.importance_text,
            self.importance_dropdown,
            self.edit_btn,
            self.save_btn,
            self.cancel_btn,
        )

    @property
    def is_edited(self) -> bool:
        """True while the user has this memory open for editing."""
        return bool(self.content_field_container.visible)

    def _reset_fields(self):
        """Put the editors back to what the server last returned."""
        self.content_field.value = self.memory.content or ""
        self.importance_dropdown.value = str(
            importance_or_default(self.memory.importance)
        )

    def _edit(self, e):
        """The button that begins a change."""
        self._reset_fields()
        self._set_editing(True)

    def _cancel(self, e):
        """Drop the change; a card kept only for it (its memory is off the list) goes."""
        if self.view.is_kept_only_for_its_edit(self):
            self.view.remove_card(self)
            return
        self._reset_fields()
        self._set_editing(False)

    def apply(self, memory):
        """Refresh the card from a server response without building the list again."""
        self.refresh(memory)
        self._reset_fields()

    def refresh(self, memory):
        """Show what the server has now; the fields of an open edit stay as they are."""
        self.memory = memory
        self.content_text.value = memory.content or ""
        self.content_text.tooltip = fact_key_tooltip(memory)
        self.importance_text.value = self._importance_label(memory)
        self.status_text.value, self.status_text.color = status_view(memory)
        self.activate_btn.visible = memory.status == MEMORY_CANDIDATE
        safe_update(
            self.view,
            self.content_text,
            self.importance_text,
            self.status_text,
            self.activate_btn,
        )

    async def _save(self, e):
        """Send the change, unless nothing is changed or it is too large."""
        if self._saving or not self.memory.id:
            return

        new_content = (self.content_field.value or "").strip()
        new_importance = int(
            self.importance_dropdown.value
            or importance_or_default(self.memory.importance)
        )
        unchanged = new_content == (self.memory.content or "") and (
            new_importance == importance_or_default(self.memory.importance)
        )
        if not new_content or unchanged:
            # Nothing changed, or the user tried to save an empty memory.
            self._reset_fields()
            self._set_editing(False)
            return

        too_long = too_long_message(new_content)
        if too_long:
            # Stay in edit mode so the text can be shortened.
            show_snackbar(self.view.page_ref, too_long)
            return

        self._saving = True
        self.save_btn.disabled = True
        safe_update(self.view, self.save_btn)
        try:
            updated = await self.view.api_client.update_memory(
                memory_id=self.memory.id,
                content=new_content,
                status=self.memory.status,
                importance=new_importance,
            )
        except Exception as ex:
            logger.error("Failed to update memory: %s", ex, exc_info=is_unexpected(ex))
            show_snackbar(
                self.view.page_ref,
                f"Грешка при запазване на спомена: {error_detail(ex)}",
            )
            return
        finally:
            self._saving = False
            self.save_btn.disabled = False
            safe_update(self.view, self.save_btn)

        self.view.replace_memory(updated)
        self.apply(updated)
        self._set_editing(False)

    async def _activate(self, e):
        """Make a memory that waits an active one; what is typed in an open change
        stays.
        """
        if not self.memory.id:
            return
        try:
            updated = await self.view.api_client.update_memory(
                memory_id=self.memory.id,
                content=self.memory.content,
                status=MEMORY_ACTIVE,
                importance=importance_or_default(self.memory.importance),
            )
        except Exception as ex:
            logger.error(
                "Failed to activate memory: %s", ex, exc_info=is_unexpected(ex)
            )
            show_snackbar(
                self.view.page_ref,
                f"Грешка при активиране на спомена: {error_detail(ex)}",
            )
            return

        self.view.replace_memory(updated)
        # Not ``apply``: the memory may be open for editing, with something typed.
        self.refresh(updated)
        show_snackbar(self.view.page_ref, "Споменът е активиран!", success=True)

    async def _delete(self, e):
        """Delete the memory after a yes; a 404 means it is gone already."""
        if not self.memory.id:
            return
        confirmed = await confirm_dialog(
            self.view.page_ref,
            "Изтриване на спомен",
            "Да изтрия ли този спомен? Лили вече няма да го знае.",
        )
        if not confirmed:
            return

        memory_id = self.memory.id
        # A 404 counts as done: the memory is gone already (deleted from another
        # client), so the card goes too.
        if await delete_on_backend(
            self.view.page_ref,
            lambda: self.view.api_client.delete_memory(memory_id),
            "спомена",
            f"memory {memory_id}",
        ):
            self.view.remove_card(self)


class MemoryView(ft.Container):
    """The main view for listing, editing, and deleting agent memories."""

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__()
        # ``Control.page`` is read-only and raises until the view is on the page;
        # the page the app was started with is kept under its own name.
        self.page_ref = page
        self.api_client = api_client
        self.memories = []
        self.alignment = ft.Alignment.TOP_CENTER
        self.expand = True
        self.padding = 10

        self.status_dropdown = ft.Dropdown(
            label="Кои спомени",
            options=[
                ft.DropdownOption(FILTER_ALL),
                ft.DropdownOption(MEMORY_ACTIVE, "Активни"),
                ft.DropdownOption(MEMORY_CANDIDATE, "Чакат активиране"),
            ],
            value=FILTER_ALL,
            on_select=self.on_filter_change,
            width=220,
        )

        self.refresh_btn = ft.Button(
            "Обнови",
            icon=ft.Icons.REFRESH,
            on_click=self.on_refresh_click,
        )

        self.new_btn = ft.Button(
            "Нов спомен",
            icon=ft.Icons.ADD,
            on_click=self.on_new_click,
        )

        self.progress = ft.ProgressRing(
            width=16, height=16, stroke_width=2, visible=False
        )

        # One card for each memory: a table put its buttons outside the window.
        self.list_column = ft.Column(
            spacing=8,
            width=LIST_WIDTH,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )

        self.empty_hint = ft.Text(
            "Няма намерени спомени.", color=theme.MUTED, visible=False
        )

        # What the assistant proposed to remember and waits for the user's answer.
        self.proposals_column = ft.Column(spacing=4)
        self.proposals_section = ft.Column(
            [
                ft.Text("Чакат потвърждение", weight=ft.FontWeight.BOLD),
                self.proposals_column,
            ],
            width=LIST_WIDTH,
            visible=False,
        )

        # Global rules and the notes on how to talk: always in the prompt, so the
        # user can see and delete them. Each kind has its own list.
        self.rules_column = ft.Column(spacing=0)
        self.rules_tile = ft.ExpansionTile(
            title=ft.Text("Глобални правила"),
            controls=[self.rules_column],
            visible=False,
        )
        self.style_column = ft.Column(spacing=0)
        self.style_tile = ft.ExpansionTile(
            title=ft.Text(STYLE_TITLE),
            controls=[self.style_column],
            visible=False,
        )

        # One scroll for the whole tab. The list used to have a scroll of its own in
        # what the sections above it left: with the rules open that was nothing at all.
        self.content = ft.Column(
            controls=[
                ft.Container(
                    ft.Row(
                        [
                            self.status_dropdown,
                            self.refresh_btn,
                            self.new_btn,
                            self.progress,
                        ],
                        alignment=ft.MainAxisAlignment.CENTER,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    # The label of the filter stands on its border: a scrolled column
                    # cuts what is over its top.
                    padding=ft.Padding.only(top=8),
                ),
                self.proposals_section,
                ft.Container(content=self.rules_tile, width=LIST_WIDTH),
                ft.Container(content=self.style_tile, width=LIST_WIDTH),
                self.empty_hint,
                self.list_column,
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

        self.new_content_field = ft.TextField(
            label="Спомен",
            hint_text="Напр. Предпочитам кратки отговори.",
            multiline=True,
            min_lines=3,
            max_lines=8,
            autofocus=True,
        )
        self.new_importance = importance_dropdown(None, label="Важност", width=120)
        self.new_save_btn = ft.TextButton("Запази", on_click=self.on_new_save)
        self.new_dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Нов спомен"),
            content=ft.Column(
                [self.new_content_field, self.new_importance],
                tight=True,
                width=480,
            ),
            actions=[
                ft.TextButton("Отказ", on_click=self.on_new_cancel),
                self.new_save_btn,
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._creating = False

        self._filter_task = None
        self._load_task = None
        self._extras_task = None
        # Monotonic token: a response is applied only if it is still the newest
        # request, so a slow "all" request cannot overwrite a newer "active" one.
        self._load_seq = 0

    def did_mount(self):
        """The view is on the page: read the memories, the proposals and the rules."""
        self._load_task = self.page_ref.run_task(self.load_memories)
        self._extras_task = self.page_ref.run_task(self.load_proposals_and_rules)

    def will_unmount(self):
        """The window closes: stop the loads and the wait of the filter."""
        if self._load_task is not None:
            self._load_task.cancel()
            self._load_task = None
        if self._extras_task is not None:
            self._extras_task.cancel()
            self._extras_task = None
        if self._filter_task is not None:
            self._filter_task.cancel()
            self._filter_task = None

    async def load_memories(self, *_args):
        """Read the memories the filter lets through; only the newest load is shown."""
        self._load_seq += 1
        sequence = self._load_seq

        status = self.status_dropdown.value
        if status == FILTER_ALL:
            status = None

        self.progress.visible = True
        safe_update(self, self.progress)
        try:
            memories = await self.api_client.list_memories(status=status)
        except Exception as e:
            logger.error("Failed to load memories: %s", e, exc_info=is_unexpected(e))
            # Only the newest load speaks (Ф7 д): a failure of one that a change of the
            # filter left behind is not what the screen shows now.
            if sequence == self._load_seq:
                show_snackbar(self.page_ref, "Грешка при зареждане на спомените.")
            return
        finally:
            if sequence == self._load_seq:
                self.progress.visible = False
                safe_update(self, self.progress)

        if sequence != self._load_seq:
            return

        self.memories = memories
        self.update_list()

    async def on_filter_change(self, e):
        """Read again shortly after the last change of the filter."""
        if self._filter_task is not None and not self._filter_task.done():
            self._filter_task.cancel()

        async def debounced_load():
            try:
                await asyncio.sleep(FILTER_DEBOUNCE)
                await self.load_memories()
            except asyncio.CancelledError:
                pass

        self._filter_task = self.page_ref.run_task(debounced_load)

    async def on_refresh_click(self, e):
        """The button "Обнови"."""
        await self.refresh()

    async def refresh(self, *_args):
        """Read all three again: "Обнови", and each time the tab is opened again."""
        await self.load_memories()
        await self.load_proposals_and_rules()

    # ------------------------------------------- proposals and global rules
    async def load_proposals_and_rules(self, *_args):
        """Fill the two sections above the memories.

        They are an addition to the list: a failure (an older backend without
        these endpoints, or no connection) is logged and leaves them as they
        were, instead of an error on top of the memories.
        """
        await self.load_proposals()
        await self.load_rules()

    async def load_proposals(self):
        """Show what Lili asks to keep; nothing changes when it could not be read."""
        cards = await proposal_cards(
            self.api_client, self.page_ref, self._on_proposal_decided
        )
        if cards is None:
            return
        self.proposals_column.controls = cards
        self.proposals_section.visible = bool(cards)
        safe_update(self, self.proposals_section)

    def _on_proposal_decided(self, proposal, approved: bool):
        """A saved proposal changes the memories or the rules; the card keeps its result."""
        if approved and self.page_ref is not None:
            self.page_ref.run_task(self._reload_after_approval)

    async def _reload_after_approval(self):
        """An approved proposal is a new memory or a new rule."""
        await self.load_memories()
        await self.load_rules()

    async def load_rules(self):
        """Show the global rules and, apart from them, the notes "Как говорим"."""
        try:
            rules = await self.api_client.list_rules()
        except Exception as ex:
            logger.warning(
                "Failed to load global rules: %s", ex, exc_info=is_unexpected(ex)
            )
            return

        notes = [rule for rule in rules if rule.kind == STYLE_KIND]
        rules = [rule for rule in rules if rule.kind != STYLE_KIND]
        self.rules_column.controls = [self._rule_tile(rule) for rule in rules]
        self.rules_tile.title = ft.Text(f"Глобални правила ({len(rules)})")
        self.rules_tile.visible = bool(rules)
        self.style_column.controls = [self._rule_tile(note) for note in notes]
        self.style_tile.title = ft.Text(f"{STYLE_TITLE} ({len(notes)})")
        self.style_tile.visible = bool(notes)
        safe_update(self, self.rules_tile)
        safe_update(self, self.style_tile)

    def _rule_tile(self, rule) -> ft.ListTile:
        """One rule, or one note on how we talk, with its button for deleting."""
        return ft.ListTile(
            title=ft.Text(rule.key),
            subtitle=ft.Text(rule.value, selectable=True),
            trailing=ft.IconButton(
                icon=ft.Icons.DELETE_OUTLINE,
                tooltip="Изтрий бележката"
                if rule.kind == STYLE_KIND
                else "Изтрий правилото",
                on_click=lambda e, rule=rule: self.page_ref.run_task(
                    self.delete_rule, rule
                ),
            ),
        )

    async def delete_rule(self, rule):
        """Delete a rule or a note, after a yes."""
        note = rule.kind == STYLE_KIND
        what = "бележката" if note else "правилото"
        confirmed = await confirm_dialog(
            self.page_ref,
            "Изтриване на бележка" if note else "Изтриване на правило",
            f"Да изтрия ли {what} „{rule.key}“? "
            + (
                "Лили вече няма да я следва."
                if note
                else "Лили вече няма да го спазва."
            ),
        )
        if not confirmed:
            return

        # A 404 counts as done: the rule is gone already, the reload below shows it.
        if not await delete_on_backend(
            self.page_ref,
            lambda: self.api_client.delete_rule(rule.id),
            what,
            f"rule {rule.id}",
        ):
            return

        show_snackbar(
            self.page_ref,
            "Бележката е изтрита." if note else "Правилото е изтрито.",
            success=True,
        )
        await self.load_rules()

    # ------------------------------------------------------------ new memory
    def on_new_click(self, e):
        """Open the dialog "Нов спомен", empty."""
        self.new_content_field.value = ""
        self.new_content_field.error = None
        self.new_importance.value = str(DEFAULT_IMPORTANCE)
        open_dialog(self.page_ref, self.new_dialog)

    def on_new_cancel(self, e):
        """Close the dialog "Нов спомен" and save nothing."""
        close_dialog(self.new_dialog)

    def _show_new_error(self, message: str):
        """Why the new memory was not taken, under its field."""
        self.new_content_field.error = message
        safe_update(self.new_dialog, self.new_content_field)

    async def on_new_save(self, e):
        """Save the memory in the dialog; what is wrong with it is said under the
        field."""
        if self._creating:
            return
        content = (self.new_content_field.value or "").strip()
        if not content:
            self._show_new_error("Въведи текст на спомена.")
            return
        too_long = too_long_message(content)
        if too_long:
            self._show_new_error(too_long)
            return

        self._creating = True
        self.new_save_btn.disabled = True
        safe_update(self.new_dialog, self.new_save_btn)
        try:
            await self.api_client.create_memory(
                content=content,
                status=NEW_MEMORY_STATUS,
                importance=int(self.new_importance.value or DEFAULT_IMPORTANCE),
            )
        except APIError as ex:
            logger.error("Failed to create memory: %s", ex)
            # 409: the backend already holds a memory with exactly this text.
            self._show_new_error(
                "Такъв спомен вече съществува." if ex.status == 409 else str(ex)
            )
            return
        except Exception as ex:
            logger.error("Failed to create memory: %s", ex, exc_info=is_unexpected(ex))
            self._show_new_error(
                "Бекендът не е достъпен."
                if isinstance(ex, httpx.TransportError)
                else "Грешка при запазване на спомена."
            )
            return
        finally:
            self._creating = False
            self.new_save_btn.disabled = False
            safe_update(self.new_dialog, self.new_save_btn)

        close_dialog(self.new_dialog)
        show_snackbar(self.page_ref, "Споменът е добавен!", success=True)
        # Re-read instead of inserting locally: the active status filter decides
        # whether the new memory belongs in the list at all.
        await self.load_memories()

    # ------------------------------------------------------------ the list
    def update_list(self):
        """Build the cards again, except the ones that are being edited.

        The list is read again on every visit to the tab, and what the user has typed
        exists only in the card. An edited card stays even when its memory is not in
        the list any more (another filter): on top, until it is saved or given up.
        """
        edited = {
            card.memory.id: card
            for card in self.list_column.controls
            if card.is_edited and card.memory.id
        }
        cards = []
        for memory in self.memories:
            card = edited.pop(memory.id, None)
            if card is None:
                card = MemoryCard(memory, self)
            else:
                card.refresh(memory)
            cards.append(card)
        self.list_column.controls[:] = [*edited.values(), *cards]
        self.empty_hint.visible = not self.list_column.controls
        # Only the list and the hint are re-sent, not the whole view.
        safe_update(self, self.list_column, self.empty_hint)

    def is_kept_only_for_its_edit(self, card: MemoryCard) -> bool:
        """True for an edited card whose memory is not in the list any more."""
        return all(memory.id != card.memory.id for memory in self.memories)

    def replace_memory(self, memory):
        """Keep ``self.memories`` in sync without re-rendering anything."""
        for i, existing in enumerate(self.memories):
            if existing.id == memory.id:
                self.memories[i] = memory
                return
        self.memories.append(memory)

    def remove_card(self, card: MemoryCard):
        """Take the card of a memory off the list."""
        memory_id = card.memory.id
        self.memories = [m for m in self.memories if m.id != memory_id]
        try:
            self.list_column.controls.remove(card)
        except ValueError:
            pass
        self.empty_hint.visible = not self.list_column.controls
        safe_update(self, self.list_column, self.empty_hint)
