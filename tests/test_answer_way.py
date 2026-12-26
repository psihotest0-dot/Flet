"""The map of an answer (backend P174): its sentences, the dialog and the button."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import flet as ft
import pytest

from api.errors import APIError
from api.models import AnswerWay
from views import theme
from views.answer_way import (
    MISTAKE_FAILED_TEXT,
    MISTAKE_GONE_TEXT,
    STATES,
    AnswerWayDialog,
    count_line,
    facts_line,
    read_line,
    round_text,
    seconds_text,
    state_look,
    step_text,
    time_line,
    tool_text,
    version_line,
    writer_line,
)
from views.chat_message import WAY_FAILED_TEXT, WAY_MISSING_TEXT, ChatMessage
from views.timeline import full_label

ANSWER_ID = "6f1c2a52-0000-4000-8000-0000000000aa"
AT = datetime(2026, 12, 21, 13, 23, tzinfo=UTC)


def step(state: str = "used", title: str = "Стъпка", **fields) -> dict:
    return {
        "id": fields.pop("id", title),
        "title": title,
        "part": "p",
        "state": state,
        **fields,
    }


def way(**fields) -> AnswerWay:
    """An answer a model wrote after a search on the internet."""
    values = {
        "v": 1,
        "version": {"id": "x", "commit": "fa6b6162a613", "settings": ["DiaryEnabled"]},
        "at": AT,
        "tool": "web_search",
        "model": "gemma",
        "parts": [
            {
                "id": "read",
                "title": "Какво знае",
                "steps": [
                    step("no", "Спомени"),
                    step("off", "Дневник"),
                    step("skipped", "Книги"),
                ],
            },
            {
                "id": "model",
                "title": "Моделът пише",
                "steps": [
                    step(
                        "used",
                        "Кодът задължава инструмент",
                        what="web_search",
                        what_title="търсене в интернет",
                    ),
                    step("failed", "Подреждане"),
                ],
            },
        ],
        "tools": [
            {
                "name": "web_search",
                "title": "търсене в интернет",
                "result": "ok",
                "ms": 1200,
            }
        ],
        "rounds": [
            {"ms": 900, "must": True, "calls": ["web_search"], "end": "tool_calls"},
            {"ms": 2770, "tokens_in": 3667, "tokens_out": 68, "end": "stop"},
        ],
        "prepare_ms": 1399,
        "first_text_ms": 3120,
        "whole_ms": 4171,
    }
    values.update(fields)
    return AnswerWay(**values)


def texts(control) -> list[str]:
    """Every text drawn under ``control``, top to bottom."""
    if isinstance(control, ft.Text):
        return [control.value]
    found = []
    for child in getattr(control, "controls", None) or []:
        found += texts(child)
    return found


# ------------------------------------------------------------- the sentences
@pytest.mark.parametrize(
    ("ms", "text"),
    [
        (0, "под 0,1 сек"),
        (99, "под 0,1 сек"),
        (100, "0,1 сек"),
        (4171, "4,2 сек"),
        (59_940, "59,9 сек"),
        (59_960, "1 мин 0 сек"),
        (65_000, "1 мин 5 сек"),
        (119_700, "2 мин 0 сек"),
    ],
)
def test_a_time_in_words(ms, text):
    assert seconds_text(ms) == text


def test_the_time_of_an_answer():
    assert time_line(way()) == (
        "Отговорът отне 4,2 сек: подготовка 1,4 сек, първите думи след 3,1 сек."
    )
    # The model wrote nothing before it was cut off: no first words to speak of.
    assert time_line(way(first_text_ms=None)) == (
        "Отговорът отне 4,2 сек: подготовка 1,4 сек."
    )
    assert time_line(way(rounds=None, first_text_ms=None, whole_ms=300)) == (
        "Отговорът отне 0,3 сек."
    )


def test_who_gave_the_answer():
    code = {
        "id": "code",
        "title": "Код",
        "steps": [
            step("no", "Друго"),
            step("used", "Кодът отговаря", what="help", what_title="какво може"),
        ],
    }
    assert writer_line(way()) == "Писа го gemma."
    assert writer_line(way(code="help", model=None, parts=[code])) == (
        "Отговори кодът, без модел: какво може."
    )
    # A name the server has not given is shown as it came, never guessed.
    assert writer_line(way(code="new_one", model=None)) == (
        "Отговори кодът, без модел: new_one."
    )
    assert writer_line(way(model=None)) == ""


def test_what_was_special_about_the_message():
    facts = [{"id": "light", "title": "лек разговор"}, {"id": "t", "title": "Телеграм"}]
    assert facts_line(way(facts=facts)) == "При това съобщение: лек разговор, Телеграм."
    assert facts_line(way()) == ""


def test_the_version_that_gave_the_answer():
    when = full_label(AT)
    assert version_line(way()) == f"{when} · версия на сървъра fa6b616"
    changed = {"id": "x", "commit": "fa6b6162", "uncommitted": True, "settings": []}
    assert version_line(way(version=changed)) == (
        f"{when} · версия на сървъра fa6b616 с незаписани промени"
    )
    assert version_line(way(version={**changed, "commit": ""})) == when


def test_the_text_of_a_step():
    parts = [
        step(),
        step(what="web", what_title="интернет"),
        step(what="new"),
        step(n=3, ms=879),
    ]
    steps = way(parts=[{"id": "p", "title": "P", "steps": parts}]).parts[0].steps
    assert [step_text(s) for s in steps] == [
        "Стъпка",
        "Стъпка: интернет",
        "Стъпка: new",
        "Стъпка (3) – 0,9 сек",
    ]


def test_a_state_this_client_does_not_know_shows_its_name():
    assert state_look("failed") is STATES["failed"]
    assert state_look("paused").word == "paused"


def test_the_text_of_a_call_and_of_a_request():
    shown = way()
    call, names = shown.tools[0], {"web_search": "търсене в интернет"}
    assert tool_text(call) == "търсене в интернет – 1,2 сек"
    assert tool_text(call.model_copy(update={"result": "refused"})) == (
        "търсене в интернет – 1,2 сек, отказано"
    )
    assert tool_text(call.model_copy(update={"result": "new"})).endswith(", new")
    assert round_text(1, shown.rounds[0], names) == (
        "1. 0,9 сек, поиска: търсене в интернет"
    )
    assert round_text(2, shown.rounds[1], names) == (
        "2. 2,8 сек, прочете 3667 токена, написа 68"
    )
    odd = shown.rounds[0].model_copy(update={"thinking": True, "end": "silent"})
    assert (
        round_text(1, odd, {}) == "1. 0,9 сек, с мислене, поиска: web_search, замълча"
    )


# ---------------------------------------------------------------- the dialog
def test_the_map_shows_every_step_also_those_that_did_nothing(mock_page):
    shown = AnswerWayDialog(mock_page, way())
    shown.open()

    mock_page.show_dialog.assert_called_once_with(shown.dialog)
    assert texts(shown.map.steps) == [
        "Какво знае",
        "Спомени",
        "нямаше работа",
        "Дневник",
        "изключена",
        "Книги",
        "не се стигна дотам",
        "Моделът пише",
        "Кодът задължава инструмент: търсене в интернет",
        "Подреждане",
        "не успя",
    ]
    whole = texts(shown.dialog.content)
    assert count_line(shown.map.way) == "Включиха се 2 от 5 стъпки."
    assert count_line(shown.map.way) in whole
    assert "търсене в интернет – 1,2 сек" in whole
    assert "2. 2,8 сек, прочете 3667 токена, написа 68" in whole
    # An empty line is not drawn (this answer has no facts).
    assert "" not in whole


def test_the_switch_leaves_the_steps_that_took_part(mock_page):
    shown = AnswerWayDialog(mock_page, way())

    shown.map.only_used.value = True
    shown.map.only_used.on_change(None)
    assert texts(shown.map.steps) == [
        "Моделът пише",
        "Кодът задължава инструмент: търсене в интернет",
        "Подреждане",
        "не успя",
    ]

    shown.map.only_used.value = False
    shown.map.only_used.on_change(None)
    assert "Спомени" in texts(shown.map.steps)


def test_a_step_that_took_part_stands_out(mock_page):
    rows = [
        control
        for control in AnswerWayDialog(mock_page, way()).map.steps.controls
        if isinstance(control, ft.Row)
    ]
    colors = {texts(row)[0]: row.controls[1].color for row in rows}
    assert colors["Спомени"] == theme.MUTED
    assert colors["Подреждане"] is None


def test_an_answer_of_the_code_has_no_tools_and_no_requests(mock_page):
    shown = AnswerWayDialog(
        mock_page, way(code="help", model=None, tools=None, rounds=None)
    )
    whole = texts(shown.dialog.content)
    assert "Инструментите един по един" not in whole
    assert "Питанията към модела" not in whole


def test_the_dialog_closes(mock_page):
    shown = AnswerWayDialog(mock_page, way())
    shown.open()
    shown.dialog.update = MagicMock()

    shown.dialog.actions[0].on_click(None)

    assert shown.dialog.open is False


# ---------------------------------------------------------------- the button
def answer(page, api_client, message_id: str | None = ANSWER_ID) -> ChatMessage:
    return ChatMessage(
        role="assistant",
        text="отговор",
        page=page,
        api_client=api_client,
        message_id=message_id,
    )


def said(mock_page) -> str:
    return mock_page.show_dialog.call_args.args[0].content.value


def test_the_button_needs_a_stored_answer(mock_page, mock_api_client):
    message = answer(mock_page, mock_api_client, message_id=None)
    assert not message.way_btn.visible

    message.set_message_id(ANSWER_ID)
    assert message.way_btn.visible
    assert message.way_btn in message.top_row.controls

    question = ChatMessage(role="user", text="въпрос", api_client=mock_api_client)
    assert not hasattr(question, "way_btn")


@pytest.mark.asyncio
async def test_the_button_opens_the_map_of_its_answer(mock_page, mock_api_client):
    mock_api_client.get_answer_way = AsyncMock(return_value=way())
    message = answer(mock_page, mock_api_client)

    await message.way_btn.on_click(None)

    mock_api_client.get_answer_way.assert_awaited_once_with(ANSWER_ID)
    dialog = mock_page.show_dialog.call_args.args[0]
    assert "Моделът пише" in texts(dialog.content)


@pytest.mark.asyncio
async def test_an_answer_with_no_passport_says_so_and_can_still_be_rated(
    mock_page, mock_api_client
):
    mock_api_client.get_answer_way = AsyncMock(side_effect=APIError(404, "not found"))
    message = answer(mock_page, mock_api_client)

    await message.way_btn.on_click(None)

    assert said(mock_page) == WAY_MISSING_TEXT
    assert message.message_id == ANSWER_ID
    assert message.thumb_up_btn.visible


@pytest.mark.asyncio
async def test_a_failure_is_said_and_the_button_works_again(mock_page, mock_api_client):
    mock_api_client.get_answer_way = AsyncMock(side_effect=APIError(500, "boom"))
    message = answer(mock_page, mock_api_client)

    await message.way_btn.on_click(None)
    assert said(mock_page).startswith(WAY_FAILED_TEXT)

    mock_api_client.get_answer_way = AsyncMock(return_value=way())
    await message.way_btn.on_click(None)
    mock_api_client.get_answer_way.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_second_press_while_it_loads_does_nothing(mock_page, mock_api_client):
    ready = asyncio.Event()

    async def slow(_message_id):
        await ready.wait()
        return way()

    mock_api_client.get_answer_way = AsyncMock(side_effect=slow)
    message = answer(mock_page, mock_api_client)
    first = asyncio.create_task(message.way_btn.on_click(None))
    await asyncio.sleep(0)

    await message.way_btn.on_click(None)
    ready.set()
    await first

    mock_api_client.get_answer_way.assert_awaited_once()
    mock_page.show_dialog.assert_called_once()


@pytest.mark.asyncio
async def test_an_answer_with_no_id_asks_nothing(mock_page, mock_api_client):
    mock_api_client.get_answer_way = AsyncMock()

    await answer(mock_page, mock_api_client, message_id=None)._show_way(None)

    mock_api_client.get_answer_way.assert_not_awaited()


# ---------------------------------------------------------- "Тук сбърка"
def mistake(**fields) -> dict:
    return {
        "what": "",
        "kind": "",
        "read_kind": "his_day",
        "whats": [
            {"id": "misread", "title": "Не ме разбра"},
            {"id": "tone", "title": "Не този тон"},
        ],
        "kinds": [
            {"id": "health", "title": "здравето му"},
            {"id": "his_day", "title": "как минава денят му"},
        ],
        **fields,
    }


async def opened(mock_page, api_client, **fields):
    """The box of the dialog the button of an answer opens."""
    api_client.get_answer_way = AsyncMock(return_value=way(mistake=mistake(**fields)))
    await answer(mock_page, api_client).way_btn.on_click(None)
    return mock_page.show_dialog.call_args.args[0].content.mistake_box


def chosen(box) -> list[str]:
    chips = box.whats.controls + box.kinds.controls
    return [chip.data for chip in chips if chip.selected]


@pytest.mark.asyncio
async def test_a_mistake_is_marked_and_taken_back(mock_page, mock_api_client):
    mock_api_client.mark_mistake = AsyncMock()
    box = await opened(mock_page, mock_api_client)
    assert not box.rows.visible
    box.button.on_click(None)
    assert box.rows.visible
    assert "Лили го взе за: как минава денят му." in " ".join(texts(box.rows))
    misread, health = box.whats.controls[0], box.kinds.controls[0]

    await misread.on_select(None)
    mock_api_client.mark_mistake.assert_awaited_with(ANSWER_ID, "misread", "")
    await health.on_select(None)
    mock_api_client.mark_mistake.assert_awaited_with(ANSWER_ID, "misread", "health")
    assert chosen(box) == ["misread", "health"]

    await box.whats.controls[1].on_select(None)
    mock_api_client.mark_mistake.assert_awaited_with(ANSWER_ID, "tone", "health")
    assert chosen(box) == ["tone", "health"], "one of each row"

    await health.on_select(None)
    mock_api_client.mark_mistake.assert_awaited_with(ANSWER_ID, "tone", "")
    assert chosen(box) == ["tone"]


@pytest.mark.asyncio
async def test_a_marked_answer_opens_with_its_mark(mock_page, mock_api_client):
    box = await opened(mock_page, mock_api_client, kind="health")
    assert box.rows.visible
    assert chosen(box) == ["health"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "text"),
    [
        (APIError(404, "answer not found"), MISTAKE_GONE_TEXT),
        (APIError(500, "boom"), MISTAKE_FAILED_TEXT),
    ],
)
async def test_a_mark_that_was_not_kept_does_not_look_kept(
    mock_page, mock_api_client, failure, text
):
    box = await opened(mock_page, mock_api_client)
    mock_api_client.mark_mistake = AsyncMock(side_effect=failure)
    chip = box.whats.controls[0]
    chip.selected = True  # the press as the client draws it

    await chip.on_select(None)

    assert chosen(box) == []
    assert said(mock_page).startswith(text)


@pytest.mark.asyncio
async def test_a_second_choice_while_one_is_kept_waits_its_turn(
    mock_page, mock_api_client
):
    ready = asyncio.Event()

    async def slow(*_):
        await ready.wait()

    mock_api_client.mark_mistake = AsyncMock(side_effect=slow)
    box = await opened(mock_page, mock_api_client)
    first = asyncio.create_task(box.whats.controls[0].on_select(None))
    await asyncio.sleep(0)
    await box.whats.controls[1].on_select(None)
    ready.set()
    await first

    mock_api_client.mark_mistake.assert_awaited_once()
    assert chosen(box) == ["misread"]


def test_what_the_server_took_the_message_for():
    assert read_line(way(mistake=mistake(read_kind="")).mistake) == ""
    assert read_line(way(mistake=mistake(read_kind="new")).mistake) == (
        "Лили го взе за: new."
    )


def test_an_older_server_has_no_marks(mock_page):
    assert AnswerWayDialog(mock_page, way(), AsyncMock()).map.mistake_box is None
