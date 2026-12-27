"""Files view component for uploading and managing files."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path

import flet as ft

from api.client import APIClient
from api.errors import APIError
from api.limits import (
    MAX_UPLOAD_BYTES,
    MAX_UPLOAD_MB,
    SUPPORTED_EXTENSIONS,
    is_supported_file,
)
from api.models import IngestedFile
from views import theme
from views.read_tab import LIST_WIDTH, muted
from views.ui_utils import (
    PollingTab,
    confirm_dialog,
    delete_on_backend,
    error_detail,
    error_for_log,
    file_kind,
    is_unexpected,
    safe_update,
    show_snackbar,
)

logger = logging.getLogger(__name__)

POLL_INTERVAL = 3.0
FINAL_STATUSES = ("completed", "failed")
# Above this many unfinished files one GET /v1/files replaces one GET per file:
# after a batch upload of 30 books that was 10 requests a second.
BULK_POLL_THRESHOLD = 5

# The categories the backend accepts, in its order (config.FileCategories in
# go-monolith, internal/config/config.go). Kept by hand: a new category there needs
# a line here.
CATEGORIES = (
    ("medicine", "Медицина"),
    ("economics", "Икономика"),
    ("programming", "Програмиране"),
    ("law", "Право"),
    ("psychology", "Психология"),
    ("literature", "Литература"),
    ("philosophy", "Философия"),
    ("self_help", "Личностно развитие"),
    ("history", "История и биографии"),
    ("general", "Общи"),
)

# The value of "no filter" in the filter dropdowns.
FILTER_ALL = "all"

# What the files can be sorted by.
SORT_NAME, SORT_SIZE, SORT_UPLOADED = 0, 1, 2
# The choices of "Подреди": key -> (label, what to sort by, ascending).
SORTS = {
    "newest": ("Най-новите първо", SORT_UPLOADED, False),
    "oldest": ("Най-старите първо", SORT_UPLOADED, True),
    "name": ("По име", SORT_NAME, True),
    "largest": ("Най-големите първо", SORT_SIZE, False),
    "smallest": ("Най-малките първо", SORT_SIZE, True),
}
# Newest first, as the backend sends them.
DEFAULT_SORT = "newest"

NO_FILES_TEXT = "Няма качени файлове."
NO_MATCH_TEXT = "Няма файл, който отговаря на търсенето и филтрите."

# Backend `embedding_status` values (see internal/api/dto.go) mapped to the label
# and colour of its state. A file can finish ingestion with no
# chunks at all (scanned PDF, empty document) - the API reports that as "empty"
# so it is not confused with a searchable "completed" file.
EMBEDDING_STATES = {
    "pending": ("Изчаква", theme.MUTED),
    "processing": ("Обработва се", theme.ACCENT),
    "completed": ("Готово", theme.OK),
    "empty": ("Няма текст", theme.ATTENTION),
    "failed": ("Грешка", theme.PROBLEM),
}

EMBEDDING_TOOLTIPS = {
    "pending": "Чака обработка.",
    "processing": "Извлича се текстът и се създават части за търсене.",
    "completed": "Файлът участва в търсенето в чата.",
    "empty": (
        "Обработен, но без части (празен или неразпознат текст). "
        "Файлът няма да бъде намерен при търсене."
    ),
    "failed": "Обработката е неуспешна - файлът не участва в търсенето.",
}
UNKNOWN_EMBEDDING_TOOLTIP = "Няма информация за индексирането на файла."


def chunk_label(count: int) -> str:
    """ "1 част", "12 части": shown only for a file that has parts at all."""
    return "1 част" if count == 1 else f"{count} части"


def files_label(count: int) -> str:
    """ "1 файл", "3 файла" - the Bulgarian plural."""
    return "1 файл" if count == 1 else f"{count} файла"


def embedding_key(file: IngestedFile) -> str:
    """The key of the file's state in :data:`EMBEDDING_STATES`.

    The backend derives ``embedding_status`` from the ingest status plus the
    stored chunk count. Payloads from an older backend only carry ``status``,
    so they are mapped through the same table instead of showing nothing.
    """
    status = file.embedding_status or file.status or ""
    if status == "completed" and file.has_embeddings is False:
        # Completed, but nothing was stored to search through.
        status = "empty"
    return status


def embedding_state(file: IngestedFile) -> tuple[str, str, str]:
    """Return ``(label, color, tooltip)``: whether the file can be searched yet."""
    status = embedding_key(file)
    label, color = EMBEDDING_STATES.get(status, (status or "Неизвестно", theme.MUTED))
    tooltip = EMBEDDING_TOOLTIPS.get(status, UNKNOWN_EMBEDDING_TOOLTIP)

    if status == "completed":
        if file.chunk_count:
            label = f"{label} · {chunk_label(file.chunk_count)}"
        if file.unread_parts:
            # Ready, but a search does not find these: not the green of a whole book.
            label, color = f"{label} · с непрочетени", theme.ATTENTION
            tooltip = f"Не се прочетоха: {file.unread_parts}. Останалото се намира при търсене."
    return label, color, tooltip


def size_label(size: int | None) -> str:
    """A file size the way the list shows it: "820 B", "14 KB", "2,4 MB"."""
    if size is None or size < 0:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{round(size / 1024)} KB"
    return f"{size / (1024 * 1024):.1f} MB".replace(".", ",")


def uploaded_label(created_at: datetime | None) -> str:
    """The upload date in local time, day first: "14.11.2026"."""
    if created_at is None:
        return ""
    return created_at.astimezone().strftime("%d.%m.%Y")


def details_label(file: IngestedFile) -> str:
    """The muted line of a file: "2,4 MB · качен на 14.11.2026"."""
    uploaded = uploaded_label(file.created_at)
    parts = (size_label(file.file_size), f"качен на {uploaded}" if uploaded else "")
    return " · ".join(part for part in parts if part)


def visible_files(
    files: list[IngestedFile],
    query: str = "",
    category: str = FILTER_ALL,
    state: str = FILTER_ALL,
    sort_column: int | None = SORT_UPLOADED,
    ascending: bool = False,
) -> list[IngestedFile]:
    """The files the list shows: filtered by name, category and state, sorted.

    The name matches anywhere and without regard to case. A file without the field
    a sort uses (no size, no date) goes last whatever the direction.
    """
    needle = query.strip().casefold()
    shown = [
        f
        for f in files
        if (not needle or needle in (f.file_name or "").casefold())
        and (category == FILTER_ALL or (f.category or "general") == category)
        and (state == FILTER_ALL or embedding_key(f) == state)
    ]
    if sort_column == SORT_NAME:
        shown.sort(key=lambda f: (f.file_name or "").casefold(), reverse=not ascending)
        return shown
    if sort_column not in (SORT_SIZE, SORT_UPLOADED):
        return shown

    def value(f: IngestedFile) -> float | None:
        if sort_column == SORT_SIZE:
            return None if f.file_size is None else float(f.file_size)
        return None if f.created_at is None else f.created_at.timestamp()

    keyed = [(value(f), f) for f in shown]
    known = sorted(
        ((v, f) for v, f in keyed if v is not None),
        key=lambda pair: pair[0],
        reverse=not ascending,
    )
    return [f for _v, f in known] + [f for v, f in keyed if v is None]


class FilesView(PollingTab, ft.Container):
    """The view for uploading, viewing, and managing files."""

    def __init__(self, page: ft.Page, api_client: APIClient):
        super().__init__()
        # ``Control.page`` is read-only and raises until the view is on the page;
        # the page the app was started with is kept under its own name.
        self.page_ref = page
        self.api_client = api_client
        self.files = []
        self.alignment = ft.Alignment.TOP_CENTER
        self.expand = True
        self.padding = 10

        # Components
        # A service, not a control: Flet registers it with the page by itself.
        self.file_picker = ft.FilePicker()

        self.upload_btn = ft.Button(
            "Качи файл",
            icon=ft.Icons.UPLOAD_FILE,
            on_click=self.on_upload_click,
        )

        self.upload_progress = ft.ProgressRing(
            width=16, height=16, stroke_width=2, visible=False
        )

        self.upload_text = ft.Text("", size=12, color=theme.MUTED, visible=False)

        self.refresh_btn = ft.Button(
            "Обнови",
            icon=ft.Icons.REFRESH,
            on_click=self.on_refresh_click,
        )

        # Search and filters work on the list already loaded: no request per key.
        self.search_field = ft.TextField(
            label="Търси по име",
            prefix_icon=ft.Icons.SEARCH,
            width=260,
            dense=True,
            on_change=self._on_filter_change,
        )
        self.category_filter = ft.Dropdown(
            label="Категория",
            value=FILTER_ALL,
            options=[ft.DropdownOption(FILTER_ALL, "Всички")]
            + [ft.DropdownOption(key, label) for key, label in CATEGORIES],
            width=220,
            dense=True,
            on_select=self._on_filter_change,
        )
        self.state_filter = ft.Dropdown(
            label="Състояние",
            value=FILTER_ALL,
            options=[ft.DropdownOption(FILTER_ALL, "Всички")]
            + [
                ft.DropdownOption(key, label)
                for key, (label, _c) in EMBEDDING_STATES.items()
            ],
            width=180,
            dense=True,
            on_select=self._on_filter_change,
        )
        self.sort_dropdown = ft.Dropdown(
            label="Подреди",
            value=DEFAULT_SORT,
            options=[ft.DropdownOption(key, sort[0]) for key, sort in SORTS.items()],
            width=220,
            dense=True,
            on_select=self._on_filter_change,
        )
        self.count_text = ft.Text("", size=12, color=theme.MUTED)
        self.empty_hint = ft.Text("", color=theme.MUTED, visible=False)

        # One card for each file: a table put its last columns outside the window. A
        # ListView builds only the cards that are seen, however many books there are.
        self.list_column = ft.ListView(spacing=8, expand=True)

        self.content = ft.Column(
            controls=[
                ft.Row(
                    [
                        self.upload_btn,
                        self.upload_progress,
                        self.upload_text,
                        self.refresh_btn,
                    ],
                    alignment=ft.MainAxisAlignment.CENTER,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    [
                        self.search_field,
                        self.category_filter,
                        self.state_filter,
                        self.sort_dropdown,
                        self.count_text,
                    ],
                    alignment=ft.MainAxisAlignment.CENTER,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    wrap=True,
                ),
                self.empty_hint,
                ft.Container(self.list_column, width=LIST_WIDTH, expand=True),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            expand=True,
        )

        self._init_polling()
        # file_id -> the Text with its state, so a change of it re-sends one control
        # instead of building the whole list again.
        self._state_texts: dict[str, ft.Text] = {}
        self._cards: dict[str, ft.Container] = {}
        # Each load takes a number; only the newest one may write its result.
        self._load_seq = 0

    # -------------------------------------------------------------- lifecycle
    def _load_job(self):
        """For ``PollingTab``: the whole list."""
        return self.initial_load

    def _poll_job(self):
        """For ``PollingTab``: the files that are still being processed."""
        return self.poll_statuses

    # ------------------------------------------------------------------- data
    async def on_refresh_click(self, e):
        """The button "Обнови"."""
        await self.initial_load()

    async def initial_load(self, *_args):
        """Read the whole list; also after an upload and when the tab is opened
        again."""
        # Mounting, "Обнови" and the end of an upload can each start a load; only the
        # newest may write its answer, or an older list could take a new file away.
        self._load_seq += 1
        sequence = self._load_seq
        try:
            files = await self.api_client.list_files()
        except Exception as e:
            logger.error("Failed to load files: %s", e, exc_info=is_unexpected(e))
            if sequence == self._load_seq:
                show_snackbar(self.page_ref, "Грешка при зареждане на файловете.")
            return
        if sequence != self._load_seq:
            return
        self.files = files
        self.update_list()

    # ---------------------------------------------------------- filter, sort
    def _shown(self) -> list[IngestedFile]:
        """What the search, the filters and "Подреди" leave, in their order."""
        _label, column, ascending = SORTS[self.sort_dropdown.value or DEFAULT_SORT]
        return visible_files(
            self.files,
            self.search_field.value or "",
            self.category_filter.value or FILTER_ALL,
            self.state_filter.value or FILTER_ALL,
            column,
            ascending,
        )

    def _filtering(self) -> bool:
        """Whether anything is left out: only then the count says "N от M"."""
        return bool(
            (self.search_field.value or "").strip()
            or (self.category_filter.value or FILTER_ALL) != FILTER_ALL
            or (self.state_filter.value or FILTER_ALL) != FILTER_ALL
        )

    def _count_label(self, shown: int) -> str:
        """ "112 файла", or "Показани 3 от 112" while something is left out."""
        total = len(self.files)
        if self._filtering():
            return f"Показани {shown} от {total}"
        return files_label(total)

    def _on_filter_change(self, _e=None):
        """The search, a filter or "Подреди": drawn from what is read already."""
        self.update_list()

    def _apply_status(self, file_id: str, updated) -> None:
        """Refresh the state on a single card after a polled status response."""
        previous = None
        for i, file in enumerate(self.files):
            if file.id == file_id:
                previous = file
                self.files[i] = updated
                break

        # Under a filter by state a file whose state changed may no longer belong in
        # the list (or now does): show the filter's answer, not a stale card.
        if (
            (self.state_filter.value or FILTER_ALL) != FILTER_ALL
            and previous is not None
            and embedding_key(previous) != embedding_key(updated)
        ):
            self.update_list()
            return

        text = self._state_texts.get(file_id)
        state = embedding_state(updated)
        if text is not None and (text.value, text.color, text.tooltip) != state:
            text.value, text.color, text.tooltip = state
            safe_update(self, text)

    async def poll_statuses(self, *_args):
        """Ask every ``POLL_INTERVAL`` seconds about the files that are not ready yet.

        It runs while the tab is the open one; a file that is gone leaves the list.
        """
        while self._polling:
            await asyncio.sleep(POLL_INTERVAL)
            if not self._polling:
                break

            pending_files = [
                file
                for file in self.files
                if file.id and file.status not in FINAL_STATUSES
            ]
            if not pending_files:
                continue

            if len(pending_files) > BULK_POLL_THRESHOLD:
                await self._poll_with_one_list(pending_files)
                continue

            # Sequential requests used to block the loop for len(pending) * RTT.
            results = await asyncio.gather(
                *(self.api_client.get_file_status(file.id) for file in pending_files),
                return_exceptions=True,
            )
            for file, result in zip(pending_files, results, strict=True):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                if isinstance(result, APIError) and result.status == 404:
                    # Deleted elsewhere: asked again, it would be a 404 and a line in
                    # the log every few seconds.
                    logger.info("File %s is gone from the backend.", file.id)
                    self.remove_file(file.id)
                    continue
                if isinstance(result, BaseException):
                    logger.warning(
                        "Failed to refresh status of %s: %s", file.id, result
                    )
                    continue
                self._apply_status(file.id, result)

    async def _poll_with_one_list(self, pending_files: list[IngestedFile]) -> None:
        """Refresh many unfinished files with one GET /v1/files."""
        try:
            fresh = await self.api_client.list_files()
        except Exception as e:
            logger.warning(
                "Failed to refresh %d file statuses: %s",
                len(pending_files),
                e,
                exc_info=is_unexpected(e),
            )
            return
        by_id = {f.id: f for f in fresh if f.id}
        for file in pending_files:
            updated = by_id.get(file.id)
            if updated is None:
                # Deleted elsewhere: its card goes, and it is not asked about again.
                self.remove_file(file.id)
            else:
                self._apply_status(file.id, updated)

    async def on_upload_click(self, e):
        """Open the system dialog and upload what the user chose in it."""
        try:
            files = await self.file_picker.pick_files(
                allow_multiple=True,
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=list(SUPPORTED_EXTENSIONS),
            )
        except Exception as ex:
            logger.error("The file dialog failed: %s", ex, exc_info=is_unexpected(ex))
            show_snackbar(self.page_ref, "Диалогът за избор на файл не се отвори.")
            return
        await self.upload_files(files)

    async def upload_files(self, files: list[ft.FilePickerFile] | None):
        """Upload the chosen files, three at a time, and read the list again.

        What was refused or was there already is said together, once, at the end.
        """
        if not files:
            return

        self.upload_btn.disabled = True
        self.upload_progress.visible = self.upload_text.visible = True
        done = 0

        def show_done() -> None:
            self.upload_text.value = f"Качени {done} от {len(files)}"
            safe_update(self, self.upload_text)

        show_done()
        safe_update(self, self.upload_btn, self.upload_progress)

        sem = asyncio.Semaphore(3)
        errors: list[str] = []
        duplicates: list[str] = []

        async def upload_single_file(f):
            nonlocal done
            async with sem:
                try:
                    if not f.path:
                        return
                    if not is_supported_file(f.name):
                        # The picker is filtered, but a file can still arrive from
                        # elsewhere; the backend would accept it and fail later.
                        logger.warning(
                            "Skipped %s: the format is not supported.",
                            file_kind(f.name),
                        )
                        errors.append(f"{f.name}: форматът не се поддържа")
                        return
                    size = await asyncio.to_thread(lambda: Path(f.path).stat().st_size)
                    if size > MAX_UPLOAD_BYTES:
                        logger.warning(
                            "Skipped %s: %d bytes is over the %d MB limit.",
                            file_kind(f.name),
                            size,
                            MAX_UPLOAD_MB,
                        )
                        errors.append(
                            f"{f.name}: файлът е по-голям от {MAX_UPLOAD_MB} MB"
                        )
                        return
                    # Sent from the disk a piece at a time, not read into memory.
                    result = await self.api_client.upload_file(Path(f.path), f.name)
                    if result.duplicate:
                        duplicates.append(f.name)
                except Exception as ex:
                    logger.error(
                        "Failed to upload %s: %s",
                        file_kind(f.name),
                        error_for_log(ex),
                        exc_info=is_unexpected(ex),
                    )
                    errors.append(f"{f.name}: {error_detail(ex)}")
                finally:
                    done += 1
                    show_done()

        try:
            await asyncio.gather(*(upload_single_file(f) for f in files))
        finally:
            self.upload_btn.disabled = False
            self.upload_progress.visible = self.upload_text.visible = False
            safe_update(self, self.upload_btn, self.upload_progress, self.upload_text)

        # A single snackbar for the batch instead of one per file; a snackbar
        # replaces the previous one, so errors and duplicates share it.
        notes = []
        if errors:
            notes.append("Грешка при качване: " + "; ".join(errors))
        if duplicates:
            notes.append("Файлът вече е качен: " + ", ".join(duplicates))
        if notes:
            show_snackbar(self.page_ref, "\n".join(notes), success=not errors)

        await self.initial_load()

    def update_list(self):
        """Build the cards of the files that the search and the filters leave."""
        self._state_texts.clear()
        self._cards.clear()
        shown = self._shown()
        self.list_column.controls = [self._file_card(file) for file in shown]
        self._show_count()
        # Only the list and what is said about it are re-sent, not the whole view.
        safe_update(self, self.list_column, self.count_text, self.empty_hint)

    def _file_card(self, file: IngestedFile) -> ft.Container:
        """The card of a file: its name, whether it can be searched, its category."""
        label, color, tooltip = embedding_state(file)
        state_text = ft.Text(label, size=12, color=color, tooltip=tooltip)
        card = ft.Container(
            padding=10,
            border_radius=8,
            bgcolor=theme.CARD,
            content=ft.Row(
                [
                    ft.Column(
                        [
                            ft.Text(
                                file.file_name or "Без име",
                                weight=ft.FontWeight.BOLD,
                                selectable=True,
                            ),
                            ft.Row(
                                [state_text, muted(details_label(file))],
                                spacing=12,
                                wrap=True,
                            ),
                        ],
                        spacing=4,
                        tight=True,
                        expand=True,
                    ),
                    ft.Dropdown(
                        value=file.category,
                        options=[
                            ft.DropdownOption(key, label) for key, label in CATEGORIES
                        ],
                        # Wide enough for the longest name ("История и биографии"): the
                        # menu cuts a label that does not fit instead of letting it spill.
                        width=240,
                        dense=True,
                        on_select=self.create_category_change_handler(file.id),
                    ),
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE,
                        tooltip="Изтрий",
                        on_click=self.create_delete_handler(file.id),
                    ),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        if file.id:
            self._state_texts[file.id] = state_text
            self._cards[file.id] = card
        return card

    def _show_count(self) -> None:
        """How many files are shown, and why there are none (no update is sent)."""
        shown = len(self.list_column.controls)
        self.count_text.value = self._count_label(shown)
        self.empty_hint.value = NO_MATCH_TEXT if self.files else NO_FILES_TEXT
        self.empty_hint.visible = not shown

    def remove_file(self, file_id: str):
        """Take a file that is gone off the list."""
        self.files = [file for file in self.files if file.id != file_id]
        self._state_texts.pop(file_id, None)
        card = self._cards.pop(file_id, None)
        if card in self.list_column.controls:
            self.list_column.controls.remove(card)
        self._show_count()
        safe_update(self, self.list_column, self.count_text, self.empty_hint)

    def create_category_change_handler(self, file_id: str | None):
        """The handler of the category of one file; a refused choice is put back."""

        async def handler(e):
            if not file_id:
                return
            new_category = e.control.value
            saved_category = next(
                (f.category for f in self.files if f.id == file_id), None
            )
            try:
                updated_file = await self.api_client.update_file_category(
                    file_id, new_category
                )
            except Exception as ex:
                logger.error(
                    "Failed to update category: %s", ex, exc_info=is_unexpected(ex)
                )
                # The dropdown already shows the value that was just refused. Put the
                # saved one back, so the screen never shows a category the database
                # does not have.
                e.control.value = saved_category
                safe_update(self, e.control)
                show_snackbar(
                    self.page_ref,
                    f"Грешка при обновяване на категорията: {error_detail(ex)}",
                )
                return

            # The dropdown already shows the new value; no reload needed.
            for i, file in enumerate(self.files):
                if file.id == file_id:
                    self.files[i] = updated_file
                    break
            if (self.category_filter.value or FILTER_ALL) != FILTER_ALL:
                # Under a category filter the file may not belong in the list any more.
                self.update_list()
            show_snackbar(self.page_ref, "Категорията е обновена!", success=True)

        return handler

    def create_delete_handler(self, file_id: str | None):
        """The handler of the delete button of one file; it asks first."""

        async def handler(e):
            if not file_id:
                return
            confirmed = await confirm_dialog(
                self.page_ref,
                "Изтриване на файл",
                "Да изтрия ли този файл? Лили вече няма да намира нищо в него.",
            )
            if not confirmed:
                return

            # A 404 counts as done: the file is gone already (deleted elsewhere), so
            # its card goes too.
            if await delete_on_backend(
                self.page_ref,
                lambda: self.api_client.delete_file(file_id),
                "файла",
                f"file {file_id}",
            ):
                self.remove_file(file_id)

        return handler
