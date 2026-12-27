"""State management for application settings."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationInfo, field_validator

logger = logging.getLogger(__name__)

SETTINGS_FILE = Path(__file__).resolve().parent.parent / "settings.json"

# The good copies of one person: ``settings.json.bak`` and the last of each earlier day.
COPIES_KEPT = 5

DEFAULT_BASE_URL = "http://localhost:8080"

# How the user's own messages are labelled in the chat, and the longest name the
# label is allowed to be (the settings dialog enforces the same limit).
DEFAULT_DISPLAY_NAME = "Ти"
MAX_DISPLAY_NAME_CHARS = 40

# How the window looks: the dark theme (what the app always had) or the light one.
THEME_DARK = "dark"
THEME_LIGHT = "light"
THEMES = (THEME_DARK, THEME_LIGHT)

# The main colours of the window, and what one part of it may have for itself. What each
# is called and looks like is in ``views/theme.py`` (``SHADES``).
COLORS = ("blue", "cyan", "teal", "green", "purple")
PART_COLORS = (*COLORS, "pink", "gold", "plain")
FOLLOW_MAIN = "main"  # no colour of its own: the main one, whichever that is
NAMES_MUTED = "muted"  # the names over the messages: grey, or as the text under them
NAMES_OWN = "own"

# How the window looks: field of ``Settings`` -> (default, everything it may be). The
# defaults are what the app had before there was a choice.
LOOK: dict[str, tuple[str, tuple[str, ...]]] = {
    "theme": (THEME_DARK, THEMES),
    "color": ("blue", COLORS),
    # The background of the window and the letters on it (``GROUNDS`` of the theme).
    "background": ("standard", ("standard", "soft", "warm", "tinted")),
    "lili_color": ("pink", PART_COLORS),
    "your_color": (FOLLOW_MAIN, (FOLLOW_MAIN, *PART_COLORS)),
    "tabs_color": (FOLLOW_MAIN, (FOLLOW_MAIN, *PART_COLORS)),
    "names_color": (NAMES_MUTED, (NAMES_MUTED, NAMES_OWN)),
}

# The window: how big it starts, and the least it may be.
WINDOW_SIZE = (1100, 800)
MIN_WINDOW_SIZE = (720, 520)
# No screen is wider; a number over it is a mistake in the file.
MAX_WINDOW_SIDE = 20_000

# Writes go one at a time. Flet 1.x runs every event handler on the event loop,
# so two saves cannot overlap there any more; the lock stays for a save from a
# thread (``asyncio.to_thread``, a test), where an interleaved write would cost
# the user their settings.
_WRITE_LOCK = threading.Lock()

# Matches the identifying fields even when the surrounding document is broken.
_SCALAR_FIELD_PATTERN = re.compile(
    r'"(?P<key>base_url|user_id|session_id)"\s*:\s*"(?P<value>[^"\\]*)"'
)


def _clean_str(value: Any) -> str | None:
    """Return ``value`` as a stripped string, or ``None`` when it is empty."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, (int, float)):
        stripped = str(value).strip()
        return stripped or None
    return None


def _coerce_chat_sessions(value: Any) -> list[dict]:
    """Normalise the persisted chat list into ``{"id": ..., "name": ...}`` dicts.

    Hand-edited and legacy files may hold bare chat names, a single entry
    instead of a list, or a JSON encoded string. None of that may invalidate
    the whole settings document, because validating the file must never cost
    the user their ``user_id``/``session_id``.
    """
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                return _coerce_chat_sessions(json.loads(text))
            except json.JSONDecodeError:
                pass
        return [{"name": text}]
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []

    chat_sessions: list[dict] = []
    for entry in value:
        if isinstance(entry, str):
            name = entry.strip()
            if name:
                chat_sessions.append({"name": name})
            continue
        if not isinstance(entry, dict):
            continue

        session_id = _clean_str(entry.get("id")) or _clean_str(entry.get("session_id"))
        name = _clean_str(entry.get("name")) or _clean_str(entry.get("title"))

        cleaned: dict[str, str] = {}
        if session_id:
            cleaned["id"] = session_id
        if name:
            cleaned["name"] = name
        if cleaned:
            chat_sessions.append(cleaned)
    return chat_sessions


