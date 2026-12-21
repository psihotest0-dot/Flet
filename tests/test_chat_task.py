"""The bar of the task the server walks in the open conversation (plan step 3.6)."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx

import views.chat_task as chat_task
from api.client import APIClient
from api.models import Message, TaskPlan
from api.stream import TextChunk
from state.settings import Settings, save_settings
from views.chat import ChatView
from views.chat_task import task_line

CHAT_1 = "11111111-1111-1111-1111-111111111111"


def seed() -> None:
    save_settings(
        Settings(
            user_id="user-1",
            session_id=CHAT_1,
            chat_sessions=[{"id": CHAT_1, "name": "Чат 1"}],
        )
    )


def make_view(mock_page, mock_api_client) -> ChatView:
    view = ChatView(mock_page, mock_api_client)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()
    return view


def plan(
    status="active", kind="key_facts", steps=("done", "doing", "pending")
) -> TaskPlan:
    return TaskPlan(
        id=1,
        goal="ключовите факти на всеки от 3 документа",
        status=status,
        kind=kind,
        steps=[
            {"id": i + 1, "text": f"doc-{i + 1}.pdf", "status": s}
            for i, s in enumerate(steps)
        ],
    )


def test_the_line_of_a_whole_document_says_its_part():
    p = TaskPlan(
        id=1,
        goal="подробни бележки",
        status="active",
        kind="full",
        steps=[
            {"id": 1, "text": "a.pdf", "status": "doing", "parts": 8, "parts_done": 3}
        ],
    )
    assert task_line(p).endswith("сега: a.pdf — част 4 от 8")


def test_the_line_says_how_far_and_what_now():
    assert (
        task_line(plan())
        == "⏳ ключовите факти на всеки от 3 документа — готови 1 от 3 · сега: doc-2.pdf"
    )
    p = plan(steps=("done", "failed", "pending"))
    assert p.over == 2
    assert p.current.text == "doc-3.pdf"
    assert plan(steps=("done", "done")).current is None


@pytest.mark.asyncio
async def test_the_bar_shows_the_task_and_the_report_is_drawn_at_the_end(
    mock_page, mock_api_client, monkeypatch
):
    seed()
    monkeypatch.setattr(chat_task, "TASK_POLL_INTERVAL", 0)
    view = make_view(mock_page, mock_api_client)
    view.refresh_paired_chat = AsyncMock(return_value=True)
    view._learn_tail = AsyncMock()
    seen = []
    plans = iter(
        [
            plan(),
            plan(steps=("done", "done", "doing")),
            plan(status="done", steps=("done",) * 3),
        ]
    )

    async def next_plan(_session):
        p = next(plans)
        seen.append(view.task_bar.visible)
        return p

    mock_api_client.get_task_plan = AsyncMock(side_effect=next_plan)
    await view._watch_task(CHAT_1)

    assert mock_api_client.get_task_plan.await_count == 3
    assert seen == [False, True, True], "shown while it goes on"
    assert not view.task_bar.visible, "gone at the end"
    view.refresh_paired_chat.assert_awaited_once()
    view._learn_tail.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "found",
    [None, plan(status="done"), plan(kind=None)],
    ids=["no plan", "a finished one", "a plan of the assistant"],
)
async def test_nothing_is_shown_without_a_task_of_the_server(
    mock_page, mock_api_client, found
):
    seed()
    view = make_view(mock_page, mock_api_client)
    view.refresh_paired_chat = AsyncMock()
    mock_api_client.get_task_plan = AsyncMock(return_value=found)
    await view._watch_task(CHAT_1)
    assert not view.task_bar.visible
    view.refresh_paired_chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failed_read_hides_the_bar_and_stops(mock_page, mock_api_client):
    seed()
    view = make_view(mock_page, mock_api_client)
    mock_api_client.get_task_plan = AsyncMock(side_effect=httpx.ConnectError("down"))
    await view._watch_task(CHAT_1)
    assert not view.task_bar.visible


@pytest.mark.asyncio
async def test_reads_that_fail_while_the_task_goes_on_keep_the_bar(
    mock_page, mock_api_client, monkeypatch, caplog
):
    seed()
    monkeypatch.setattr(chat_task, "TASK_POLL_INTERVAL", 0)
    view = make_view(mock_page, mock_api_client)
    view.refresh_paired_chat = AsyncMock(return_value=True)
    view._learn_tail = AsyncMock()
    seen = []
    answers = iter(
        [
            plan(),
            httpx.ConnectError("down"),
            httpx.ConnectError("still down"),
            plan(steps=("done", "done", "doing")),
            plan(status="done", steps=("done",) * 3),
        ]
    )

    async def next_answer(_session):
        seen.append(view.task_bar.visible)
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    mock_api_client.get_task_plan = AsyncMock(side_effect=next_answer)
    with caplog.at_level("WARNING"):
        await view._watch_task(CHAT_1)

    assert mock_api_client.get_task_plan.await_count == 5, "the watch went on"
    assert seen == [False, True, True, True, True], "the bar stayed while it failed"
    assert not view.task_bar.visible, "gone at the end"
    view.refresh_paired_chat.assert_awaited_once()
    warnings = [
        r for r in caplog.records if "task of the conversation" in r.getMessage()
    ]
    assert len(warnings) == 1, "one line when it starts to fail"


def said(message_id: str, role: str, text: str) -> Message:
    return Message(id=message_id, role=role, content=text)


@pytest.mark.parametrize("seen_ending", ["during-the-answer", "after-the-answer"])
@pytest.mark.asyncio
async def test_a_report_written_during_an_answer_is_drawn_after_it(
    mock_page, mock_api_client, monkeypatch, seen_ending
):
    """The backend does not wait for the answer: question, REPORT, answer."""
    seed()
    monkeypatch.setattr(chat_task, "TASK_POLL_INTERVAL", 0.01)
    view = make_view(mock_page, mock_api_client)
    tasks = []

    def run_task(handler, *args):
        tasks.append(asyncio.ensure_future(handler(*args)))
        return tasks[-1]

    mock_page.run_task.side_effect = run_task
    history = [said("q1", "user", "направи го"), said("a1", "assistant", "започвам")]

    async def get_messages(session_id=None, limit=None, before=None):
        return history[-limit:] if limit else list(history)

    now = {"plan": plan()}
    mock_api_client.get_messages = AsyncMock(side_effect=get_messages)
    mock_api_client.get_task_plan = AsyncMock(side_effect=lambda _s: now["plan"])
    mock_api_client.list_attachments = AsyncMock(return_value=[])
    await view.load_history()
    view._start_task_watch()
    await asyncio.sleep(0.03)
    assert view.task_bar.visible is True

    started, gate = asyncio.Event(), asyncio.Event()

    async def stream(**_kwargs):
        yield TextChunk("на втория")
        started.set()
        await gate.wait()

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    view.input_field.value = "докъде стигна?"
    sending = asyncio.ensure_future(view.send_message_click(None))
    await started.wait()
    being_written = view._messages_on_screen()[-1]
    history += [said("q2", "user", "докъде стигна?"), said("r", "assistant", "ОТЧЕТ")]
    if seen_ending == "during-the-answer":
        now["plan"] = plan(status="done")
        await asyncio.sleep(0.05)
        assert view._messages_on_screen()[-1] is being_written, "it is not drawn over"
    history.append(said("a2", "assistant", "на втория"))
    gate.set()
    await sending
    now["plan"] = plan(status="done")
    await asyncio.sleep(0.05)

    assert [m.text_value for m in view._messages_on_screen()] == [
        "направи го",
        "започвам",
        "докъде стигна?",
        "ОТЧЕТ",
        "на втория",
    ]
    assert view.task_bar.visible is False
    for task in tasks:
        task.cancel()


@pytest.mark.asyncio
async def test_another_conversation_stops_the_watch(mock_page, mock_api_client):
    seed()
    view = make_view(mock_page, mock_api_client)

    async def switch(_session):
        view.session_id = "another"
        return plan()

    mock_api_client.get_task_plan = AsyncMock(side_effect=switch)
    await view._watch_task(CHAT_1)
    assert not view.task_bar.visible


@pytest.mark.asyncio
async def test_a_send_looks_for_a_task(mock_page, mock_api_client):
    seed()
    view = make_view(mock_page, mock_api_client)
    view._start_task_watch = MagicMock()

    async def stream(**_kwargs):
        if False:
            yield None

    mock_api_client.stream_chat = MagicMock(side_effect=lambda **kw: stream(**kw))
    view.input_field.value = "да"
    await view.send_message_click(None)
    view._start_task_watch.assert_called_once()


@respx.mock
@pytest.mark.asyncio
async def test_the_client_reads_the_plan_or_none():
    client = APIClient(base_url="http://localhost:8080", user_id="u1")
    route = respx.get("http://localhost:8080/task-plan").mock(
        side_effect=[
            httpx.Response(200, json={"plan": None}),
            httpx.Response(200, json={"plan": json.loads(plan().model_dump_json())}),
        ]
    )
    assert await client.get_task_plan("s") is None
    got = await client.get_task_plan("s")
    assert got.kind == "key_facts" and len(got.steps) == 3
    assert route.calls.last.request.url.params["session_id"] == "s"
