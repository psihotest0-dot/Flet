"""The data the backend sends and takes, as pydantic models (``docs/openapi.yaml``)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, field_validator

# ``Memory.status``: a memory the model proposed waits as a candidate until the user
# activates it; only an active one is used in answers.
MEMORY_ACTIVE = "active"
MEMORY_CANDIDATE = "candidate"

# ``Proposal.kind`` of a write to one of the user's own text files; the other kinds
# are a global rule, a note on how to talk and a memory.
WRITE_FILE_KIND = "write_file"

# ``Rule.kind``: an instruction of the user, or a note on how he likes to be talked to.
RULE_KIND = "rule"
STYLE_KIND = "style"


class Message(BaseModel):
    """Represents a chat message."""

    id: str | None = None
    user_id: str | None = None
    session_id: str | None = None
    role: str | None = None
    content: str | None = None
    created_at: datetime | None = None
    # Where an assistant answer came from (same shape as the SSE ``sources``
    # event); stored with the message so the references survive a reload.
    sources: list[dict[str, Any]] | None = None
    # 👍 (1) or 👎 (-1) the answer was given (P167); ``None`` for none.
    rating: int | None = None
    # The line "📅 Запомних: …" under the answer to a message that told an event of the
    # future the backend kept (P154); ``None`` for every other message.
    noted: str | None = None


class CodeVersion(BaseModel):
    """The server that gave an answer: its commit and the settings that were on."""

    id: str
    commit: str
    uncommitted: bool = False
    settings: list[str]


class WayFact(BaseModel):
    """Something about the message that opened or closed some of the roads."""

    id: str
    title: str


class WayStep(BaseModel):
    """What one step of the server did for an answer.

    ``state``: ``used``, ``no`` (looked, had nothing to do), ``failed``, ``skipped``
    (the message never came to it) or ``off``. ``what`` is the id of its choice and
    ``what_title`` the name of it; ``n`` how many things it gave.
    """

    id: str
    title: str
    part: str
    state: str
    what: str | None = None
    what_title: str | None = None
    n: int | None = None
    ms: int | None = None


class WayPart(BaseModel):
    """A part of the path with its steps, in the order the message meets them."""

    id: str
    title: str
    steps: list[WayStep]


class WayRound(BaseModel):
    """One request to the model that writes the answer."""

    ms: int
    first_ms: int | None = None
    offered: int | None = None
    must: bool = False
    calls: list[str] | None = None
    thinking: bool = False
    tokens_in: int | None = None
    tokens_out: int | None = None
    end: str | None = None


class WayTool(BaseModel):
    """One call of a tool: its name, how it ended and its time."""

    name: str
    title: str
    result: str
    ms: int


class AnswerMistake(BaseModel):
    """What the user marked as wrong in an answer ("Тук сбърка"), and the choices for it.

    ``what`` is an id of ``whats``, ``kind`` the right kind of the user's message (an id
    of ``kinds``), ``read_kind`` the one the server took it for; ``""`` for none.
    """

    what: str
    kind: str
    read_kind: str
    whats: list[WayFact]
    kinds: list[WayFact]


class AnswerWay(BaseModel):
    """The passport of an answer (the backend's P174, ``GET /messages/{id}/way``).

    Every step the server has, also those that did nothing; names and numbers only, no
    text. ``code`` is set when the code answered, ``model`` when a model wrote.
    """

    v: int | None = None
    version: CodeVersion
    at: datetime
    code: str | None = None
    tool: str | None = None
    model: str | None = None
    facts: list[WayFact] | None = None
    parts: list[WayPart]
    rounds: list[WayRound] | None = None
    tools: list[WayTool] | None = None
    # None from a server older than the marks: the card has no "Тук сбърка" then.
    mistake: AnswerMistake | None = None
    prepare_ms: int
    first_text_ms: int | None = None
    whole_ms: int


class MapEntry(BaseModel):
    """One thing Lili works with: a tool, an answer of the code, a step or a job.

    ``state`` is what the review of the tools says (``works``, ``weak`` with ``left``,
    ``unmeasured``), ``results`` how it ended and how many times: the results of a tool
    (``WayTool.result``) or the states of a step (``WayStep.state``).
    """

    kind: str
    id: str
    title: str
    part: str | None = None
    on: bool
    road: str | None = None
    state: str
    measured: str | None = None
    score: str | None = None
    found: str | None = None
    left: str | None = None
    used: int
    forced: int | None = None
    last: datetime | None = None
    results: dict[str, int] | None = None
    mean_ms: int | None = None


class MapGroup(BaseModel):
    """A part of the map of the tools."""

    id: str
    title: str
    about: str
    entries: list[MapEntry]


class ToolMap(BaseModel):
    """Everything Lili works with, with its counts (P182, ``GET /ways/map``)."""

    days: int
    answers: int
    first: datetime | None = None
    groups: list[MapGroup]


class WayLine(BaseModel):
    """An answer that has a passport, in the list of ``GET /ways``."""

    message_id: str
    session_id: str
    at: datetime
    question: str
    code_title: str | None = None
    tools: list[str] | None = None
    whole_ms: int


class WayList(BaseModel):
    """The answer of ``GET /ways``: the newest first, possibly none."""

    answers: list[WayLine]


class TelegramSession(BaseModel):
    """A Telegram conversation the app can open (``GET /telegram/sessions``).

    ``session_id`` is the session the bot writes to, ``tg-<chat id>``; the app opens
    it as a chat of its own, so one conversation is shared by both channels.
    """

    session_id: str
    name: str


class TelegramSessionList(BaseModel):
    """The answer of ``GET /telegram/sessions``: possibly no conversation at all."""

    sessions: list[TelegramSession] = []


class SessionBook(BaseModel):
    """The book a conversation is pinned to (``/chat/sessions/{id}/book``).

    While it is pinned the backend searches only this file of the library, for every
    question of the conversation.
    """

    file_id: str
    file_name: str
    pinned_at: datetime | None = None


class SessionBookResponse(BaseModel):
    """The answer of ``GET`` and ``PUT /chat/sessions/{id}/book``: ``None`` for no book."""

    book: SessionBook | None = None


class CodeProject(BaseModel):
    """The project of code attached to a conversation (``/chat/sessions/{id}/project``).

    ``folder`` is where it was read from and ``digest`` what it was then: with them the
    app sees by itself whether it has to be read again.
    """

    name: str
    folder: str = ""
    digest: str = ""
    files: int = 0
    lines: int = 0
    bytes: int = 0
    left_out: int = 0
    # The person said yes to sending parts of it to the paid model.
    allowed: bool = False
    read_at: datetime | None = None


class CodeProjectResponse(BaseModel):
    """The answer of ``GET`` and ``PUT /chat/sessions/{id}/project``: ``None`` for none."""

    project: CodeProject | None = None


class ArchiveResult(BaseModel):
    """The answer of ``POST /chat/sessions/{id}/archive`` (P107).

    ``archived`` is false for a conversation without messages: there was nothing to keep.
    """

    archived: bool
    archive_id: str = ""
    messages: int = 0


class ArchivedConversation(BaseModel):
    """One conversation of the archive (``GET /chat/archive``).

    Its messages are read with ``get_messages(archive_id)``; ``delete_session(archive_id)``
    deletes it for good.
    """

    archive_id: str
    name: str = ""
    original_session_id: str = ""
    archived_at: datetime
    last_message_at: datetime
    messages: int = 0
    first_message: str = ""


class ArchiveList(BaseModel):
    """The answer of ``GET /chat/archive``: newest first, possibly empty."""

    conversations: list[ArchivedConversation] = []


class Memory(BaseModel):
    """Represents a piece of memory stored in the system."""

    id: str | None = None
    user_id: str | None = None
    content: str | None = None
    status: str | None = None
    source_message_id: str | None = None
    importance: int | None = None
    metadata: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    last_used_at: datetime | None = None


class Proposal(BaseModel):
    """A write the assistant asked for that waits for the user.

    It is a global rule, a note on how to talk, a memory, or a write to one of the
    user's own text files (``write_file``: ``file_name``, ``file_mode`` and the
    text in ``content``).

    ``external_sources`` names where untrusted text came from in the turn that
    made it (``web_search``, ``web_fetch``, ``search_documents``,
    ``retrieved_documents``, ``attachments``, ``user_files``); empty means the
    turn read only the conversation.
    """

    id: int
    kind: str | None = None
    status: str | None = None
    session_id: str | None = None
    summary: str = ""
    key: str | None = None
    value: str | None = None
    content: str | None = None
    importance: int | None = None
    # A file write only: the name, and ``create``, ``replace`` or ``append``.
    file_name: str | None = None
    file_mode: str | None = None
    # A whole page the server saved (``save_page``): where it came from; ``content`` is
    # then only its start, and the approval writes all of it.
    source: str | None = None
    external_sources: list[str] = []
    created_at: datetime | None = None


class UserFileInfo(BaseModel):
    """One of the text files the assistant keeps for the user (notes, lists, drafts)."""

    name: str
    size: int = 0
    modified: datetime | None = None


class UserFileList(BaseModel):
    """The files with what they take and the limits (``GET /workspace/files``)."""

    files: list[UserFileInfo] = []
    total_bytes: int = 0
    max_files: int = 0
    max_file_bytes: int = 0
    max_total_bytes: int = 0


class UserFile(BaseModel):
    """The text of one file: ``version`` is ``current`` or ``previous``.

    The previous version is the text a replacement took the place of; it has no
    size and no date.
    """

    name: str
    version: str = "current"
    content: str = ""
    size: int | None = None
    modified: datetime | None = None


class LibraryAddResult(BaseModel):
    """A file of the assistant's folder put into the library
    (``POST /workspace/files/{name}/library``).

    ``duplicate``: the library had the same text already; nothing was added.
    """

    file_id: str
    file_name: str
    duplicate: bool = False
    size: int = 0


# ``TaskPlan.status`` of a plan that still goes on; ``TaskPlanStep.status`` of the steps that
# are over (done, or given up).
PLAN_ACTIVE = "active"
STEPS_OVER = ("done", "failed", "skipped")


class TaskPlanStep(BaseModel):
    """One step of a plan: for a task the server walks, one document (``GET /task-plan``)."""

    id: int
    text: str = ""
    status: str = "pending"
    evidence: str | None = None
    # A whole document read in parts (``kind`` "full"): how many, how many are written.
    parts: int = 0
    parts_done: int = 0


class TaskPlan(BaseModel):
    """The plan of the task of a conversation.

    ``kind`` is set (``key_facts``, ``summary``) for a task the server walks itself, one
    file a document; missing for a plan of the assistant.
    """

    id: int
    goal: str = ""
    status: str = ""
    kind: str | None = None
    steps: list[TaskPlanStep] = []

    @property
    def over(self) -> int:
        """How many steps are over."""
        return sum(s.status in STEPS_OVER for s in self.steps)

    @property
    def current(self) -> TaskPlanStep | None:
        """The step being worked on, else the next one, else ``None``."""
        for wanted in ("doing", "pending"):
            for s in self.steps:
                if s.status == wanted:
                    return s
        return None


class Rule(BaseModel):
    """A global rule or a note on how to talk: both are in the system prompt of every session.

    ``kind`` is ``rule`` for an instruction of the user and ``style`` for a note on how
    he likes to be talked to (the backend's plan item P42); an older backend sends no
    kind, and everything it has is a rule.
    """

    id: int
    kind: str = RULE_KIND
    key: str
    value: str
    enabled: bool = True
    updated_at: datetime | None = None


DIARY_PRAISE = "praise"
DIARY_CORRECTION = "correction"


class RelationThought(BaseModel):
    """One of Lili's private thoughts about the user, of the day it is about. The
    backend's nightly job writes it in English (the local model's Bulgarian breaks
    when it speaks of feelings); the app shows it as it is."""

    day: date | None = None
    text: str = ""


class RelationPicture(BaseModel):
    """Her picture of the user, made once a week from her thoughts (English)."""

    made_on: date | None = None
    text: str = ""


class RelationCloser(BaseModel):
    """A day that brought the user closer to her: his words she named for it and what
    they mean to her (Bulgarian). Enough such evenings move the level up."""

    day: date | None = None
    words: str = ""
    why: str = ""


class Relation(BaseModel):
    """The relationship (the backend's P163, ``GET /relation``): the level and since
    when, the user's switch of the reproaches, her picture of him and her thoughts,
    the newest first. ``enabled`` is false while the backend writes no new thoughts
    (``RELATION_THOUGHTS_ENABLED``)."""

    enabled: bool = False
    level: int = 1
    since: date | None = None
    reproach: bool = False
    picture: RelationPicture | None = None
    thoughts: list[RelationThought] = []
    closer: list[RelationCloser] = []


class DiaryEntry(BaseModel):
    """An entry of Lili's diary (the backend's P112): what she learned about herself.

    A job of the backend writes it from a praise (``kind`` ``praise``) or a correction
    (``correction``) of the user, after the conversation has been quiet: ``his_words``
    is his message as he wrote it, ``event`` what happened and ``lesson`` what she
    concluded, both in her words. The app only reads an entry and deletes a wrong one.
    """

    id: str
    session_id: str = ""
    kind: str = ""
    his_words: str = ""
    event: str = ""
    lesson: str = ""
    created_at: datetime | None = None


class Bill(BaseModel):
    """A kept bill (the backend's P102): ``amount`` and the ``*_name`` fields are as
    the chat says them; the dates are days (``2026-12-15``) or absent. ``unpaid``
    is a bill the user still pays himself ("платих …" in the chat marks it paid)."""

    id: int
    issuer: str = ""
    kind: str = ""
    kind_name: str = ""
    amount_cents: int = 0
    currency: str = ""
    amount: str = ""
    invoice_date: date | None = None
    due_date: date | None = None
    paid_date: date | None = None
    payment: str = ""
    payment_name: str = ""
    repeat: str = ""
    repeat_name: str = ""
    summary: str = ""
    file_name: str = ""
    unpaid: bool = False


class StandingBill(BaseModel):
    """A bill paid every month or year without a document; ``when`` says its days."""

    id: int
    issuer: str = ""
    kind: str = ""
    kind_name: str = ""
    amount_cents: int = 0
    currency: str = ""
    amount: str = ""
    when: str = ""
    payment: str = ""
    payment_name: str = ""
    summary: str = ""
    # Its payments have a reminder (the switch of the tab, Ф2); ``remind_when`` says
    # when: "напомням в 09:00 ден преди всяко плащане".
    reminds: bool = False
    remind_when: str = ""


class StandingReminderResult(BaseModel):
    """``POST /v1/bills/standing/{id}/reminder``: what was done, in words; ``changed``
    is false when the reminder was so already."""

    message: str = ""
    changed: bool = False


class Bills(BaseModel):
    """``GET /v1/bills``: the kept bills, newest first (``truncated`` when the
    backend has more than it lists), and the standing bills."""

    bills: list[Bill] = []
    truncated: bool = False
    standing: list[StandingBill] = []


class Reminder(BaseModel):
    """A kept reminder: ``next`` is when it is sent next, in words as the chat says
    it; ``repeat`` is empty for one sent once."""

    id: int
    session_id: str = ""
    text: str = ""
    next_at: datetime | None = None
    next: str = ""
    repeat: str = ""
    early: bool = False


# ``StatusCheck.state``: works, should work and does not, turned off.
STATUS_OK = "ok"
STATUS_PROBLEM = "problem"
STATUS_OFF = "off"


class StatusCheck(BaseModel):
    """A line of the state of the system: ``state`` is ``ok``, ``problem`` or ``off``."""

    name: str = ""
    state: str = ""
    detail: str = ""


class RunningCode(BaseModel):
    """The commit the running backend was built from.

    ``uncommitted`` says that the folder had changes which are in no commit.
    """

    commit: str = ""
    committed_at: datetime | None = None
    uncommitted: bool = False


class SystemStatus(BaseModel):
    """``GET /system/status``: when the server started and its checks, in order.

    ``code`` is absent when the backend was built outside git, or is older than it.
    """

    started_at: datetime | None = None
    checked_at: datetime | None = None
    checks: list[StatusCheck] = []
    code: RunningCode | None = None


class OracleDecision(BaseModel):
    """One line of the Oracle journal: what the trading bot asked and what came back.

    ``status`` is ``answered`` (``verdict`` is ``APPROVE``, ``VETO`` or ``HOLD``)
    or ``failed`` (no verdict; ``error`` says why). In ``shadow`` mode the bot
    ignores the verdict, so the journal is the whole result.
    """

    id: int
    created_at: datetime | None = None
    request_id: str | None = None
    signal_id: str | None = None
    symbol: str | None = None
    mode: str | None = None
    status: str | None = None
    verdict: str | None = None
    reason: str | None = None
    model: str | None = None
    attempts: int | None = None
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: int | None = None
    error: str | None = None
    # ``signal_version`` is the version of the strategy that made the signal
    # ("oracle-probe" marks the bot's own test questions, which are not signals);
    # ``prompt_version`` is a 12-hex label of the question the model was asked.
    # Both are omitted when empty (``prompt_version`` on rows from before it was
    # recorded).
    signal_version: str | None = None
    prompt_version: str | None = None
    # Set on the light row of a call that did not reach the model: ``cache`` (the
    # verdict was given a moment ago for the same signal) or ``joined`` (the call
    # waited for the one that was on its way). The verdict, reason, model and prompt
    # label are those of the answer it repeats, ``mode`` is the mode of this call,
    # and attempts, tokens and latency are 0. Omitted on a row the model was asked for.
    served_from: str | None = None
    # The program of the bot that asked ("trader", "observer", "paper3", "fractional"), by
    # the name it gave; omitted when it gave none and on rows from before 2026-12-27.
    caller: str | None = None


class OracleDecisionPage(BaseModel):
    """A page of the journal, newest first.

    ``next_before_id`` is the ``before_id`` of the next page; 0 when this was the
    last one. An empty journal may arrive as ``"decisions": null``.
    """

    decisions: list[OracleDecision] = []
    next_before_id: int = 0

    @field_validator("decisions", mode="before")
    @classmethod
    def _no_decisions_is_an_empty_list(cls, value):
        """The backend may send ``null`` for a page with nothing in it."""
        return [] if value is None else value

    @field_validator("next_before_id", mode="before")
    @classmethod
    def _no_next_page_is_zero(cls, value):
        """``null`` says the same as 0: this was the last page."""
        return 0 if value is None else value


class IngestedFile(BaseModel):
    """A file uploaded to the library: only what ``IngestedFile`` of the contract has."""

    id: str | None = None
    user_id: str | None = None
    file_name: str | None = None
    mime_type: str | None = None
    file_size: int | None = None
    status: str | None = None
    category: str | None = None
    manual_override: bool | None = None
    # Vector state reported by the backend: a file that finished ingestion with
    # zero chunks cannot be found by retrieval, which the API reports as
    # embedding_status "empty" instead of "completed".
    chunk_count: int | None = None
    has_embeddings: bool | None = None
    embedding_status: str | None = None
    # What of the file could not be read ("страници 12, 45-47"); empty when all of it was.
    unread_parts: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ChatAttachment(BaseModel):
    """A text file attached to one conversation (code, a log, a long paste).

    It is not the library: the model sees it only in this conversation. ``created``,
    ``replaced`` and ``unchanged`` are set only in the answer to an upload, and
    ``unread_parts`` only when a part of the document could not be read ("страници 2, 5-7").
    """

    id: str
    name: str
    bytes: int = 0
    lines: int = 0
    tokens: int = 0
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None
    created: bool | None = None
    replaced: bool | None = None
    unchanged: bool | None = None
    unread_parts: str | None = None


@dataclass(frozen=True)
class UploadResult:
    """The outcome of an upload: the stored file, and whether it was already there."""

    file: IngestedFile
    duplicate: bool = False