# The model a conversation is sent to besides the default: "cloud" - the paid model for the
# whole conversation, "home" - only the local one, nothing goes to the cloud. A conversation
# that is not in ``Settings.cloud_modes`` follows the backend's default ("auto").
CLOUD_MODES = ("cloud", "home")


class Settings(BaseModel):
    """Application settings, loaded from and saved to a local JSON file."""

    model_config = ConfigDict(extra="ignore")

    base_url: str = DEFAULT_BASE_URL
    user_id: str | None = None
    session_id: str | None = None
    chat_sessions: list[dict] = []
    # Left over from earlier versions, when "delete chat" only started a new session
    # and kept the old id here as the key to the history that stayed on the backend.
    # Deleting a chat now deletes it on the backend and adds nothing here; the field
    # stays so that old entries survive saving the settings.
    archived_chats: list[dict] = []
    display_name: str = DEFAULT_DISPLAY_NAME
    # session id -> "cloud" | "home"; see CLOUD_MODES.
    cloud_modes: dict[str, str] = {}
    # The folder of a project of code -> its files the person has taken out: they are
    # not read, also when the folder is looked at again (views.chat_project).
    project_skips: dict[str, list[str]] = {}
    # The look (see LOOK); a file from before one of these was a choice does not have it.
    theme: str = LOOK["theme"][0]
    color: str = LOOK["color"][0]
    background: str = LOOK["background"][0]
    lili_color: str = LOOK["lili_color"][0]
    your_color: str = LOOK["your_color"][0]
    tabs_color: str = LOOK["tabs_color"][0]
    names_color: str = LOOK["names_color"][0]
    # The window as it was left: its size when it is not maximised, and whether it was.
    window_width: int = WINDOW_SIZE[0]
    window_height: int = WINDOW_SIZE[1]
    window_maximized: bool = False

    def snapshot(self) -> Settings:
        """A copy of the settings, for ``restore`` after a change that was not saved."""
        return self.model_copy(deep=True)

    def restore(self, snapshot: Settings) -> None:
        """Put the fields of ``snapshot`` back into this very object.

        The object is shared (``main`` and the chat view hold the same one), so it is
        changed in place and not replaced.
        """
        for name in type(self).model_fields:
            setattr(self, name, getattr(snapshot, name))

    @field_validator("cloud_modes", mode="before")
    @classmethod
    def _validate_cloud_modes(cls, value: Any) -> dict[str, str]:
        """Only ``cloud`` and ``home`` are kept: a chat without an entry is "auto"."""
        if not isinstance(value, dict):
            return {}
        return {
            key: mode
            for key, mode in value.items()
            if isinstance(key, str) and key and mode in CLOUD_MODES
        }

    @field_validator("project_skips", mode="before")
    @classmethod
    def _validate_project_skips(cls, value: Any) -> dict[str, list[str]]:
        """Folder -> the paths that are texts; anything else is left out."""
        if not isinstance(value, dict):
            return {}
        return {
            folder: [path for path in paths if isinstance(path, str)]
            for folder, paths in value.items()
            if isinstance(folder, str) and isinstance(paths, list)
        }

    @field_validator(*LOOK, mode="before")
    @classmethod
    def _validate_look(cls, value: Any, info: ValidationInfo) -> str:
        """An unknown theme or colour becomes the default one of ``LOOK``."""
        default, choices = LOOK[info.field_name or ""]
        return value if value in choices else default

    @field_validator("window_width", "window_height", mode="before")
    @classmethod
    def _validate_window_side(cls, value: Any, info: ValidationInfo) -> int:
        """A size no window can have (or no number) becomes the standard one."""
        side = 0 if info.field_name == "window_width" else 1
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return WINDOW_SIZE[side]
        if not MIN_WINDOW_SIZE[side] <= value <= MAX_WINDOW_SIDE:
            return WINDOW_SIZE[side]
        return round(value)

    @field_validator("window_maximized", mode="before")
    @classmethod
    def _validate_window_maximized(cls, value: Any) -> bool:
        """Only a plain ``true``."""
        return value is True

    @field_validator("base_url", mode="before")
    @classmethod
    def _validate_base_url(cls, value: Any) -> str:
        """An empty address is the default one."""
        return _clean_str(value) or DEFAULT_BASE_URL

    @field_validator("display_name", mode="before")
    @classmethod
    def _validate_display_name(cls, value: Any) -> str:
        """Cut to ``MAX_DISPLAY_NAME_CHARS``; an empty name is the default one."""
        name = _clean_str(value)
        return name[:MAX_DISPLAY_NAME_CHARS].strip() if name else DEFAULT_DISPLAY_NAME

    @field_validator("user_id", "session_id", mode="before")
    @classmethod
    def _validate_optional_id(cls, value: Any) -> str | None:
        """An empty id is none."""
        return _clean_str(value)

    @field_validator("chat_sessions", "archived_chats", mode="before")
    @classmethod
    def _validate_chat_sessions(cls, value: Any) -> list[dict]:
        """Also the lists of old and hand-edited files."""
        return _coerce_chat_sessions(value)


