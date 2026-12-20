"""What the chat view needs to know about files attached to a conversation.

Pure functions, no Flet: which files can be attached, how a pasted text becomes a
file, how long a message may be. The limits are the backend's (``api/limits.py``); the
backend checks them again, this is only so the user hears about a problem before the
request and in Bulgarian.
"""

from __future__ import annotations

import json
import re
from pathlib import PurePath

from api.limits import (
    DOCUMENT_EXTENSIONS,
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MAX_ATTACHMENTS_TOTAL_BYTES,
    MAX_DOCUMENT_BYTES,
    MAX_PICTURE_MEGAPIXELS,
)

# Why a file is not taken, in the words of the user's screen; the first is also the
# answer to a 413, the second to a 422 of the backend.
FILE_TOO_BIG_TEXT = f"файлът е по-голям от {MAX_ATTACHMENT_BYTES >> 20} MB"
TOO_MANY_FILES_TEXT = (
    f"в разговора вече има {MAX_ATTACHMENTS} файла или файловете му надхвърлят "
    f"{MAX_ATTACHMENTS_TOTAL_BYTES >> 20} MB"
)
# Why a document (PDF, DOCX, EPUB…) is not taken: the paperclip sends it for its text.
DOCUMENT_TOO_BIG_TEXT = (
    f"документът е по-голям от {MAX_DOCUMENT_BYTES >> 20} MB — качи го в библиотеката "
    "(таб „Файлове“)"
)
DOCUMENT_TEXT_TOO_BIG_TEXT = (
    f"текстът му е над {MAX_ATTACHMENT_BYTES >> 20} MB — качи го в библиотеката "
    "(таб „Файлове“) и поискай обобщение с „Анализ“"
)
DOCUMENT_PICTURE_TOO_BIG_TEXT = (
    f"снимката е над {MAX_PICTURE_MEGAPIXELS} мегапиксела — намали резолюцията ѝ "
    "и я прикачи пак"
)
DOCUMENT_UNREADABLE_TEXT = "този вид документ не мога да прочета"
DOCUMENT_NO_TEXT = "в документа няма текст, който да прочета"
DOCUMENT_PASSWORD_TEXT = "документът е защитен с парола"
DOCUMENT_SLOW_TEXT = "четенето на документа отне твърде дълго"


def is_document(name: str) -> bool:
    """Whether the paperclip sends the file for its text (a PDF, a DOCX…), not as text."""
    return PurePath(name).suffix.lower() in DOCUMENT_EXTENSIONS


# A field that grows by this many characters at once got a paste: typing never does.
PASTE_THRESHOLD_CHARS = 3000


class NotAttachable(Exception):
    """The file cannot be attached.

    ``str()`` is for the user (``name: reason``, in Bulgarian); ``reason`` alone is
    for the log, which does not hold the names of the user's files.
    """

    def __init__(self, name: str, reason: str):
        super().__init__(f"{name}: {reason}")
        self.reason = reason


def estimate_message_tokens(text: str) -> int:
    """The way the backend counts a message: four bytes of UTF-8 a token."""
    return (len(text.encode("utf-8")) + 3) // 4


def read_text_file(raw: bytes, name: str) -> str:
    """The text of a file's bytes, or :class:`NotAttachable`.

    UTF-8 (with or without a byte order mark) first, then Windows-1251, which is what
    older Bulgarian files are written in. A NUL byte means the file is not text.
    """
    if len(raw) > MAX_ATTACHMENT_BYTES:
        raise NotAttachable(name, FILE_TOO_BIG_TEXT)
    if b"\x00" in raw:
        raise NotAttachable(name, "не е текстов файл")
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise NotAttachable(name, "не е текст в UTF-8 или Windows-1251")
    if not text.strip():
        raise NotAttachable(name, "файлът е празен")
    return text


def inserted_text(previous: str, current: str) -> str:
    """What was inserted into ``previous`` to make ``current`` (one insertion, as a paste is).

    The text before and after the insertion is the same in both, so the common start
    and the common end are taken away and what is left in ``current`` is the paste.
    """
    shortest = min(len(previous), len(current))
    start = 0
    while start < shortest and previous[start] == current[start]:
        start += 1
    end = 0
    while (
        end < shortest - start
        and previous[len(previous) - 1 - end] == current[len(current) - 1 - end]
    ):
        end += 1
    return current[start : len(current) - end]


_PYTHON = re.compile(
    r"^\s*(?:def |class |import |from \S+ import |if __name__)", re.MULTILINE
)


def guess_extension(text: str) -> str:
    """A file extension for a pasted text, by what it looks like; ``.txt`` when unsure."""
    head = text.lstrip()[:200].lower()
    if head.startswith(("<?xml",)):
        return ".xml"
    if head.startswith(("<!doctype html", "<html")):
        return ".html"
    if head[:1] in "{[":
        try:
            json.loads(text)
            return ".json"
        except ValueError:
            pass
    if re.search(r"^package \w+", text, re.MULTILINE) and "func " in text:
        return ".go"
    if _PYTHON.search(text):
        return ".py"
    return ".txt"


def paste_file_name(text: str, taken: set[str]) -> str:
    """``paste_1.go``, ``paste_2.txt``...: the first number that is not in ``taken``."""
    extension = guess_extension(text)
    number = 1
    while f"paste_{number}{extension}" in taken or f"paste_{number}" in {
        t.rsplit(".", 1)[0] for t in taken
    }:
        number += 1
    return f"paste_{number}{extension}"
