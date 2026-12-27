"""The tab "Карти" (backend P182): the map of the tools, the list of the answers."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import flet as ft
import httpx
import pytest
import respx
from helpers import real_session

from api.client import APIClient
from api.errors import APIError
from api.models import AnswerWay, MapEntry, ToolMap, WayLine
from views import theme
from views.answer_way import WayMap
from views.chat_message import WAY_FAILED_TEXT, WAY_MISSING_TEXT
from views.maps import TOOLS, WAYS, MapsView
from views.tool_map import (
    NOTHING_TEXT,
    OLD_BACKEND_TEXT,
    WAYS_LABEL,
    ToolMapView,
    bad_ends,
    chosen_line,
    day_text,
    has_ways,
    look_of,
    map_line,
    measured_line,
    own_calls,
    results_line,
    times_text,
    used_line,
)
from views.ways import EMPTY_TEXT, MOST_ANSWERS, WaysView, answers_label, who_line

BASE = "http://localhost:8080"
USER_ID = "123e4567-e89b-12d3-a456-426614174000"
FIRST_ID = "6f1c2a52-0000-4000-8000-0000000000aa"
OTHER_ID = "6f1c2a52-0000-4000-8000-0000000000bb"
AT = datetime(2025, 12, 21, 13, 23, tzinfo=UTC)


def entry(kind: str = "tool", title: str = "търсене", **fields) -> MapEntry:
    values = {
        "kind": kind,
        "id": fields.pop("id", title),
        "title": title,
        "on": True,
        "state": "works",
        "used": 0,
        **fields,
    }
    return MapEntry(**values)


SEARCH = entry(
    id="web_search",
    title="търсене в интернет",
    road="„Потърси в интернет“ или бутонът.",
    state="weak",
    measured="2026-12-23",
    score="26 от 36 → 35 от 36",
    found="Измисляше число.",
    left="Утрешен влак не го потърси.",
    used=12,
    forced=1,
    last=AT,
    results={"ok": 9, "failed": 1},
    mean_ms=1400,
)
FETCH = entry(id="web_fetch", title="отваряне на страница")
HELP = entry("code", "какво мога", id="help", used=3, last=AT)
ROUTE = entry(
    "step", "Пътят", id="route", part="Разбира", results={"used": 5, "failed": 2}
)
PLAN = entry("step", "План", id="plan", part="Разбира", on=False, results={"off": 7})
BOOKS = entry("step", "Книги", id="books", part="Какво знае", results={"no": 7})
DIGEST = entry("job", "сутрешното съобщение", state="unmeasured", used=1, last=AT)


def the_map(**fields) -> ToolMap:
    def group(name: str, *entries: MapEntry) -> dict:
        return {
            "id": name,
            "title": name.capitalize(),
            "about": f"about {name}",
            "entries": [one.model_dump() for one in entries],
        }

    values = {
        "days": 0,
        "answers": 37,
        "first": AT,
        "groups": [
            group("tools", SEARCH, FETCH),
            group("code", HELP),
            group("steps", ROUTE, PLAN, BOOKS),
            group("self", DIGEST),
        ],
        **fields,
    }
    return ToolMap(**values)


def line(message_id: str = FIRST_ID, **fields) -> WayLine:
    values = {
        "message_id": message_id,
        "session_id": "s-1",
        "at": AT,
        "question": "Какво време ще е?",
        "whole_ms": 7400,
        **fields,
    }
    return WayLine(**values)


def a_way() -> AnswerWay:
    return AnswerWay(
        version={"id": "v", "commit": "abc1234", "settings": []},
        at=AT,
        model="gemma",
        parts=[],
        prepare_ms=1400,
        whole_ms=7400,
    )


def texts(control) -> list[str]:
    """Every text under ``control``, in the order of the screen."""
    if isinstance(control, ft.Text):
        return [control.value]
    found: list[str] = []
    for name in ("title", "subtitle"):
        if isinstance(inner := getattr(control, name, None), ft.Control):
            found += texts(inner)
    if isinstance(inner := getattr(control, "content", None), ft.Control):
        found += texts(inner)
    elif isinstance(inner, str):
        found.append(inner)
    for child in getattr(control, "controls", None) or []:
        found += texts(child)
    return found


def tiles(view: ToolMapView) -> dict[str, ft.ExpansionTile]:
    """The entries that are shown, by their title."""
    return {
        control.content.title.value: control.content
        for control in view.list_column.controls
        if isinstance(control, ft.Container)
    }


# --------------------------------------------------------------------- client
@respx.mock
@pytest.mark.asyncio
async def test_the_client_asks_for_the_window_and_for_the_entry():
    tools = respx.get(f"{BASE}/ways/map").mock(
        return_value=httpx.Response(200, json=the_map().model_dump(mode="json"))
    )
    ways = respx.get(f"{BASE}/ways").mock(
        return_value=httpx.Response(
            200, json={"answers": [line().model_dump(mode="json")]}
        )
    )
    async with APIClient(base_url=BASE, user_id=USER_ID) as client:
        assert (await client.get_tool_map()).answers == 37
        assert not tools.calls.last.request.url.params
        await client.get_tool_map(7)
        assert tools.calls.last.request.url.params["days"] == "7"

        assert (await client.list_ways())[0].question == "Какво време ще е?"
        assert dict(ways.calls.last.request.url.params) == {"limit": "50"}
        await client.list_ways("tool", "web_search", 20)
        assert dict(ways.calls.last.request.url.params) == {
            "limit": "20",
            "kind": "tool",
            "id": "web_search",
        }


# ------------------------------------------------------------------ sentences
def test_the_uses_of_an_entry():
    assert times_text(1) == "1 път"
    assert times_text(12) == "12 пъти"
    assert used_line(FETCH) == "още не е ползвано"
    assert used_line(SEARCH).startswith("12 пъти · последно 21.12.2025 ")
    assert used_line(entry(used=2)) == "2 пъти"


def test_how_the_uses_ended():
    assert results_line(FETCH) == ""
    assert (
        results_line(SEARCH)
        == "При отговорите: добре 9, не успя 1; кодът я задължи 1 път."
    )
    assert results_line(ROUTE) == "При отговорите: включи се 5, не успя 2."
    # A result this client does not know yet shows its own name.
    assert results_line(entry(results={"new": 1})) == "При отговорите: new 1."
    assert bad_ends(SEARCH) == 1
    assert bad_ends(entry(results={"bad_args": 2, "failed": 1, "refused": 4})) == 3
    assert bad_ends(FETCH) == 0


def test_who_chose_the_tool():
    assert own_calls(SEARCH) == 9
    assert chosen_line(SEARCH) == "сама 9, от кода 1"
    assert chosen_line(entry(results={"ok": 2})) == "сама 2, от кода 0"
    assert chosen_line(entry(results={"ok": 1}, forced=2)) == "сама 0, от кода 2"
    # Called only before there were passports: who chose it is not known.
    assert chosen_line(entry(used=20)) == ""
    assert own_calls(entry(used=20)) == 0
    # A step is not chosen by anybody.
    assert chosen_line(ROUTE) == ""
    assert own_calls(ROUTE) == 0


def test_what_the_review_says():
    assert measured_line(FETCH) == ""
    assert measured_line(SEARCH) == "Мерено на 23.12.2026: 26 от 36 → 35 от 36"
    assert measured_line(entry(measured="2026-12-23")) == "Мерено на 23.12.2026"
    assert day_text("есента") == "есента"
    assert look_of(SEARCH).color == theme.ATTENTION
    assert look_of(FETCH).color == theme.OK
    assert look_of(PLAN).word == "изключено"
    assert look_of(entry(state="new")).word == "new"


def test_only_what_the_passports_counted_has_answers_to_show():
    assert has_ways(SEARCH)
    # Used before there were passports: there is no answer to show.
    assert not has_ways(entry(used=20))
    assert has_ways(HELP)
    assert not has_ways(entry("code"))
    assert has_ways(ROUTE)
    assert has_ways(entry("step", results={"failed": 1}))
    assert not has_ways(BOOKS)
    assert not has_ways(DIGEST)


def test_the_line_of_the_counts():
    assert (
        map_line(the_map())
        == "Преброени 37 отговора от 21.12.2025 · включиха се 3 от 7"
    )
    none = the_map(answers=1, first=None, groups=[])
    assert map_line(none) == "Преброен 1 отговор · включиха се 0 от 0"


def test_who_answered():
    assert who_line(line(code_title="напомняне")) == "кодът: напомняне"
    assert who_line(line(tools=["а", "б"])) == "моделът, с а, б"
    assert who_line(line()) == "моделът"
    assert answers_label(1) == "1 отговор"
    assert answers_label(50) == "50 отговора"


# ----------------------------------------------------------- the map of the tools
@pytest.fixture
def tool_map(mock_page, mock_api_client):
    mock_api_client.get_tool_map = AsyncMock(return_value=the_map())
    asked: list[MapEntry] = []
    view = ToolMapView(mock_page, mock_api_client, on_ways=asked.append)
    view.asked = asked
    return view


@pytest.mark.asyncio
async def test_every_group_is_shown_and_the_steps_by_their_part(tool_map):
    await tool_map.load()

    tool_map.api_client.get_tool_map.assert_awaited_once_with(None)
    headings = [
        control.value
        for control in tool_map.list_column.controls
        if isinstance(control, ft.Text)
    ]
    assert headings == [
        "Tools (2)",
        "about tools",
        "Code (1)",
        "about code",
        "Steps (3)",
        "about steps",
        "Разбира",
        "Какво знае",
        "Self (1)",
        "about self",
    ]
    assert len(tiles(tool_map)) == 7


@pytest.mark.asyncio
async def test_an_entry_opens_to_everything_known_of_it(tool_map):
    await tool_map.load()

    tile = tiles(tool_map)["търсене в интернет"]
    assert "не успя 1 път" in texts(tile.subtitle)
    assert "сама 9, от кода 1" in texts(tile.subtitle)
    shown = texts(ft.Column(tile.controls))
    assert shown == [
        "Как се стига дотук: „Потърси в интернет“ или бутонът.",
        "При отговорите: добре 9, не успя 1; кодът я задължи 1 път.",
        "Отнема средно 1,4 сек.",
        "Мерено на 23.12.2026: 26 от 36 → 35 от 36",
        "Намерено и поправено: Измисляше число.",
        "Още слабо: Утрешен влак не го потърси.",
        WAYS_LABEL,
    ]
    tile.controls[-1].on_click(None)
    assert tool_map.asked == [SEARCH]

    assert "Изключено." in texts(ft.Column(tiles(tool_map)["План"].controls))
    # Nothing at all is known: the word of its mark, not an empty space.
    assert texts(ft.Column(tiles(tool_map)["отваряне на страница"].controls)) == [
        "мерено, работи"
    ]


@pytest.mark.parametrize(
    ("choice", "left"),
    [
        ("used", ["търсене в интернет", "какво мога", "сутрешното съобщение"]),
        ("own", ["търсене в интернет"]),
        ("unused", ["отваряне на страница", "Пътят", "Книги"]),
        ("failed", ["търсене в интернет", "Пътят"]),
        ("weak", ["търсене в интернет"]),
        ("unmeasured", ["сутрешното съобщение"]),
        ("off", ["План"]),
    ],
)
@pytest.mark.asyncio
async def test_a_choice_leaves_its_entries_and_asks_nothing(tool_map, choice, left):
    # Before the first load there is nothing to draw.
    tool_map.choice.on_select(None)
    await tool_map.load()

    tool_map.choice.value = choice
    tool_map.choice.on_select(None)

    assert list(tiles(tool_map)) == left
    tool_map.api_client.get_tool_map.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_choice_with_nothing_says_so(tool_map):
    tool_map.api_client.get_tool_map.return_value = the_map(groups=[])
    await tool_map.load()
    assert texts(tool_map.list_column) == [NOTHING_TEXT]


@pytest.mark.asyncio
async def test_another_period_is_counted_again(tool_map):
    tool_map.period.value = "7"
    await tool_map.period.on_select(None)
    tool_map.api_client.get_tool_map.assert_awaited_once_with(7)


@pytest.mark.asyncio
async def test_an_open_entry_stays_open_when_the_list_is_drawn_again(tool_map):
    await tool_map.load()
    tile = tiles(tool_map)["Пътят"]
    assert not tile.expanded

    tile.on_change(ft.Event("change", tile, data=True))
    await tool_map.load()
    assert tiles(tool_map)["Пътят"].expanded
    assert not tiles(tool_map)["Книги"].expanded

    tile.on_change(ft.Event("change", tile, data=False))
    await tool_map.load()
    assert not tiles(tool_map)["Пътят"].expanded


@pytest.mark.asyncio
async def test_an_older_backend_is_named(tool_map):
    tool_map.api_client.get_tool_map.side_effect = APIError(404, "not found")
    await tool_map.load()
    assert tool_map.notice.value == OLD_BACKEND_TEXT


# -------------------------------------------------------------- the answers
@pytest.fixture
def ways(mock_page, mock_api_client):
    mock_api_client.list_ways = AsyncMock(
        return_value=[line(), line(OTHER_ID, question="", code_title="напомняне")]
    )
    mock_api_client.get_answer_way = AsyncMock(return_value=a_way())
    return WaysView(mock_page, mock_api_client)


@pytest.mark.asyncio
async def test_the_list_says_the_question_and_who_answered(ways):
    await ways.load()

    ways.api_client.list_ways.assert_awaited_once_with(None, None, MOST_ANSWERS)
    assert ways.count.value == "2 отговора"
    first, second = (texts(row) for row in ways.list_column.controls)
    assert first[0] == "Какво време ще е?"
    assert first[1].endswith("· моделът · 7,4 сек")
    assert second[0] == "(без думи)"
    assert "кодът: напомняне" in second[1]
    assert not ways.map_box.visible


@pytest.mark.asyncio
async def test_the_chosen_answer_is_marked_and_its_map_is_drawn(ways, mock_page):
    await ways.load()
    first, second = ways.list_column.controls

    await second.on_click(None)

    ways.api_client.get_answer_way.assert_awaited_once_with(OTHER_ID)
    assert (first.bgcolor, second.bgcolor) == (theme.CARD, theme.SELECTED)
    assert ways.map_box.visible
    assert isinstance(ways.map_box.content.controls[-1], WayMap)
    mock_page.show_dialog.assert_not_called()

    await ways.load()
    assert ways.list_column.controls[1].bgcolor == theme.SELECTED


@pytest.mark.asyncio
async def test_a_narrow_window_opens_the_map_over_the_list(ways, mock_page):
    mock_page.width = 700
    await ways.load()

    await ways.list_column.controls[0].on_click(None)

    assert not ways.map_box.visible
    dialog = mock_page.show_dialog.call_args.args[0]
    assert isinstance(dialog.content, WayMap)


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (APIError(404, "not found"), WAY_MISSING_TEXT),
        (APIError(500, "boom"), WAY_FAILED_TEXT),
    ],
)
@pytest.mark.asyncio
async def test_a_map_that_cannot_be_read_says_why(ways, error, said):
    await ways.load()
    ways.api_client.get_answer_way.side_effect = error

    await ways.list_column.controls[0].on_click(None)
    assert ways.notice.visible
    assert ways.notice.value.startswith(said)

    ways.api_client.get_answer_way.side_effect = None
    await ways.list_column.controls[0].on_click(None)
    assert not ways.notice.visible


@pytest.mark.parametrize("slow", [a_way(), APIError(500, "boom")], ids=["ok", "error"])
@pytest.mark.asyncio
async def test_only_the_newest_choice_is_drawn(ways, slow):
    ready = asyncio.Event()

    async def read(message_id):
        if message_id == OTHER_ID:
            return a_way()
        await ready.wait()
        if isinstance(slow, Exception):
            raise slow
        return slow

    ways.api_client.get_answer_way.side_effect = read
    await ways.load()
    first, second = ways.list_column.controls
    late = asyncio.create_task(first.on_click(None))
    await asyncio.sleep(0)
    await second.on_click(None)
    drawn = ways.map_box.content

    ready.set()
    await late

    assert ways.map_box.content is drawn
    assert not ways.notice.visible


@pytest.mark.asyncio
async def test_the_answers_of_one_entry_and_back_to_all(ways):
    ways.filter_by(SEARCH)
    await ways.load()

    ways.api_client.list_ways.assert_awaited_with("tool", "web_search", MOST_ANSWERS)
    assert ways.only_row.visible
    assert ways.only_text.value == "Само с: търсене в интернет"

    await ways.only_row.controls[-1].on_click(None)
    ways.api_client.list_ways.assert_awaited_with(None, None, MOST_ANSWERS)
    assert not ways.only_row.visible


@pytest.mark.asyncio
async def test_no_answers_is_said(ways):
    ways.api_client.list_ways.return_value = []
    await ways.load()
    assert texts(ways.list_column) == [EMPTY_TEXT]
    assert ways.count.value == ""


# ------------------------------------------------------------------- the tab
@pytest.mark.asyncio
async def test_the_tab_shows_the_tools_and_then_the_answers_of_an_entry(
    mock_api_client,
):
    mock_api_client.get_tool_map = AsyncMock(return_value=the_map())
    mock_api_client.list_ways = AsyncMock(return_value=[line()])
    # A real session: whether a screen loads itself when it comes on is Flet's work.
    session, _connection = real_session()
    page = session.page
    page.update()
    view = MapsView(page, mock_api_client)

    async def settle():
        for _ in range(10):
            await asyncio.sleep(0)

    page.add(view)
    await settle()
    tools = view.views[TOOLS]
    assert view.open_view is tools
    mock_api_client.get_tool_map.assert_awaited_once()
    mock_api_client.list_ways.assert_not_awaited()

    # "Виж отговорите": the list comes on with the answers of the entry only.
    tiles(tools)["търсене в интернет"].controls[-1].on_click(None)
    await settle()
    assert view.open_view is view.views[WAYS]
    assert (view.slots[TOOLS].visible, view.slots[WAYS].visible) == (False, True)
    mock_api_client.list_ways.assert_awaited_once_with(
        "tool", "web_search", MOST_ANSWERS
    )

    # Back, and to the list once more: each reads itself again.
    view.switch.selected = [TOOLS]
    view.switch.on_change(None)
    await settle()
    assert mock_api_client.get_tool_map.await_count == 2
    assert view.slots[TOOLS].visible

    view.switch.selected = [WAYS]
    view.switch.on_change(None)
    await settle()
    assert mock_api_client.list_ways.await_count == 2

    await view.refresh()
    assert mock_api_client.list_ways.await_count == 3