def _sanitize_json(text: str) -> str:
    """Drop comments and trailing commas outside of string literals.

    Hand-edited settings files frequently keep a trailing comma after the last
    entry (``..., }]``). ``str.replace``/regex approaches would also mangle URLs
    such as ``http://localhost:8080``, so the document is scanned instead.
    """
    out: list[str] = []
    in_string = False
    escaped = False
    index = 0
    length = len(text)

    while index < length:
        char = text[index]

        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue

        if char == '"':
            in_string = True
            out.append(char)
            index += 1
            continue

        if char == "/" and index + 1 < length:
            next_char = text[index + 1]
            if next_char == "/":
                line_end = text.find("\n", index)
                index = length if line_end == -1 else line_end
                continue
            if next_char == "*":
                block_end = text.find("*/", index + 2)
                index = length if block_end == -1 else block_end + 2
                continue

        if char == ",":
            lookahead = index + 1
            while lookahead < length and text[lookahead] in " \t\r\n":
                lookahead += 1
            if lookahead < length and text[lookahead] in "}]":
                index += 1
                continue

        out.append(char)
        index += 1

    return "".join(out)


def _decode_settings_text(text: str) -> tuple[dict[str, Any] | None, bool]:
    """Parse the file contents.

    Returns ``(data, repaired)`` where ``repaired`` tells the caller that the
    document was only readable after sanitising it, so the file has to be
    rewritten in canonical form. ``data`` is ``None`` when nothing usable can
    be recovered from the text.
    """
    for candidate, repaired in ((text, False), (_sanitize_json(text), True)):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data, repaired
        logger.error("Settings file does not contain a JSON object.")
        return None, repaired
    return None, False


def _salvage_fields(text: str) -> dict[str, Any]:
    """Best-effort extraction of the identifying fields from broken JSON."""
    salvaged: dict[str, Any] = {}
    for match in _SCALAR_FIELD_PATTERN.finditer(text):
        key = match.group("key")
        value = match.group("value").strip()
        if value and key not in salvaged:
            salvaged[key] = value
    return salvaged


def _backup_broken_settings() -> None:
    """Move an unreadable settings file aside instead of deleting it."""
    backup_file = SETTINGS_FILE.with_name(f"settings.json.broken.{int(time.time())}")
    try:
        SETTINGS_FILE.rename(backup_file)
        logger.info("Unreadable settings file backed up to %s", backup_file)
    except OSError as backup_error:
        logger.error("Failed to backup unreadable settings file: %s", backup_error)


@dataclass(frozen=True)
class SettingsCopy:
    """A good copy of the settings, and when it was made."""

    settings: Settings
    made: datetime


@dataclass(frozen=True)
class FoundSettings:
    """What the file gives, and a copy when it gives no ``user_id`` but a copy does."""

    settings: Settings
    copy: SettingsCopy | None = None


def _backup_file() -> Path:
    """``settings.json.bak``: the settings as they were last read without trouble."""
    return SETTINGS_FILE.with_name(SETTINGS_FILE.name + ".bak")


def _dated_copies() -> list[Path]:
    """The older copies, ``settings.json.bak.2026-12-27_211045``: the newest first."""
    return sorted(
        SETTINGS_FILE.parent.glob(_backup_file().name + ".*"),
        key=lambda path: path.name,
        reverse=True,
    )


