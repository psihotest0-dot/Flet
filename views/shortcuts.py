"""The keyboard shortcuts of the chat: which key does what (pure, no Flet).

Only keys that do not depend on the layout of the keyboard, plus two letters that are
told in both alphabets: with the phonetic Bulgarian layout the keys of the Latin ``N``
and ``F`` are the Cyrillic ``н`` and ``ф``, and the app reads the character, not the
place of the key (on the BDS layout these letters are on other keys). The letters that
mean something else already (``Ctrl+C`` copies the selection) are left alone on purpose.

* ``Esc`` - stop the answer that is being written;
* ``F2`` - rename the open chat;
* ``Ctrl+N`` - a new chat;
* ``Ctrl+F`` - search in the conversations.
"""

from __future__ import annotations

STOP = "stop"
RENAME = "rename"
NEW_CHAT = "new_chat"
SEARCH = "search"

# With Ctrl: the Latin and the Cyrillic letter of the keys N and F.
_WITH_CTRL = {"n": NEW_CHAT, "н": NEW_CHAT, "f": SEARCH, "ф": SEARCH}


def shortcut_action(
    key: str,
    ctrl: bool = False,
    shift: bool = False,
    alt: bool = False,
    meta: bool = False,
) -> str | None:
    """What the key means in the chat (``STOP``, ``RENAME``, ...), or ``None``.

    A key with a modifier it does not use (``Ctrl+Esc``, ``Shift+F2``, ``Alt+Ctrl+N``)
    means nothing: those belong to the system or to another program.
    """
    if alt or meta or shift:
        return None
    name = (key or "").casefold()
    if not ctrl:
        return {"escape": STOP, "f2": RENAME}.get(name)
    return _WITH_CTRL.get(name)
