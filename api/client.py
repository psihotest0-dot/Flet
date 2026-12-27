"""API client module for handling communication with the backend service."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from httpx_sse import aconnect_sse
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from api.errors import APIError, FileTooLargeError, without_quoted
from api.limits import (
    DEFAULT_IMPORTANCE,
    MAX_BILL_BYTES,
    MAX_DOCUMENT_BYTES,
    MAX_UPLOAD_BYTES,
    MAX_UPLOAD_MB,
)
from api.models import (
    MEMORY_CANDIDATE,
    AnswerWay,
    ArchivedConversation,
    ArchiveList,
    ArchiveResult,
    Bills,
    ChatAttachment,
    CodeProject,
    CodeProjectResponse,
    DiaryEntry,
    IngestedFile,
    LibraryAddResult,
    Memory,
    Message,
    OracleDecisionPage,
    Proposal,
    Relation,
    Reminder,
    Rule,
    SessionBook,
    SessionBookResponse,
    StandingReminderResult,
    SystemStatus,
    TaskPlan,
    TelegramSession,
    TelegramSessionList,
    ToolMap,
    UploadResult,
    UserFile,
    UserFileList,
    WayLine,
    WayList,
)
from api.stream import StreamEvent, parse_frame

logger = logging.getLogger(__name__)


# The paths whose last part is the user's own text: the requests are built from them
# and the log (``_loggable_path``) recognises them by the same prefix, so a change
# here cannot leave one without the other.
FILES_PATH = "/workspace/files/"
SESSIONS_PATH = "/chat/sessions/"

# The frames of a chat turn this client knows besides the text (``api.stream``), asked for
# by /chat/stream and /chat/regenerate alike. A frame is asked for only once the client can
# read it: an older reader would take ``event: replace`` for more text.
STREAM_ASKS: dict[str, bool] = {
    "queue_events": True,
    "noted_events": True,
    "status_events": True,
    "replace_events": True,
    "yes_events": True,
}


# A write that saves a memory waits for its embedding, which the backend gives up to 30 s
# (EMBEDDER_TIMEOUT_SECONDS): when the graphics card is busy with an answer it takes them.
# With httpx's 5 s the app said "error" for a memory that was then saved.
EMBEDDING_TIMEOUT = httpx.Timeout(5.0, read=45.0)

# A project of code is up to 4 MB, which the backend checks and stores before it answers.
PROJECT_TIMEOUT = httpx.Timeout(5.0, read=30.0, write=30.0)


def _loggable_path(path: str) -> str:
    """The path of a request as the log may hold it.

    The last part of most paths is an id of a file, a memory or a rule, which the
    log keeps. Two are not: ``/workspace/files/<name>`` ends in the name of a file
    of the user (their own text) and ``/chat/sessions/<id>`` in the whole key to a
    conversation, of which the log keeps the first 8 characters, like everywhere.
    """
    if path.startswith(FILES_PATH):
        return FILES_PATH + "{name}"
    if path.startswith(SESSIONS_PATH):
        return SESSIONS_PATH + path[len(SESSIONS_PATH) :][:8] + "..."
    return path


def _log_http_error(response: httpx.Response, error: APIError) -> None:
    """Write a refused request to the log: one line with what was asked and what came back.

    The views only log the backend's text; without the method and path the log
    cannot say which call failed. Only the path is written - the query string
    carries the ``session_id`` - and ``_loggable_path`` keeps a file name and a
    whole session id out of it; a name in the backend's own text (a refused file
    write says „<name>“) is left out too. A 5xx is the backend's fault (error), a
    4xx is the answer to this very request (warning).
    """
    request = response.request
    level = logging.ERROR if error.status >= 500 else logging.WARNING
    logger.log(
        level,
        "%s %s -> HTTP %s: %s",
        request.method,
        _loggable_path(request.url.path),
        error.status,
        without_quoted(error.message),
    )


def _raise_for_status(response: httpx.Response) -> None:
    """``raise_for_status`` that raises :class:`APIError` with the backend text."""
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as e:
        error = APIError.from_response(response)
        _log_http_error(response, error)
        raise error from e


def _is_transient(error: BaseException) -> bool:
    """Whether repeating the request may help.

    A refused or dropped connection and a 5xx can pass by themselves; a 4xx is
    the backend's final answer to this very request and would only repeat.
    """
    if isinstance(error, APIError):
        return error.status >= 500
    return isinstance(error, httpx.TransportError)


class APIClient:
    """Client for making asynchronous requests to the AI agent backend API."""

    def __init__(self, base_url: str, user_id: str | None):
        """``user_id`` goes with every request as ``X-User-ID``.

        It is set once, for the streams too: another ``user_id`` needs another client.
        ``None`` is only for probing an address (``check_health``): the id is the one key
        to the history, and the address may not be the user's backend at all.
        """
        self.base_url = base_url
        self.user_id = user_id
        headers = {"X-User-ID": user_id} if user_id else {}
        # Called after each request that may have changed something on the backend, and
        # after each answer: Lili writes too (a bill, a reminder, a proposal).
        self.on_write: Callable[[], None] | None = None
        self.client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            event_hooks={"response": [self._after_response]},
        )

    async def _after_response(self, response: httpx.Response) -> None:
        """Tell of a write that was accepted. An answer that is streamed has only begun
        here; ``_stream_sse`` tells of it at its end."""
        streamed = response.headers.get("content-type", "").startswith(
            "text/event-stream"
        )
        if response.request.method != "GET" and response.is_success and not streamed:
            self._tell_of_write()

    def _tell_of_write(self) -> None:
        """Call ``on_write``, if anybody listens."""
        if self.on_write is not None:
            self.on_write()

    def set_base_url(self, base_url: str) -> None:
        """Send the next requests to ``base_url``.

        The client stays the same object: the views, the chat messages and the
        proposal cards all hold it, and an answer being streamed keeps reading
        through it. A request already on its way finishes at the old address.
        """
        self.base_url = base_url
        self.client.base_url = base_url

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self.client.aclose()

    async def check_health(self) -> bool:
        """Check if the backend API is healthy and reachable."""
        try:
            response = await self.client.get("/healthz", timeout=5.0)
            return response.status_code == 200
        except (httpx.HTTPError, httpx.TimeoutException) as e:
            # Polled every few seconds - keep it out of the error log.
            logger.debug("Health check failed: %s", e)
            return False

    async def upload_file(
        self,
        path: Path,
        filename: str,
        mime_type: str = "application/octet-stream",
    ) -> UploadResult:
        """Upload the file at ``path`` to the backend, named ``filename`` there.

        The file goes from the disk to the connection a piece at a time (httpx reads
        it in chunks of 64 KiB); it is never held in memory, which a 65 MB book
        taken three at a time used to do. :class:`FileTooLargeError` for a file over
        ``MAX_UPLOAD_BYTES``.

        A file the backend already holds (same content) is not an error: the
        result carries the existing file with ``duplicate=True``.
        """
        size = await asyncio.to_thread(lambda: path.stat().st_size)
        if size > MAX_UPLOAD_BYTES:
            raise FileTooLargeError(
                f"File too large. Maximum size is {MAX_UPLOAD_MB}MB."
            )
        source = await asyncio.to_thread(path.open, "rb")
        try:
            response = await self.client.post(
                "/v1/files",
                files={"file": (filename, source, mime_type)},
                timeout=httpx.Timeout(5.0, read=None),
            )
        finally:
            source.close()
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 409:
                await e.response.aread()
                existing = IngestedFile(**e.response.json())
                # The name of a file is the user's own text: the log keeps the id.
                logger.info(
                    "A file with the same content is already uploaded (id %s), "
                    "the existing one is used.",
                    existing.id,
                )
                return UploadResult(existing, duplicate=True)
            error = APIError.from_response(response)
            _log_http_error(response, error)
            raise error from e
        uploaded = IngestedFile(**response.json())
        logger.info("File uploaded (%d bytes, id %s).", size, uploaded.id)
        return UploadResult(uploaded)

    async def delete_file(self, file_id: str) -> None:
        """Delete a file by its ID."""
        response = await self.client.delete(f"/v1/files/{file_id}")
        _raise_for_status(response)
        logger.info("File %s deleted.", file_id)

    async def get_task_plan(self, session_id: str) -> TaskPlan | None:
        """The newest plan of the task of a conversation, or ``None`` (``GET /task-plan``)."""
        response = await self._get("/task-plan", params={"session_id": session_id})
        plan = response.json().get("plan")
        return TaskPlan(**plan) if plan else None

    async def list_attachments(self, session_id: str) -> list[ChatAttachment]:
        """The files attached to a conversation, newest first (without their text)."""
        response = await self._get(
            "/chat/attachments", params={"session_id": session_id}
        )
        return [ChatAttachment(**item) for item in response.json()]

    async def upload_attachment(
        self, session_id: str, name: str, content: str
    ) -> ChatAttachment:
        """Attach a text file to a conversation.

        The same name again is a new version of the file (``replaced``), the same
        content again changes nothing (``unchanged``). The text is the user's own
        material - only the id and the sizes are logged.
        """
        payload = {"session_id": session_id, "name": name, "content": content}
        response = await self.client.post("/chat/attachments", json=payload)
        _raise_for_status(response)
        attachment = ChatAttachment(**response.json())
        logger.info(
            "Attachment %s stored (%d bytes, %d lines, version %d).",
            attachment.id,
            attachment.bytes,
            attachment.lines,
            attachment.version,
        )
        return attachment

    async def upload_attachment_document(
        self, session_id: str, path: Path, filename: str
    ) -> ChatAttachment:
        """Attach a document (PDF, DOCX, EPUB, a picture of text) to a conversation.

        The backend reads its text the way the library does and attaches that text
        under the document's name; the document itself is not kept. Reading a scan by
        OCR takes a while, so the read has no timeout. :class:`FileTooLargeError` for a
        document over ``MAX_DOCUMENT_BYTES``. Only the id and the sizes are logged.
        """
        size = await asyncio.to_thread(lambda: path.stat().st_size)
        if size > MAX_DOCUMENT_BYTES:
            raise FileTooLargeError(
                f"File too large. Maximum size is {MAX_DOCUMENT_BYTES >> 20}MB."
            )
        source = await asyncio.to_thread(path.open, "rb")
        try:
            response = await self.client.post(
                "/chat/attachments/document",
                data={"session_id": session_id},
                files={"file": (filename, source, "application/octet-stream")},
                timeout=httpx.Timeout(5.0, read=None),
            )
        finally:
            source.close()
        _raise_for_status(response)
        attachment = ChatAttachment(**response.json())
        logger.info(
            "Document attachment %s stored (%d bytes of text, %d lines, version %d).",
            attachment.id,
            attachment.bytes,
            attachment.lines,
            attachment.version,
        )
        return attachment

    async def upload_bill(self, session_id: str, path: Path, filename: str) -> str:
        """Send the PDF or the picture of a bill to be read into the conversation.

        The backend reads it (OCR for a scan, then the local model), writes the upload and
        its answer into the conversation and returns the answer: what was read and the
        question whether to keep it. Reading a scan takes a while, so the read has no
        timeout. :class:`FileTooLargeError` for a file over ``MAX_BILL_BYTES``. A bill is
        the user's own document: nothing of it is logged.
        """
        size = await asyncio.to_thread(lambda: path.stat().st_size)
        if size > MAX_BILL_BYTES:
            raise FileTooLargeError(
                f"File too large. Maximum size is {MAX_BILL_BYTES >> 20}MB."
            )
        source = await asyncio.to_thread(path.open, "rb")
        try:
            response = await self.client.post(
                "/v1/bills",
                data={"session_id": session_id},
                files={"file": (filename, source, "application/octet-stream")},
                timeout=httpx.Timeout(5.0, read=None),
            )
        finally:
            source.close()
        _raise_for_status(response)
        logger.info("A bill was read (%d bytes).", size)
        return str(response.json().get("message", ""))

    async def delete_attachment(self, attachment_id: str) -> None:
        """Remove a file attached to a conversation."""
        response = await self.client.delete(f"/chat/attachments/{attachment_id}")
        _raise_for_status(response)
        logger.info("Attachment %s deleted.", attachment_id)

    async def delete_session(self, session_id: str) -> None:
        """Delete a conversation on the backend for good.

        Its messages, rolling summary, traces and attached files go; the user's
        memories stay. A session that is not there is not an error (204), so
        asking twice is safe.
        """
        response = await self.client.delete(
            f"{SESSIONS_PATH}{quote(session_id, safe='')}"
        )
        _raise_for_status(response)
        # Only the first 8 characters: the full id is the key to the conversation.
        logger.info("Session %s deleted.", session_id[:8])

    async def archive_session(self, session_id: str, name: str) -> ArchiveResult:
        """Put a conversation in the archive instead of deleting it (P107).

        Its messages and summary stay on the backend under an id of their own
        (``ArchiveResult.archive_id``) and the conversation starts empty under its old
        id. ``name`` is the name of the chat, kept with it for the list of the archive.
        A conversation without messages is not archived (``archived`` is false).
        """
        response = await self.client.post(
            f"{SESSIONS_PATH}{quote(session_id, safe='')}/archive", json={"name": name}
        )
        _raise_for_status(response)
        result = ArchiveResult(**response.json())
        logger.info(
            "Session %s archived (%d messages).", session_id[:8], result.messages
        )
        return result

    async def list_archive(self) -> list[ArchivedConversation]:
        """The archived conversations, newest first (``GET /chat/archive``)."""
        response = await self._get("/chat/archive")
        return ArchiveList(**response.json()).conversations

    @staticmethod
    def _book_path(session_id: str) -> str:
        """The path of the pinned book; the id is quoted, it is not ours to trust."""
        return f"{SESSIONS_PATH}{quote(session_id, safe='')}/book"

    async def get_session_book(self, session_id: str) -> SessionBook | None:
        """The book the conversation is pinned to, or ``None``.

        The words of the chat ("закачи книгата …", ``/pin`` in Telegram) change it too,
        so the view reads it again after a turn.
        """
        response = await self._get(self._book_path(session_id))
        return SessionBookResponse(**response.json()).book

    async def pin_session_book(self, session_id: str, file_id: str) -> SessionBook:
        """Pin a completed file of the library to the conversation, in the place of any other.

        404 (:class:`APIError`) for a file that is gone or not processed yet.
        """
        response = await self.client.put(
            self._book_path(session_id), json={"file_id": file_id}
        )
        _raise_for_status(response)
        book = SessionBookResponse(**response.json()).book
        if book is None:
            raise APIError(response.status_code, "the backend pinned no book")
        # The ids only: the name of a book is the name of the user's file.
        logger.info("Book %s pinned to session %s.", file_id, session_id[:8])
        return book

    async def unpin_session_book(self, session_id: str) -> None:
        """Unpin the book of the conversation; none pinned is not an error (204)."""
        response = await self.client.delete(self._book_path(session_id))
        _raise_for_status(response)
        logger.info("The book of session %s unpinned.", session_id[:8])

    @staticmethod
    def _project_path(session_id: str) -> str:
        """The path of the project of code of a conversation."""
        return f"{SESSIONS_PATH}{quote(session_id, safe='')}/project"

    async def get_session_project(self, session_id: str) -> CodeProject | None:
        """The project of code attached to the conversation, or ``None``."""
        response = await self._get(self._project_path(session_id))
        return CodeProjectResponse(**response.json()).project

    async def put_session_project(self, session_id: str, payload: dict) -> CodeProject:
        """Attach a project, in the place of any other (``views.code_folder`` makes it).

        413 (:class:`APIError`) for one the backend finds too large.
        """
        response = await self.client.put(
            self._project_path(session_id), json=payload, timeout=PROJECT_TIMEOUT
        )
        _raise_for_status(response)
        project = CodeProjectResponse(**response.json()).project
        if project is None:
            raise APIError(response.status_code, "the backend attached no project")
        # Sizes only: the name and the folder are the user's own.
        logger.info(
            "A project of %d files given to session %s.", project.files, session_id[:8]
        )
        return project

    async def delete_session_project(self, session_id: str) -> None:
        """Take the project away; none attached is not an error (204)."""
        response = await self.client.delete(self._project_path(session_id))
        _raise_for_status(response)
        logger.info("The project of session %s taken away.", session_id[:8])

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
        retry=retry_if_exception(_is_transient),
        # The caller gets the real error (APIError / httpx.TransportError), not
        # tenacity's RetryError wrapper.
        reraise=True,
        # Without this a repeated request leaves no trace in app.log at all.
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    async def _get(self, endpoint: str, **kwargs) -> httpx.Response:
        """GET that repeats a transient failure and raises :class:`APIError` otherwise."""
        response = await self.client.get(endpoint, **kwargs)
        _raise_for_status(response)
        return response

    async def list_files(self) -> list[IngestedFile]:
        """List all files uploaded by the user."""
        response = await self._get("/v1/files")
        return [IngestedFile(**item) for item in response.json()]

    async def get_file_status(self, file_id: str) -> IngestedFile:
        """Get the current status of a file."""
        response = await self._get(f"/v1/files/{file_id}")
        return IngestedFile(**response.json())

    async def update_file_category(self, file_id: str, category: str) -> IngestedFile:
        """Update the category of a file."""
        # Only the category: the backend itself marks the file as set by the user
        # (``manual_override`` is in the answer, not in the request).
        payload = {"category": category}
        response = await self.client.patch(
            f"/v1/files/{file_id}/category", json=payload
        )
        _raise_for_status(response)
        logger.info("File %s moved to category %s.", file_id, category)
        return IngestedFile(**response.json())

    async def create_memory(
        self,
        content: str,
        status: str = MEMORY_CANDIDATE,
        source_message_id: str | None = None,
        importance: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Memory:
        """Create a new memory."""
        payload = {"content": content, "status": status}
        if source_message_id:
            payload["source_message_id"] = source_message_id
        payload["importance"] = (
            importance if importance is not None else DEFAULT_IMPORTANCE
        )
        if metadata is not None:
            payload["metadata"] = metadata
        response = await self.client.post(
            "/memories", json=payload, timeout=EMBEDDING_TIMEOUT
        )
        _raise_for_status(response)
        memory = Memory(**response.json())
        # The text of a memory is personal - only its id, status and importance are logged.
        logger.info(
            "Memory %s created (status %s, importance %s).",
            memory.id,
            status,
            payload["importance"],
        )
        return memory

    async def get_messages(
        self, session_id: str, limit: int | None = None, before: str | None = None
    ) -> list[Message]:
        """Get chat messages for a session (oldest first).

        Without ``limit`` the backend returns only its default page (50). ``before`` is
        the id of the oldest message the caller already has: the page is then the
        messages older than it (an empty list: there are none), so a long conversation
        can be read backwards. An id the backend does not know is a 404.
        """
        params: dict[str, Any] = {"session_id": session_id}
        if limit is not None:
            params["limit"] = limit
        if before:
            params["before"] = before
        response = await self._get("/messages", params=params)
        return [Message(**item) for item in response.json()]

    async def get_recent_messages(self, limit: int) -> list[Message]:
        """The newest messages of the user in all conversations together, oldest first.

        Each says which conversation it is of (``session_id``): the open ones, the ones
        shared with Telegram, and the archived ones too.
        """
        response = await self._get("/messages", params={"limit": limit})
        return [Message(**item) for item in response.json()]

    async def list_telegram_sessions(self) -> list[TelegramSession]:
        """The Telegram conversations of the user (``tg-<chat id>``), possibly none.

        A backend that does not have the endpoint answers 404, as for any unknown path:
        the caller treats that as "no Telegram conversation".
        """
        response = await self._get("/telegram/sessions")
        return TelegramSessionList(**response.json()).sessions

    async def list_memories(self, status: str | None = None) -> list[Memory]:
        """List memories for the user, optionally filtered by status."""
        params = {}
        if status is not None:
            params["status"] = status
        response = await self._get("/memories", params=params or None)
        return [Memory(**item) for item in response.json()]

    async def update_memory(
        self,
        memory_id: str,
        content: str,
        status: str,
        importance: int,
        metadata: dict[str, Any] | None = None,
    ) -> Memory:
        """Update an existing memory."""
        payload = {"content": content, "status": status, "importance": importance}
        if metadata is not None:
            payload["metadata"] = metadata
        response = await self.client.put(
            f"/memories/{memory_id}", json=payload, timeout=EMBEDDING_TIMEOUT
        )
        _raise_for_status(response)
        logger.info(
            "Memory %s updated (status %s, importance %s).",
            memory_id,
            status,
            importance,
        )
        return Memory(**response.json())

    async def rate_answer(self, message_id: str, rating: int) -> None:
        """👍 (1) or 👎 (-1) for an answer, or 0 to take the rating back (P167).

        404 (:class:`APIError`) for an answer that is gone (regenerated, deleted).
        """
        response = await self.client.put(
            f"/messages/{message_id}/rating", json={"rating": rating}
        )
        _raise_for_status(response)
        logger.info("Answer %s rated %d.", message_id[:8], rating)

    async def get_answer_way(self, message_id: str) -> AnswerWay:
        """The passport of an answer: every step its message met on the server (P174).

        404 (:class:`APIError`) for an answer older than the passports or gone.
        """
        response = await self._get(f"/messages/{message_id}/way")
        return AnswerWay(**response.json())

    async def mark_mistake(self, message_id: str, what: str, kind: str) -> None:
        """What was wrong in an answer and the right kind of its message; both "" undo.

        404 (:class:`APIError`) for an answer that is gone (regenerated, deleted).
        """
        response = await self.client.put(
            f"/messages/{message_id}/mistake", json={"what": what, "kind": kind}
        )
        _raise_for_status(response)
        logger.info(
            "Answer %s marked: %s, %s.", message_id[:8], what or "-", kind or "-"
        )

    async def get_tool_map(self, days: int | None = None) -> ToolMap:
        """The map of everything Lili works with, with its counts (P182).

        ``days`` counts only the last so many days; ``None`` counts everything.
        """
        params = {"days": days} if days else None
        response = await self._get("/ways/map", params=params)
        return ToolMap(**response.json())

    async def list_ways(
        self, kind: str | None = None, entry_id: str | None = None, limit: int = 50
    ) -> list[WayLine]:
        """The newest answers that have a passport, the newest first (P182).

        With ``kind`` and ``entry_id`` (an entry of the map) only its answers.
        """
        params: dict[str, Any] = {"limit": limit}
        if kind and entry_id:
            params |= {"kind": kind, "id": entry_id}
        response = await self._get("/ways", params=params)
        return WayList(**response.json()).answers

    async def delete_memory(self, memory_id: str) -> None:
        """Delete a memory by its ID."""
        response = await self.client.delete(f"/memories/{memory_id}")
        _raise_for_status(response)
        logger.info("Memory %s deleted.", memory_id)

    async def list_proposals(self) -> list[Proposal]:
        """The writes the assistant proposed that still wait for an answer, oldest first."""
        response = await self._get("/proposals")
        return [Proposal(**item) for item in response.json()]

    async def approve_proposal(self, proposal_id: int) -> Proposal:
        """Confirm a proposal: the backend saves the rule or the memory."""
        return await self._decide_proposal(proposal_id, "approve")

    async def reject_proposal(self, proposal_id: int) -> Proposal:
        """Reject a proposal: nothing is saved."""
        return await self._decide_proposal(proposal_id, "reject")

    async def _decide_proposal(self, proposal_id: int, verb: str) -> Proposal:
        """What approving and rejecting share; ``verb`` is the end of the path."""
        # An approved memory is embedded like one written by hand.
        response = await self.client.post(
            f"/proposals/{proposal_id}/{verb}", timeout=EMBEDDING_TIMEOUT
        )
        _raise_for_status(response)
        logger.info("Proposal %s: %s.", proposal_id, verb)
        return Proposal(**response.json())

    async def list_user_files(self) -> UserFileList:
        """The files the assistant keeps for the user.

        A backend without the file tools (an older one, or one whose folder for the files
        did not open) answers 404, as for any unknown path: the caller says so.
        """
        response = await self._get("/workspace/files")
        return UserFileList(**response.json())

    async def get_user_file(self, name: str, previous: bool = False) -> UserFile:
        """The whole text of a file, or of the version a replacement took the place of.

        The name is quoted whole: a ``/`` in it cannot make another path of it.
        """
        params = {"version": "previous"} if previous else None
        response = await self._get(f"{FILES_PATH}{quote(name, safe='')}", params=params)
        return UserFile(**response.json())

    async def delete_user_file(self, name: str) -> None:
        """Remove a file and its previous version. Only the user can; the assistant cannot."""
        response = await self.client.delete(f"{FILES_PATH}{quote(name, safe='')}")
        _raise_for_status(response)
        # The name is the user's own text; the log keeps the fact only.
        logger.info("A file of the assistant was deleted.")

    async def add_user_file_to_library(self, name: str) -> LibraryAddResult:
        """Put the text of a file of the assistant's folder into the library.

        The file stays in the folder, where it can still be changed or deleted; the
        library keeps its own copy, which is not changed from there. A backend without
        the route answers 404 or 405.
        """
        response = await self.client.post(
            f"{FILES_PATH}{quote(name, safe='')}/library", timeout=120.0
        )
        _raise_for_status(response)
        result = LibraryAddResult(**response.json())
        # The name is the user's own text; the log keeps the fact only.
        logger.info(
            "A file of the assistant went into the library (duplicate: %s).",
            result.duplicate,
        )
        return result

    async def list_rules(self) -> list[Rule]:
        """The global rules of the user, newest first."""
        response = await self._get("/rules")
        return [Rule(**item) for item in response.json()]

    async def delete_rule(self, rule_id: int) -> None:
        """Delete a global rule."""
        response = await self.client.delete(f"/rules/{rule_id}")
        _raise_for_status(response)
        logger.info("Rule %s deleted.", rule_id)

    async def list_diary(self) -> list[DiaryEntry]:
        """The entries of Lili's diary, newest first. A backend without it answers 404."""
        response = await self._get("/diary")
        return [DiaryEntry(**item) for item in response.json()]

    async def delete_diary_entry(self, entry_id: str) -> None:
        """Delete one entry of Lili's diary for good."""
        response = await self.client.delete(f"/diary/{quote(entry_id, safe='')}")
        _raise_for_status(response)
        # The id only: the entry quotes the user's own words.
        logger.info("Diary entry %s deleted.", entry_id)

    async def get_relation(self) -> Relation:
        """The relationship: the level, the switch of the reproaches, her picture and
        her thoughts about the user. A backend without it answers 404."""
        response = await self._get("/relation")
        return Relation(**response.json())

    async def set_reproach(self, on: bool) -> None:
        """Turn her reproaches (and the level going down) on or off."""
        response = await self.client.put("/relation/reproach", json={"on": bool(on)})
        _raise_for_status(response)
        logger.info("Reproaches turned %s.", "on" if on else "off")

    async def reset_relation(self) -> None:
        """Start the relationship again: the level, the days, her thoughts and her
        pictures go on the backend; the switch stays."""
        response = await self.client.post("/relation/reset")
        _raise_for_status(response)
        logger.info("Relationship reset.")

    async def list_bills(self) -> Bills:
        """The kept bills (newest first) and the standing bills. A backend without
        them (an older one) answers 404."""
        response = await self._get("/v1/bills")
        return Bills(**response.json())

    async def list_reminders(self) -> list[Reminder]:
        """The kept reminders, the next first. A backend without them (older, or
        an older one) answers 404."""
        response = await self._get("/v1/reminders")
        return [Reminder(**item) for item in response.json()]

    async def cancel_reminder(self, reminder_id: int) -> None:
        """Cancel a kept reminder, as "махни напомнянето" in the chat does."""
        response = await self.client.delete(f"/v1/reminders/{int(reminder_id)}")
        _raise_for_status(response)
        # The id only: the text of a reminder is the user's own.
        logger.info("Reminder %s cancelled.", reminder_id)

    async def list_removed_reminders(self) -> list[Reminder]:
        """The reminders taken away in the last 30 days that can still come, the
        newest change first (for "Върни", Ф2). An older backend answers 404."""
        response = await self._get("/v1/reminders/removed")
        return [Reminder(**item) for item in response.json()]

    async def restore_reminder(self, reminder_id: int) -> None:
        """Bring back a reminder taken away, as "върни напомнянето" in the chat does.
        A 404: it was never taken away, or its time has passed."""
        response = await self.client.post(f"/v1/reminders/{int(reminder_id)}/restore")
        _raise_for_status(response)
        logger.info("Reminder %s restored.", reminder_id)

    async def set_standing_reminder(
        self, standing_id: int, on: bool
    ) -> StandingReminderResult:
        """Turn the reminder of a standing bill on or off (the switch of "Сметки", Ф2):
        what "<име> без напомняне" does in the chat after the yes."""
        response = await self.client.post(
            f"/v1/bills/standing/{int(standing_id)}/reminder", json={"on": bool(on)}
        )
        _raise_for_status(response)
        result = StandingReminderResult(**response.json())
        # The id only: the name of a bill is the user's own.
        logger.info(
            "Standing bill %s reminder %s (changed: %s).",
            standing_id,
            "on" if on else "off",
            result.changed,
        )
        return result

    async def system_status(self) -> SystemStatus:
        """The state of the system: the backend runs its checks at once (4 s at most)."""
        response = await self._get("/system/status")
        return SystemStatus(**response.json())

    async def list_oracle_decisions(
        self,
        limit: int = 50,
        before_id: int | None = None,
        symbol: str | None = None,
    ) -> OracleDecisionPage:
        """A page of the Oracle journal, newest first.

        ``before_id`` is the ``next_before_id`` of the previous page (absent or 0
        starts at the newest); ``symbol`` limits the page to one stock. Reading
        the journal is not logged: the tab asks for it every few seconds.
        """
        params: dict[str, Any] = {"limit": limit}
        if before_id:
            params["before_id"] = before_id
        if symbol:
            params["symbol"] = symbol
        response = await self._get("/oracle/decisions", params=params)
        return OracleDecisionPage(**response.json())

    def regenerate_chat(
        self, session_id: str, use_paid: bool | None = None
    ) -> AsyncIterator[StreamEvent]:
        """Stream a regenerated chat response from the backend using Server-Sent Events (SSE).

        ``use_paid`` is the choice of the model, as for :meth:`stream_chat`.
        """
        payload: dict[str, Any] = {"session_id": session_id, **STREAM_ASKS}
        if use_paid is not None:
            payload["use_paid"] = use_paid
        return self._stream_sse("/chat/regenerate", payload)

    def stream_chat(
        self,
        session_id: str,
        content: str,
        use_paid: bool | None = None,
        mode: str | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Stream a chat response from the backend using Server-Sent Events (SSE).

        ``use_paid`` is the choice of the model for this turn: ``True`` - the paid
        one, ``False`` - the local one only, ``None`` (left out of the request) - what
        the backend is set to do.

        The request asks for the frames this client knows (``STREAM_ASKS``): to be told
        when it has to wait for another reply in the same conversation (the one shared
        with Telegram), ``queue_events``; what the reply is doing while no text shows,
        ``status_events``; the stored answer after a turn that was asked again,
        ``replace_events``; and that the answer waits for "да" or "не", ``yes_events``.
        A backend that does not know a field ignores it and never
        sends the frame.

        ``mode`` is the button of the message (``views.chat_modes``): the road the turn
        must take - ``analyze``, ``books``, ``web``, ``library``, ``files``, ``memory``,
        ``style``, ``reminder``; ``None`` leaves it out.
        """
        payload: dict[str, Any] = {
            "session_id": session_id,
            "content": content,
            **STREAM_ASKS,
        }
        if use_paid is not None:
            payload["use_paid"] = use_paid
        if mode:
            payload["mode"] = mode
        return self._stream_sse("/chat/stream", payload)

    async def _stream_sse(
        self, path: str, payload: dict[str, Any]
    ) -> AsyncIterator[StreamEvent]:
        """POST ``payload`` to ``path`` and yield the events the backend streams back.

        Both chat endpoints write the same frames (``sources``, text chunks,
        ``proposals``, ``model``, ``plan``, ``[DONE]``, ``error``), so one reader serves them;
        ``api.stream.parse_frame`` turns a frame into typed events. An ``error``
        frame raises :class:`StreamError`, a refused request :class:`APIError`.
        """
        async with aconnect_sse(
            self.client,
            "POST",
            path,
            json=payload,
            timeout=httpx.Timeout(5.0, read=None),
        ) as event_source:
            try:
                event_source.response.raise_for_status()
            except httpx.HTTPStatusError as e:
                await e.response.aread()
                error = APIError.from_response(e.response)
                _log_http_error(e.response, error)
                raise error from e

            try:
                async for sse in event_source.aiter_sse():
                    if sse.data == "[DONE]":
                        break
                    for event in parse_frame(sse.event, sse.data):
                        yield event
            finally:
                # Also after "Спри" and after a break: the turn may have kept a bill
                # or a reminder before it.
                self._tell_of_write()