def _read_copy(path: Path) -> SettingsCopy | None:
    """The settings kept in ``path``, if they can be read and hold a ``user_id``."""
    try:
        text = path.read_text(encoding="utf-8-sig")
        made = datetime.fromtimestamp(path.stat().st_mtime)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        logger.error("Could not read %s: %s", path.name, e)
        return None
    data, _ = _decode_settings_text(text)
    if data is None:
        return None
    try:
        settings = Settings(**data)
    except TypeError, ValueError:
        return None
    return SettingsCopy(settings, made) if settings.user_id else None


def _last_copy(user_id: str | None = None) -> SettingsCopy | None:
    """The newest copy that can be used; with ``user_id``: the newest of that person."""
    for path in (_backup_file(), *_dated_copies()):
        copy = _read_copy(path)
        if copy is not None and user_id in (None, copy.settings.user_id):
            return copy
    return None


def _set_copy_aside(user_id: str) -> bool:
    """Give the last copy its date, when a new one may not take its place.

    A copy of an earlier day is worth keeping: what was lost since may be in it. A copy
    with another ``user_id`` is the only key to that history. ``False``: such a one
    could not be moved, so nothing may be written over it.
    """
    backup = _backup_file()
    copy = _read_copy(backup)
    if copy is None:
        return True
    same_person = copy.settings.user_id == user_id
    if same_person and copy.made.date() >= datetime.now().date():
        return True
    try:
        backup.replace(backup.with_name(f"{backup.name}.{copy.made:%Y-%m-%d_%H%M%S}"))
    except OSError as e:
        logger.warning("Could not give %s its date: %s", backup.name, e)
        return same_person
    return True


def _drop_old_copies(user_id: str) -> None:
    """Leave the newest ``COPIES_KEPT`` of this person; those of another one all stay."""
    kept = 1  # settings.json.bak itself
    for path in _dated_copies():
        copy = _read_copy(path)
        if copy is None or copy.settings.user_id != user_id:
            continue
        kept += 1
        if kept > COPIES_KEPT:
            try:
                path.unlink()
            except OSError as e:
                logger.warning("Could not remove the old copy %s: %s", path.name, e)


def _remember_good_copy(settings: Settings) -> None:
    """Keep settings that were just read without trouble in ``settings.json.bak``.

    The copy is taken when the file is read, not when it is saved, so a crash in
    the middle of a save cannot spoil both. Only settings with a ``user_id`` are
    worth keeping, and the copy is rewritten only when it changed. The last one of each
    earlier day stays under its date, ``COPIES_KEPT`` in all.
    """
    if not settings.user_id:
        return
    text = settings.model_dump_json(indent=4)
    backup = _backup_file()
    try:
        if backup.read_text(encoding="utf-8") == text:
            return
    except OSError, ValueError:
        pass  # missing or unreadable: write it anew
    if not _set_copy_aside(settings.user_id) or not write_atomically(backup, text):
        logger.warning("Could not refresh %s.", backup.name)
        return
    _drop_old_copies(settings.user_id)


def _completed(settings: Settings, copy: Settings) -> Settings:
    """``settings`` with what they lack taken from a good copy.

    What the file itself says wins: it is newer than the copy.
    """
    said = {
        name: getattr(settings, name)
        for name in settings.model_fields_set
        if getattr(settings, name) not in (None, "", [], {})
    }
    return copy.model_copy(update=said)


def use_copy(copy: SettingsCopy) -> Settings:
    """Make the settings of a copy the current ones."""
    settings = copy.settings
    # Only the first 8 characters, like everywhere else in the log.
    logger.warning(
        "settings.json gave no user_id; restored user_id=%s session_id=%s from the "
        "copy of %s",
        (settings.user_id or "")[:8],
        (settings.session_id or "")[:8],
        f"{copy.made:%Y-%m-%d %H:%M}",
    )
    save_settings(settings)
    return settings


def load_settings() -> Settings:
    """The settings, from the last good copy when the file has no ``user_id``.

    ``main`` asks the person first (:func:`find_settings`).
    """
    found = find_settings()
    return found.settings if found.copy is None else use_copy(found.copy)


