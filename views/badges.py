"""The badges of the side menu: how many things wait in a screen that is not open.

A number stands only for something the user may want to act on: bills that are late or
nearly due, the reminders of today, what Lili asks to keep, files still being read, a
part of the system that does not work, new messages in the chats. A screen with nothing
of the kind has no badge.

``BadgeWatch.run`` reads them from the backend every few minutes while there is a
connection, and soon after something was written (``ask``; ``APIClient.on_write`` calls
it). A screen that has just read its own list hands it over (``take``), so the badge and
the list never say different numbers. A backend that does not give a list has no badge
for it. The new messages are counted by the chat itself (``views/chat_news.py``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from api.client import APIClient
from api.errors import APIError
from api.models import (
    MEMORY_CANDIDATE,
    WRITE_FILE_KIND,
    Bills,
    IngestedFile,
    Memory,
    Proposal,
    Reminder,
    SystemStatus,
)
from views.bills import due_note, is_overdue, today
from views.system_status import problems
from views.ui_utils import is_unexpected

logger = logging.getLogger(__name__)

# The screens that may have a badge, as the menu calls them.
CHAT = "Чат"
BILLS = "Сметки"
REMINDERS = "Напомняния"
MEMORY = "Памет"
LILI_FILES = "Файлове на Лили"
FILES = "Файлове"
STATUS = "Състояние"

# How often (seconds) a list is read when nothing was written meanwhile: Lili writes in
# the background too (memories found after a chat, a message from Telegram).
READ_EVERY = 300.0
# While files are being read the number goes down by itself, and soon.
READ_EVERY_WHILE_BUSY = 15.0
# After a write: several come one after the other, and one reading is enough for them.
SETTLE_DELAY = 1.0


@dataclass(frozen=True)
class Badge:
    """``count`` things wait; ``hint`` says which; ``urgent`` ones are red."""

    count: int
    hint: str
    urgent: bool = False


Badges = dict[str, Badge | None]


def _badge(parts: list[tuple[int, str]], urgent: bool = False) -> Badge | None:
    """A badge for ``(how many, what they are)``; ``None`` when there is nothing."""
    parts = [(count, what) for count, what in parts if count]
    if not parts:
        return None
    hint = " · ".join(f"{what}: {count}" for count, what in parts)
    return Badge(sum(count for count, _what in parts), hint, urgent)


def chat_badge(count: int) -> Badge | None:
    """The new messages in the chats that are not before the user's eyes."""
    return _badge([(count, "нови съобщения")])


def bills_badges(data: Bills, day: date | None = None) -> Badges:
    """The bills past their due day (they make the badge red) and the nearly due
    ones."""
    day = day or today()
    late = sum(is_overdue(bill, day) for bill in data.bills)
    noted = sum(due_note(bill, day) is not None for bill in data.bills)
    return {
        BILLS: _badge(
            [(late, "просрочени"), (noted - late, "с близък падеж")], late > 0
        )
    }


def reminders_badges(data: list[Reminder], day: date | None = None) -> Badges:
    """The reminders whose next time is on ``day`` (today)."""
    day = day or today()
    count = sum(
        r.next_at is not None and r.next_at.astimezone().date() == day for r in data
    )
    return {REMINDERS: _badge([(count, "за днес")])}


def waiting_badges(data: tuple[list[Proposal], list[Memory]]) -> Badges:
    """What Lili asks to keep: the memories and rules, and the writes to her files."""
    proposals, candidates = data
    files = sum(p.kind == WRITE_FILE_KIND for p in proposals)
    return {
        MEMORY: _badge(
            [
                (len(proposals) - files, "предложения"),
                (len(candidates), "спомени, които чакат активиране"),
            ]
        ),
        LILI_FILES: _badge([(files, "предложения")]),
    }


def files_badges(data: list[IngestedFile]) -> Badges:
    """The files of the library that wait to be read or are being read."""
    count = sum(file.status in ("pending", "processing") for file in data)
    return {FILES: _badge([(count, "обработват се")])}


def status_badges(data: SystemStatus) -> Badges:
    """The parts of the system that do not work."""
    return {STATUS: _badge([(problems(data), "проблеми")], urgent=True)}


