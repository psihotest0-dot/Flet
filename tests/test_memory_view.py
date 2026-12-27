"""The tab "Памет": an open edit is not lost, and everything in the tab can be reached."""

from __future__ import annotations

from unittest.mock import AsyncMock

import flet as ft
import pytest

from api.models import Memory, Rule
from views import theme
from views.memory import MemoryView


def memory(memory_id: str, text: str, status: str = "active") -> Memory:
    return Memory(id=memory_id, content=text, status=status, importance=5)


@pytest.fixture
def view(mock_page, mock_api_client) -> MemoryView:
    return MemoryView(mock_page, mock_api_client)


async def load(view: MemoryView, api, *memories: Memory) -> None:
    api.list_memories = AsyncMock(return_value=list(memories))
    await view.load_memories()


def ids(view: MemoryView) -> list[str]:
    return [row.memory.id for row in view.list_column.controls]


# ------------------------------------------------------------------- an open edit
@pytest.mark.asyncio
async def test_an_open_edit_survives_a_new_list(view, mock_api_client):
    await load(view, mock_api_client, memory("m1", "old"), memory("m2", "other"))
    edited, other = view.list_column.controls
    edited._edit(None)
    edited.content_field.value = "a long text being written"
    edited.importance_dropdown.value = "9"

    # What a visit to another tab and back does (``TabSpec.reload``).
    await load(
        view,
        mock_api_client,
        memory("m0", "new"),
        memory("m1", "old"),
        memory("m2", "other"),
    )

    assert ids(view) == ["m0", "m1", "m2"]
    assert view.list_column.controls[1] is edited
    assert view.list_column.controls[2] is not other, "the rest is built again"
    assert edited.is_edited is True
    assert edited.content_field.value == "a long text being written"
    assert edited.importance_dropdown.value == "9"


@pytest.mark.asyncio
async def test_an_open_edit_is_saved_with_what_the_server_has_now(
    view, mock_api_client
):
    await load(view, mock_api_client, memory("m1", "old", "candidate"))
    (row,) = view.list_column.controls
    row._edit(None)
    row.content_field.value = "mine"
    # Activated from another client meanwhile.
    await load(view, mock_api_client, memory("m1", "old", "active"))
    assert row.status_text.value == "активен"
    assert row.activate_btn.visible is False
    mock_api_client.update_memory = AsyncMock(return_value=memory("m1", "mine"))

    await row._save(None)

    assert mock_api_client.update_memory.await_args.kwargs["status"] == "active"
    assert mock_api_client.update_memory.await_args.kwargs["content"] == "mine"
    assert row.is_edited is False
    assert row.content_text.value == "mine"


@pytest.mark.asyncio
async def test_a_given_up_edit_shows_what_the_server_has_now(view, mock_api_client):
    await load(view, mock_api_client, memory("m1", "old"))
    (row,) = view.list_column.controls
    row._edit(None)
    row.content_field.value = "mine"
    await load(view, mock_api_client, memory("m1", "changed elsewhere"))

    row._cancel(None)

    assert ids(view) == ["m1"]
    assert row.content_text.value == "changed elsewhere"
    assert row.content_field.value == "changed elsewhere"


@pytest.mark.asyncio
async def test_an_edit_that_the_filter_hides_stays_until_it_ends(view, mock_api_client):
    await load(view, mock_api_client, memory("m1", "old"))
    (row,) = view.list_column.controls
    row._edit(None)
    row.content_field.value = "mine"

    await load(view, mock_api_client)
    assert view.list_column.controls == [row]
    assert row.content_field.value == "mine"
    assert view.empty_hint.visible is False, "there is a row on the screen"

    row._cancel(None)

    assert view.list_column.controls == []
    assert view.empty_hint.visible is True


@pytest.mark.asyncio
async def test_a_row_that_is_not_edited_leaves_with_its_memory(view, mock_api_client):
    await load(view, mock_api_client, memory("m1", "old"))
    row = view.list_column.controls[0]
    row._edit(None)
    row._cancel(None)

    await load(view, mock_api_client, memory("m2", "other"))

    assert ids(view) == ["m2"]


# ---------------------------------------------------------- opened again, scrolled
@pytest.mark.asyncio
async def test_the_tab_opened_again_reads_the_proposals_and_the_rules_too(
    view, mock_api_client
):
    mock_api_client.list_rules = AsyncMock(
        return_value=[Rule(id=1, key="k", value="v")]
    )

    await view.refresh()

    mock_api_client.list_memories.assert_awaited_once()
    mock_api_client.list_proposals.assert_awaited_once()
    assert view.rules_tile.visible is True


def scrolls(control: ft.Control) -> bool:
    return getattr(control, "scroll", None) is not None


def test_the_whole_tab_scrolls_so_the_rules_cannot_hide_the_memories(view):
    # The list had a scroll of its own in what was left under the rules: with a dozen
    # of them open there was nothing left, and no way to reach the memories.
    column = view.content

    assert scrolls(column)
    assert column.expand is True
    assert not any(control.expand for control in column.controls)
    assert column.controls[-1] is view.list_column
    assert not scrolls(view.list_column)


# ------------------------------------------------------------------- the cards
@pytest.mark.asyncio
async def test_a_memory_that_waits_says_so_in_words(view, mock_api_client):
    await load(
        view,
        mock_api_client,
        memory("m1", "a", "candidate"),
        memory("m2", "b"),
        memory("m3", "c", "something new"),
    )

    waiting, active, unknown = view.list_column.controls
    assert (waiting.status_text.value, waiting.status_text.color) == (
        "чака активиране",
        theme.ATTENTION,
    )
    assert waiting.activate_btn.visible is True
    assert (active.status_text.value, active.status_text.color) == (
        "активен",
        theme.MUTED,
    )
    assert active.activate_btn.visible is False
    assert unknown.status_text.value == "something new", "a new word of the backend"


@pytest.mark.asyncio
async def test_an_activated_memory_changes_its_words_and_their_colour(
    view, mock_api_client
):
    await load(view, mock_api_client, memory("m1", "a", "candidate"))
    (card,) = view.list_column.controls
    mock_api_client.update_memory = AsyncMock(return_value=memory("m1", "a"))

    await card._activate(None)

    assert (card.status_text.value, card.status_text.color) == ("активен", theme.MUTED)


@pytest.mark.asyncio
async def test_the_filter_asks_the_backend_in_its_words(view, mock_api_client):
    assert [(o.key, o.text) for o in view.status_dropdown.options][1:] == [
        ("active", "Активни"),
        ("candidate", "Чакат активиране"),
    ]
    view.status_dropdown.value = "candidate"

    await view.load_memories()

    mock_api_client.list_memories.assert_awaited_once_with(status="candidate")


@pytest.mark.asyncio
async def test_activating_a_memory_leaves_what_is_typed_in_it(view, mock_api_client):
    await load(view, mock_api_client, memory("m1", "old", "candidate"))
    (card,) = view.list_column.controls
    card._edit(None)
    card.content_field.value = "a long text being written"
    card.importance_dropdown.value = "9"
    mock_api_client.update_memory = AsyncMock(return_value=memory("m1", "old"))

    await card._activate(None)

    assert card.is_edited is True
    assert card.content_field.value == "a long text being written"
    assert card.importance_dropdown.value == "9"
    assert card.status_text.value == "активен"