def find_settings() -> FoundSettings:
    """Read the settings from the local JSON file.

    A hand-edited file must never cost the user their identity: ``user_id`` and
    ``session_id`` are what keep the chat, memory and file history reachable on
    the backend. The file is therefore repaired in place whenever possible and
    only moved aside when it holds no recoverable data at all. When it gives no
    ``user_id`` - it is gone, empty, or holds everything but that - the last good copy
    is found too; nothing is written before somebody has chosen (:func:`use_copy`).
    """
    if not SETTINGS_FILE.exists():
        # Without a copy: the very first start.
        return FoundSettings(Settings(), _last_copy())

    try:
        text = SETTINGS_FILE.read_text(encoding="utf-8-sig")
    except (OSError, ValueError) as e:
        # ValueError covers a file that is not UTF-8 decodable at all.
        logger.error("Failed to read settings file: %s", e)
        return _found_without_file()

    data, repaired = _decode_settings_text(text)

    if data is None:
        return _salvaged(text)

    try:
        settings = Settings(**data)
    except (TypeError, ValueError) as e:
        # The JSON itself is readable, so the file is kept for the user to fix;
        # only the offending values fall back to their defaults.
        logger.error("Failed to parse settings values, using defaults: %s", e)
        return _found_without_file()

    if not settings.user_id:
        # Readable, but without the key to the history (edited by hand, half copied).
        copy = _last_copy()
        if copy is not None:
            copy = SettingsCopy(_completed(settings, copy.settings), copy.made)
            return FoundSettings(settings, copy)

    if repaired:
        logger.warning(
            "settings.json was not valid JSON (trailing commas/comments); "
            "it has been rewritten in canonical form."
        )
        save_settings(settings)
    _remember_good_copy(settings)
    return FoundSettings(settings)


def _found_without_file() -> FoundSettings:
    """Nothing of the file can be used. It is moved aside only when there is a copy:
    then something is saved in its place."""
    copy = _last_copy()
    if copy is not None:
        _backup_broken_settings()
    return FoundSettings(Settings(), copy)


def _salvaged(text: str) -> FoundSettings:
    """What can be had from a file that is no JSON; the file itself is moved aside."""
    salvaged = _salvage_fields(text)
    _backup_broken_settings()
    if not salvaged.get("user_id"):
        # An empty or zeroed file (a power cut right after a save) or one whose
        # user_id cannot be read: the last good copy keeps the identity.
        copy = _last_copy()
        if copy is not None:
            return FoundSettings(Settings(**salvaged), copy)
    if not salvaged:
        # Nothing recoverable: the app starts with a fresh user_id, and the
        # old history can only be reached again from the backup file.
        logger.warning(
            "Settings file was unreadable and held no ids; starting with defaults."
        )
        return FoundSettings(Settings())
    # The ids outlived the document: keep them instead of minting new ones.
    settings = Settings(**salvaged)
    if settings.user_id:
        # The copy of the same person has the other chats, whose ids are the only keys
        # to them, and the look.
        copy = _last_copy(settings.user_id)
        if copy is not None:
            settings = _completed(settings, copy.settings)
    # Only the first 8 characters, like everywhere else in the log: the full
    # ids are the key to the history and stay in settings.json.
    logger.warning(
        "Settings file was unreadable; recovered user_id=%s session_id=%s",
        (settings.user_id or "")[:8],
        (settings.session_id or "")[:8],
    )
    save_settings(settings)
    return FoundSettings(settings)


def write_atomically(path: Path, text: str) -> bool:
    """Replace ``path`` with ``text`` so that a crash leaves the old or the new file.

    The text goes to a temporary file with a unique name next to ``path`` and is
    forced to the disk (``fsync``) before it takes the place of the old file:
    without that, a power cut right after the replace could leave an empty or
    zeroed file behind. Returns ``False`` and logs the reason on failure.
    """
    with _WRITE_LOCK:
        temp_file: Path | None = None
        try:
            # The prefix is git-ignored (settings.tmp.*).
            fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix="settings.tmp.")
            temp_file = Path(temp_name)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_file, path)
            return True
        except (OSError, ValueError) as e:
            logger.error("Failed to save %s: %s", path.name, e)
            try:
                if temp_file is not None and temp_file.exists():
                    temp_file.unlink()
            except OSError as unlink_error:
                logger.warning(
                    "Failed to remove temporary file %s: %s", temp_file, unlink_error
                )
            return False


def save_settings(settings: Settings) -> bool:
    """Save settings to the local JSON file (see :func:`write_atomically`)."""
    try:
        text = settings.model_dump_json(indent=4)
    except ValueError as e:
        logger.error("Failed to save settings to file: %s", e)
        return False
    return write_atomically(SETTINGS_FILE, text)
