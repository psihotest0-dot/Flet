"""The events of a chat turn, as the backend streams them (``docs/openapi.yaml``).

``/chat/stream`` and ``/chat/regenerate`` write the same Server-Sent Events frames,
so one reader serves both (``APIClient._stream_sse``). ``parse_frame`` turns a frame
into typed events, so that the chat never has to tell a dict from a string:

* :class:`TextChunk` - a piece of the answer;
* :class:`Sources` - the documents and memories it is based on (more may follow);
* :class:`Proposals` - the writes the assistant asks the user to confirm;
* :class:`ModelUsed` - who gave the answer (only while a paid model is configured);
* :class:`Queued` - the request waits for another reply in the same conversation;
* :class:`Remembered` - the person's memories a planned answer used (only for a request
  that asked for them, ``plan_events``);
* :class:`Noted` - the line "📅 Запомних: …" when the message told an event of the person's
  future with its day that was kept (P154; only for a request that asked for it,
  ``noted_events``);
* :class:`Status` - what the reply is doing while no text shows ("Търся в книгите…";
  only for a request that asked for them, ``status_events``);
* :class:`Replace` - the answer as it is stored, to show in place of all the text of the
  turn: the turn was asked again after its first answer had streamed (only for a request
  that asked for it, ``replace_events``; an older client would have added it as text);
* :class:`AwaitsYes` - the answer closes with a question of the server that waits for
  "да" or "не", for the two buttons under it (only for a request that asked for it,
  ``yes_events``; the rule is the backend's, the client has no second one);
* :class:`Working` - a frame with nothing to show (the model's reasoning, which
  clients hide): the backend is alive, and that is all it says.

An ``event: error`` frame raises :class:`~api.errors.StreamError`. What the model
wrote and what the documents say never reach the log: an undecodable frame is
reported by its size only.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from api.errors import StreamError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TextChunk:
    """A piece of the answer."""

    text: str


@dataclass(frozen=True)
class Sources:
    """Where the answer comes from: ``SourceInfo`` entries as the backend sent them."""

    items: list[Any]


@dataclass(frozen=True)
class Proposals:
    """The writes the assistant asked for in this turn: ``Proposal`` entries, as sent."""

    items: list[Any]


@dataclass(frozen=True)
class ModelUsed:
    """Who gave the answer: ``{"provider": "local"}`` or ``{"provider": ..., "model": ...}``."""

    who: dict[str, Any]


@dataclass(frozen=True)
class Working:
    """A frame with nothing to show; the stream is alive."""


@dataclass(frozen=True)
class Queued:
    """The request waits: another reply in the same conversation is still being written.

    Only a request that asked for it (``queue_events``) is sent this, and before anything
    else; the answer follows when the other one is done.
    """


@dataclass(frozen=True)
class Remembered:
    """The memories a planned answer used: the start of each, for "Лили си спомни"."""

    items: list[str]


@dataclass(frozen=True)
class Noted:
    """The event of the future the message told and the backend kept, as a line to show."""

    text: str


@dataclass(frozen=True)
class Status:
    """What the reply is doing now; the next text, or the next status, takes its place."""

    text: str


@dataclass(frozen=True)
class Replace:
    """The answer as the history keeps it, to show in place of everything streamed."""

    text: str


@dataclass(frozen=True)
class AwaitsYes:
    """The answer waits for "да" or "не" (a bill, a reminder, a task, a memory to forget)."""


StreamEvent = (
    TextChunk
    | Sources
    | Proposals
    | ModelUsed
    | Working
    | Queued
    | Remembered
    | Noted
    | Status
    | Replace
    | AwaitsYes
)


def _stream_error_text(data: str) -> str:
    """The text of an ``event: error`` frame.

    The backend sends ``{"error": "..."}`` (with a ``request_id`` to find the
    cause in its log); a plain-text frame is used as it is.
    """
    try:
        payload = json.loads(data)
    except json.JSONDecodeError:
        return data
    if isinstance(payload, dict) and payload.get("error"):
        return str(payload["error"])
    return data


def _sources_frame(data: str) -> list[StreamEvent]:
    try:
        parsed = json.loads(data)
    except json.JSONDecodeError as e:
        logger.error(
            "Could not decode the sources frame (%d characters): %s", len(data), e
        )
        return [Working()]
    # The contract: a JSON array of ``SourceInfo``; ``[]`` when there are none.
    if isinstance(parsed, list) and parsed:
        return [Sources(parsed)]
    return [Working()]


def _model_frame(data: str) -> list[StreamEvent]:
    # Who answered; a frame this client cannot read is not worth a failure.
    try:
        who = json.loads(data)
    except json.JSONDecodeError:
        return []
    return [ModelUsed(who)] if isinstance(who, dict) else []


def _plan_frame(data: str) -> list[StreamEvent]:
    # The memories the answer used; a frame this client cannot read is not worth a failure.
    try:
        plan = json.loads(data)
    except json.JSONDecodeError:
        return []
    items = plan.get("remembered") if isinstance(plan, dict) else None
    if not isinstance(items, list):
        return []
    remembered = [item for item in items if isinstance(item, str) and item.strip()]
    return [Remembered(remembered)] if remembered else []


def _string_field(data: str, key: str) -> str | None:
    """``data[key]`` of a JSON object frame when it is a string; ``None`` otherwise."""
    try:
        parsed = json.loads(data)
    except json.JSONDecodeError:
        return None
    value = parsed.get(key) if isinstance(parsed, dict) else None
    return value if isinstance(value, str) else None


def _status_frame(data: str) -> list[StreamEvent]:
    # What the reply is doing; a frame this client cannot read is not worth a failure, but
    # it still says the backend is alive.
    text = (_string_field(data, "status") or "").strip()
    return [Status(text)] if text else [Working()]


def _noted_frame(data: str) -> list[StreamEvent]:
    # The event kept; a frame this client cannot read is not worth a failure.
    text = (_string_field(data, "noted") or "").strip()
    return [Noted(text)] if text else []


def _replace_frame(data: str) -> list[StreamEvent]:
    # The stored answer; an unreadable frame leaves on screen what was streamed (the
    # history has the stored answer the next time it is read).
    text = _string_field(data, "content")
    if text is None:
        logger.error("Could not read the replace frame (%d characters)", len(data))
        return []
    return [Replace(text)]


def _awaits_yes_frame(data: str) -> list[StreamEvent]:
    # ``{"awaits_yes": true}``; anything else asks for no buttons (a button sends "да",
    # so only the frame as the contract writes it may put one on the screen).
    try:
        parsed = json.loads(data)
    except json.JSONDecodeError:
        logger.error("Could not read the awaits_yes frame (%d characters)", len(data))
        return []
    if isinstance(parsed, dict) and parsed.get("awaits_yes") is True:
        return [AwaitsYes()]
    return []


def _proposals_frame(data: str) -> list[StreamEvent]:
    try:
        proposals = json.loads(data)
    except json.JSONDecodeError as e:
        logger.error(
            "Could not decode the proposals frame (%d characters): %s", len(data), e
        )
        return []
    return [Proposals(proposals)] if isinstance(proposals, list) else []


def _data_frame(data: str) -> list[StreamEvent]:
    """A frame without an event name: a piece of the answer, or something to skip."""
    try:
        chunk = json.loads(data)
    except json.JSONDecodeError as e:
        logger.error(
            "Could not decode a stream chunk (%d characters): %s", len(data), e
        )
        return [TextChunk(data)]
    if isinstance(chunk, str):
        return [TextChunk(chunk)]
    if not isinstance(chunk, dict):
        return [Working()]
    if "error" in chunk:
        raise StreamError(str(chunk["error"] or "Unknown error"))

    # The contract: ``{"content": "..."}``; anything else (``reasoning_content``)
    # is not shown, yet says the backend is alive.
    content = chunk.get("content")
    return [TextChunk(content)] if isinstance(content, str) else [Working()]


def parse_frame(event: str | None, data: str) -> list[StreamEvent]:
    """The events of one frame (``event`` is its ``event:`` name, ``data`` its text).

    ``[DONE]`` is not a frame of this kind: the reader stops at it before asking.
    An ``error`` frame, and a data frame with an ``error`` key, raise
    :class:`~api.errors.StreamError`.
    """
    if event == "error":
        raise StreamError(_stream_error_text(data))
    if event == "sources":
        return _sources_frame(data)
    if event == "model":
        return _model_frame(data)
    if event == "proposals":
        return _proposals_frame(data)
    if event == "queued":
        return [Queued()]
    if event == "plan":
        return _plan_frame(data)
    if event == "noted":
        return _noted_frame(data)
    if event == "status":
        return _status_frame(data)
    if event == "replace":
        return _replace_frame(data)
    if event == "awaits_yes":
        return _awaits_yes_frame(data)
    return _data_frame(data)
