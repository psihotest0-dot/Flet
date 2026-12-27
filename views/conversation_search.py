"""Looking for words in the conversations: reading them, matching, the piece to show.

The backend has no search in the messages, so the app reads the conversations (a page at
a time, through ``APIClient``) and looks in them itself; ``views.search_dialog`` is the
window over it. No Flet here.

A message is found when every word of the query is in it, in any case and anywhere in a
word ("смет" finds "сметка"). Where the words stand one after another, that is the place
that is shown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from api.client import APIClient
from api.models import Message

# One letter is in almost every message.
MIN_QUERY_CHARS = 2
# The most messages the backend gives at once, and how many such pages of one
# conversation are read, from the newest back.
PAGE_SIZE = 200
MAX_PAGES = 10
# The piece of a message in the list of what was found.
SNIPPET_BEFORE = 50
SNIPPET_CHARS = 240
# How many messages on each side of the found one are shown with it.
CONTEXT_MESSAGES = 30

# The signs of Markdown that stand inside words and would keep "**ток**" from being read.
_MARKUP = re.compile(r"\*\*|`+")


@dataclass(frozen=True)
class SearchedMessage:
    """A message as it is searched and shown: its text without the signs of Markdown."""

    by_user: bool
    text: str
    when: datetime | None


@dataclass(frozen=True)
class Conversation:
    """A conversation that was read: the messages oldest first.

    ``cut``: it has older ones that were not read (more than ``MAX_PAGES`` pages).
    """

    session_id: str
    name: str
    archived: bool
    messages: tuple[SearchedMessage, ...]
    cut: bool = False


@dataclass(frozen=True)
class Found:
    """A message with the words of the query, by its place in its conversation."""

    conversation: Conversation
    index: int

    @property
    def message(self) -> SearchedMessage:
        """The message itself."""
        return self.conversation.messages[self.index]


def plain_text(content: str) -> str:
    """The text of a message without the signs of Markdown that stand inside words."""
    return _MARKUP.sub("", content).strip()


async def read_conversation(
    api_client: APIClient, session_id: str, name: str, archived: bool
) -> Conversation:
    """Read a conversation back to its start, or ``MAX_PAGES`` pages of it."""
    messages: list[Message] = []
    before = None
    cut = False
    for page_number in range(1, MAX_PAGES + 1):
        page = await api_client.get_messages(session_id, limit=PAGE_SIZE, before=before)
        messages[:0] = page
        # Without an id "older than this" cannot be asked for.
        before = page[0].id if len(page) >= PAGE_SIZE else None
        if before is None:
            break
        cut = page_number == MAX_PAGES
    return Conversation(
        session_id,
        name,
        archived,
        tuple(
            SearchedMessage(m.role == "user", plain_text(m.content), m.created_at)
            for m in messages
            if m.role in ("user", "assistant") and (m.content or "").strip()
        ),
        cut,
    )


def _words(query: str) -> list[str]:
    """What is looked for, word by word, without the difference of case."""
    return plain_text(query).split()


def is_query(query: str) -> bool:
    """Whether there is enough in ``query`` to look for."""
    return len("".join(_words(query))) >= MIN_QUERY_CHARS


def _together(words: list[str]) -> re.Pattern:
    """The words one after another, whatever blanks or new lines are between them."""
    return re.compile(r"\s+".join(map(re.escape, words)), re.IGNORECASE)


def find_messages(conversations: list[Conversation], query: str) -> list[Found]:
    """The messages with every word of ``query``, the newest first."""
    if not is_query(query):
        return []
    patterns = [_together([word]) for word in _words(query)]
    found = [
        Found(conversation, index)
        for conversation in conversations
        for index, message in enumerate(conversation.messages)
        if all(pattern.search(message.text) for pattern in patterns)
    ]
    # A message without a time (an old backend) goes to the end.
    found.sort(key=lambda f: f.message.when.timestamp() if f.message.when else 0.0)
    found.reverse()
    return found


def _pattern_in(text: str, query: str) -> re.Pattern:
    """What to mark in ``text``: the words together when they stand so, or each of them."""
    words = _words(query)
    together = _together(words)
    if together.search(text):
        return together
    longest_first = sorted(words, key=len, reverse=True)
    return re.compile("|".join(map(re.escape, longest_first)), re.IGNORECASE)


def marked(text: str, query: str) -> list[tuple[str, bool]]:
    """``text`` in pieces, each with whether it is what was looked for."""
    pieces = []
    end = 0
    for match in _pattern_in(text, query).finditer(text):
        if match.start() > end:
            pieces.append((text[end : match.start()], False))
        pieces.append((match.group(), True))
        end = match.end()
    if end < len(text):
        pieces.append((text[end:], False))
    return pieces


def snippet(text: str, query: str) -> list[tuple[str, bool]]:
    """The piece of a message around the first place found, on one line, as ``marked``."""
    line = " ".join(text.split())
    match = _pattern_in(line, query).search(line)
    start = max(0, match.start() - SNIPPET_BEFORE) if match else 0
    if start:
        # From the start of a word, unless the found one is part of a very long one.
        blank = line.find(" ", start, match.start())
        start = blank + 1 if blank >= 0 else start
    piece = line[start : start + SNIPPET_CHARS]
    pieces = marked(piece, query)
    if start:
        pieces.insert(0, ("… ", False))
    if start + SNIPPET_CHARS < len(line):
        pieces.append((" …", False))
    return pieces
