"""Whether a chat is still the one on the screen: the question after every wait.

What the chat asks the backend takes time, and the person may open another chat
meanwhile; what comes back belongs to the chat it was asked for. So a method that waits
takes ``session_id = self.session_id`` before its first ``await``, and after each one asks
``_is_open`` or ``_is_free`` before it touches the screen or what is kept for the open chat.
``tests/test_chat_open.py`` reads the code of ``ChatView`` and of its parts for it.

Works on ``session_id``, ``_is_streaming`` and ``_emptying`` of the view.
"""

from __future__ import annotations


class ChatOpenMixin:
    """The one place where ``ChatView`` compares a chat with the open one."""

    def _is_open(self, session_id: str | None) -> bool:
        """Whether this chat is the one on the screen now."""
        return session_id == self.session_id

    def _is_free(self, session_id: str | None) -> bool:
        """Whether it is on the screen and no answer is being written there.

        What was read before an answer began lacks it and must not be drawn over it.
        """
        return self._is_open(session_id) and not self._is_streaming

    def _may_begin_turn(self) -> bool:
        """Whether something may be sent in the open chat.

        Not while an answer is being written, nor while the conversation is on its way
        to the archive (``_clear_on_backend``).
        """
        return not self._is_streaming and not self._is_open(self._emptying)
