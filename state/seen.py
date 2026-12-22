"""What the user has seen of the conversations: up to when, and how many messages wait.

``Seen`` is what the chat (``views.chat_news``) has to remember between two runs, so that
a reminder that came while the window was closed is still pointed at when it opens. It is
kept in ``seen.json`` next to ``settings.json`` and not in it: it changes with every
message, and the settings hold the only key to the history (``user_id``). Losing it costs
nothing but the mark on a chat - an unreadable file is the same as none.

No text of a message is in it: only a time, the ids of chats and numbers.
"""

from __future__ import annotations

import logging
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict, PositiveInt

from state import settings as settings_module

logger = logging.getLogger(__name__)

SEEN_FILE_NAME = "seen.json"


class Seen(BaseModel):
    """Up to when the messages are accounted for, and what waits in which chat."""

    model_config = ConfigDict(extra="ignore")

    # When the newest message known of was written, by the clock of the backend;
    # ``None``: nothing was looked at yet.
    until: AwareDatetime | None = None
    # session id -> how many messages came there and were not seen.
    unread: dict[str, PositiveInt] = {}


def seen_file() -> Path:
    """Where it is kept: beside the settings, wherever those are."""
    return settings_module.SETTINGS_FILE.with_name(SEEN_FILE_NAME)


def load_seen() -> Seen:
    """What was seen up to the last run; an empty one when that is not known."""
    try:
        return Seen.model_validate_json(seen_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Seen()
    except (OSError, ValueError) as e:
        # Only the kind of the error: a validation error repeats what is in the file.
        logger.warning("Could not read %s: %s", SEEN_FILE_NAME, type(e).__name__)
        return Seen()


def save_seen(seen: Seen) -> bool:
    """Keep it for the next run; a failure is in the log and costs only the marks."""
    return settings_module.write_atomically(seen_file(), seen.model_dump_json())
