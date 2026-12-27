"""What is typed and not sent belongs to its chat: a draft for each one.

``ChatDraftsMixin`` is the part of ``ChatView`` that takes the text of the message field
away when another chat is opened and gives it back when the person returns. The list of
the chats marks the ones that have something begun (and the ones with something new,
``views.chat_news``: one place makes the options of the list). The draft of the open
chat is the field itself, so ``_drafts`` only holds the ones of the others.

The drafts live as long as the window: they are not written into ``settings.json``, which
holds the only key to the conversations and is no place for texts.

It is a part of ``ChatView`` and not a class of its own: it works on ``input_field``,
``session_dropdown``, ``session_id`` and ``_drafts``, which ``ChatView.__init__`` creates.
"""

from __future__ import annotations

import flet as ft

from views.chat_news import NEWS_ICON
from views.ui_utils import safe_update

# Beside the name of a chat with a message that was begun, in the open list.
DRAFT_ICON = ft.Icons.EDIT_NOTE


class ChatDraftsMixin:
    """The unsent text of each chat of ``ChatView``."""

    def _swap_draft(self, session_id: str) -> None:
        """Leave what is typed with the open chat and take out what ``session_id`` has."""
        self._keep_draft(self.session_id, self.input_field.value or "")
        self._set_input(self._drafts.pop(session_id, ""))
        self._mark_chats()

    def _keep_draft(self, session_id: str, text: str) -> None:
        """Remember ``text`` as the draft of a chat; blanks are no draft."""
        if text.strip():
            self._drafts[session_id] = text
        else:
            self._drafts.pop(session_id, None)

    def _move_draft(self, old_id: str, new_id: str) -> None:
        """A chat goes on under a new id: what is typed in it goes along."""
        if old_id == new_id:
            return
        text = (
            self.input_field.value or ""
            if old_id == self.session_id
            else self._drafts.get(old_id, "")
        )
        self._put_input(old_id, "")
        self._keep_draft(new_id, text)

    def _put_input(self, session_id: str, text: str) -> None:
        """Put ``text`` into the message field of a chat, whichever is the open one now.

        For what ends after a wait: the person may have gone to another chat meanwhile,
        and the field is that one's.
        """
        if session_id == self.session_id:
            self._set_input(text)
            safe_update(self, self.input_field)
        else:
            self._keep_draft(session_id, text)
            self._mark_chats()

    def _swap_input(
        self, session_id: str, text: str, instead: str, part: str, by: str
    ) -> None:
        """After a wait: ``instead`` in the field of a chat, if it still holds ``text``.

        The person may have gone on typing meanwhile: then only ``part`` is replaced
        ``by`` its other words, and what they have added stays.
        """
        now = self._drafts.get(session_id, "")
        if session_id == self.session_id:
            now = self.input_field.value or ""
        if now.strip() != text.strip():
            instead = now.replace(part, by, 1)
        self._put_input(session_id, instead)

    def _keep_unsent(self, session_id: str, text: str) -> None:
        """A message that was not sent waits in its chat, before what is begun there."""
        begun = self._drafts.get(session_id, "")
        if session_id == self.session_id:
            begun = self.input_field.value or ""
        self._put_input(session_id, "\n\n".join(filter(None, (text, begun))))

    def _mark_chats(self) -> None:
        """Show in the list which chats have something new or a message that was begun.

        The options are made anew: Flet freezes one that took the place of another with
        the same key, and a frozen control raises when it is changed.
        """
        self.session_dropdown.options = [
            ft.DropdownOption(
                key=option.key,
                text=option.text,
                leading_icon=NEWS_ICON if option.key in self._seen.unread else None,
                trailing_icon=DRAFT_ICON if option.key in self._drafts else None,
            )
            for option in self.session_dropdown.options
        ]
        safe_update(self, self.session_dropdown)