async def _read_waiting(client: APIClient) -> tuple[list[Proposal], list[Memory]]:
    """What waits for a yes: the proposals and the memories not active yet."""
    return await client.list_proposals(), await client.list_memories(MEMORY_CANDIDATE)


@dataclass(frozen=True)
class Source:
    """A list the badges are counted from."""

    name: str
    read: Callable[[APIClient], Awaitable[Any]]
    badges: Callable[[Any], Badges]
    # Read again after a write. The state of the system is not something a write changes,
    # and its checks take the backend up to 4 seconds.
    after_write: bool = True
    # Read more often while there is something to count.
    busy: bool = False


SOURCES = (
    Source("bills", lambda client: client.list_bills(), bills_badges),
    Source("reminders", lambda client: client.list_reminders(), reminders_badges),
    Source("proposals", _read_waiting, waiting_badges),
    Source("files", lambda client: client.list_files(), files_badges, busy=True),
    Source(
        "status",
        lambda client: client.system_status(),
        status_badges,
        after_write=False,
    ),
)
# The screens that hand over what they have read, and how it is counted.
TAKES: dict[str, Callable[[Any], Badges]] = {
    BILLS: bills_badges,
    REMINDERS: reminders_badges,
    STATUS: status_badges,
}


class BadgeWatch:
    """Keeps the badges of the menu; ``show(label, badge)`` draws one."""

    def __init__(
        self,
        api_client: APIClient,
        show: Callable[[str, Badge | None], None],
        online: Callable[[], bool],
    ):
        self.api_client = api_client
        self.show = show
        self.online = online
        self._asked = asyncio.Event()
        # When each list is to be read next, by the clock of the event loop.
        self._due = {source.name: 0.0 for source in SOURCES}
        self._missing: set[str] = set()

    def ask(self) -> None:
        """Something was written: read again soon."""
        self._asked.set()

    def start_over(self) -> None:
        """The backend answers (again), or it is another one: read every list."""
        self._missing.clear()
        self._due = dict.fromkeys(self._due, 0.0)
        self.ask()

    def take(self, label: str, data: Any) -> None:
        """The screen ``label`` has just read ``data``: count it, ask for nothing."""
        if label in TAKES:
            self._show(TAKES[label](data))

    def _show(self, badges: Badges) -> None:
        """Draw the badges that one list gives."""
        for label, badge in badges.items():
            self.show(label, badge)

    async def run(self) -> None:
        """Read what is due, then wait for the next one or for ``ask``; never ends."""
        clock = asyncio.get_running_loop().time
        while True:
            wait = None  # without a connection only ``ask`` starts a reading
            if self.online():
                await self._read_due(clock())
                wait = max(min(self._due.values()) - clock(), 0.0)
            try:
                await asyncio.wait_for(self._asked.wait(), wait)
            except TimeoutError:
                continue
            await asyncio.sleep(SETTLE_DELAY)
            self._asked.clear()
            for source in SOURCES:
                if source.after_write:
                    self._due[source.name] = 0.0

    async def _read_due(self, now: float) -> None:
        """Read the lists whose time has come, at once; one that is missing never."""
        due = [
            source
            for source in SOURCES
            if self._due[source.name] <= now and source.name not in self._missing
        ]
        for source in SOURCES:
            if self._due[source.name] <= now:
                self._due[source.name] = now + READ_EVERY
        await asyncio.gather(*(self._read(source, now) for source in due))

    async def _read(self, source: Source, now: float) -> None:
        """Read one list; one that fails keeps the badge it has until the next time."""
        try:
            badges = source.badges(await source.read(self.api_client))
        except Exception as ex:
            if isinstance(ex, APIError) and ex.status in (404, 405):
                logger.info("The backend does not give the %s: no badge.", source.name)
                self._missing.add(source.name)
                return
            logger.warning(
                "The badge of the %s was not read: %s",
                source.name,
                ex,
                exc_info=is_unexpected(ex),
            )
            return
        if source.busy and any(badges.values()):
            self._due[source.name] = now + READ_EVERY_WHILE_BUSY
        self._show(badges)
