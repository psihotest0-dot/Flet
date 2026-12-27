"""The list of the chats does not fill up: no second empty one, and a way out of it."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from api.models import ArchiveResult, ChatAttachment, Message, SessionBook
from state.chat_sessions import remove_chat_session
from state.settings import Settings, load_settings, save_settings
from views.chat import ChatView
from views.chat_paired import EMPTY_TAIL

CHAT_1 = "11111111-1111-1111-1111-111111111111"
CHAT_2 = "22222222-2222-2222-2222-222222222222"
CHAT_3 = "33333333-3333-3333-3333-333333333333"
TG = "tg-1607252727"
NAMES = {CHAT_1: "Чат 1", CHAT_2: "Рецепти", CHAT_3: "Чат 3", TG: "Telegram"}


def stored(*ids: str, active: str) -> Settings:
    return Settings(
        user_id="user-1",
        session_id=active,
        chat_sessions=[{"id": i, "name": NAMES[i]} for i in ids],
        cloud_modes={CHAT_2: "home"},
    )


@pytest.fixture
def make_view(mock_page, mock_api_client):
    def make(*ids: str, active: str) -> ChatView:
        save_settings(stored(*ids, active=active))
        mock_api_client.archive_session = AsyncMock(
            return_value=ArchiveResult(archived=True, archive_id="archived:1")
        )
        view = ChatView(mock_page, mock_api_client)
        view.update = MagicMock()
        view.scroll_to_bottom = MagicMock()
        mock_page.run_task.reset_mock()
        return view

    return make


def keys(view: ChatView) -> list[str]:
    return [option.key for option in view.session_dropdown.options]


def saved_ids() -> list[str]:
    return [chat["id"] for chat in load_settings().chat_sessions]


def answering(answer: bool):
    return patch("views.chat.confirm_dialog", new=AsyncMock(return_value=answer))


# ----------------------------------------------------------- no second empty chat
@pytest.mark.asyncio
async def test_a_new_chat_that_is_still_empty_is_not_followed_by_another(make_view):
    view = make_view(CHAT_1, active=CHAT_1)

    await view.on_new_chat_click(None)
    first = view.session_id
    with patch("views.chat.show_notice") as notice:
        await view.on_new_chat_click(None)
        await view.on_new_chat_click(None)

    assert view.session_id == first
    assert keys(view) == [CHAT_1, first]
    assert saved_ids() == [CHAT_1, first]
    assert "празен" in notice.call_args.args[1], "the button says why nothing happened"


@pytest.mark.parametrize("used", ["message", "file", "book", "unknown", "telegram"])
@pytest.mark.asyncio
async def test_a_chat_with_anything_in_it_is_followed_by_a_new_one(make_view, used):
    view = make_view(CHAT_1, TG, active=TG if used == "telegram" else CHAT_1)
    view._tail_id = EMPTY_TAIL
    if used == "message":
        view.add_message("user", "x", notify=False)
    elif used == "file":
        view.attachments = [ChatAttachment(id="1", name="a.txt")]
    elif used == "book":
        view.pinned_book = SessionBook(file_id="1", file_name="b")
    elif used == "unknown":
        # The history did not come yet: it may be full of messages.
        view._tail_id = None

    await view.on_new_chat_click(None)

    assert len(keys(view)) == 3


@pytest.mark.asyncio
async def test_an_old_chat_whose_history_is_empty_counts_as_empty(
    make_view, mock_api_client
):
    view = make_view(CHAT_1, active=CHAT_1)
    mock_api_client.get_messages = AsyncMock(return_value=[])
    await view.load_history()
    with patch("views.chat.show_notice"):
        await view.on_new_chat_click(None)
    assert keys(view) == [CHAT_1]

    mock_api_client.get_messages = AsyncMock(
        return_value=[Message(id="m1", role="user", content="x")]
    )
    await view.load_history()
    await view.on_new_chat_click(None)
    assert len(keys(view)) == 2


# ----------------------------------------------------------- off the list
def test_the_menu_has_the_way_out_and_it_waits_for_an_answer(make_view):
    view = make_view(CHAT_1, CHAT_2, active=CHAT_1)
    assert view.remove_item in view.more_btn.items
    assert view.remove_item.on_click == view.on_remove_chat_click

    view._set_streaming_ui(True)
    assert view.remove_item.disabled is True
    view._set_streaming_ui(False)
    assert view.remove_item.disabled is False


@pytest.mark.parametrize(
    ("active", "opens"), [(CHAT_1, CHAT_2), (CHAT_2, CHAT_3), (CHAT_3, CHAT_2)]
)
@pytest.mark.asyncio
async def test_a_removed_chat_leaves_its_conversation_in_the_archive(
    make_view, mock_page, mock_api_client, active, opens
):
    view = make_view(CHAT_1, CHAT_2, CHAT_3, active=active)

    with answering(True), patch("views.chat.show_snackbar") as snackbar:
        await view.on_remove_chat_click(None)

    # The id that leaves the settings is the only key to the conversation.
    mock_api_client.archive_session.assert_awaited_once_with(active, NAMES[active])
    left = [i for i in (CHAT_1, CHAT_2, CHAT_3) if i != active]
    assert keys(view) == left
    assert saved_ids() == left
    assert view.session_id == view.session_dropdown.value == opens
    assert load_settings().session_id == opens
    assert (CHAT_2 in load_settings().cloud_modes) is (active != CHAT_2)
    # The chat that opens has a history to read.
    mock_page.run_task.assert_any_call(view.load_history)
    assert "Разговорът е в архива" in snackbar.call_args.args[1]
    assert snackbar.call_args.kwargs == {"success": True}


@pytest.mark.asyncio
async def test_an_empty_chat_is_removed_without_talk_of_the_archive(
    make_view, mock_api_client
):
    view = make_view(CHAT_1, CHAT_2, active=CHAT_1)
    mock_api_client.archive_session = AsyncMock(
        return_value=ArchiveResult(archived=False)
    )

    with answering(True), patch("views.chat.show_snackbar") as snackbar:
        await view.on_remove_chat_click(None)

    assert keys(view) == [CHAT_2]
    assert "архив" not in snackbar.call_args.args[1]


@pytest.mark.asyncio
async def test_a_no_changes_nothing(make_view, mock_api_client):
    view = make_view(CHAT_1, CHAT_2, active=CHAT_1)

    with answering(False):
        await view.on_remove_chat_click(None)

    mock_api_client.archive_session.assert_not_awaited()
    assert keys(view) == saved_ids() == [CHAT_1, CHAT_2]


@pytest.mark.asyncio
async def test_a_chat_whose_conversation_was_not_archived_stays(
    make_view, mock_api_client, caplog
):
    view = make_view(CHAT_1, CHAT_2, active=CHAT_2)
    mock_api_client.archive_session = AsyncMock(side_effect=httpx.ConnectError("x"))

    with answering(True), patch("views.chat.show_snackbar") as snackbar:
        await view.on_remove_chat_click(None)

    assert "чатът е непроменен" in snackbar.call_args.args[1]
    assert keys(view) == saved_ids() == [CHAT_1, CHAT_2]
    assert view.session_id == CHAT_2
    assert "Рецепти" not in caplog.text
    assert CHAT_2 not in caplog.text


@pytest.mark.asyncio
async def test_a_failed_save_keeps_the_chat_empty_in_the_list(make_view):
    view = make_view(CHAT_1, CHAT_2, active=CHAT_2)
    view.add_message("user", "now in the archive", notify=False)

    with (
        answering(True),
        patch("views.chat.save_settings", return_value=False),
        patch("views.chat.show_snackbar") as snackbar,
    ):
        await view.on_remove_chat_click(None)

    assert "Грешка при запазване" in snackbar.call_args.args[1]
    assert view.session_id == view.settings.session_id == CHAT_2
    assert [chat["id"] for chat in view.settings.chat_sessions] == [CHAT_1, CHAT_2]
    assert view.settings.cloud_modes == {CHAT_2: "home"}
    assert view._messages_on_screen() == []


@pytest.mark.parametrize("why", ["telegram", "only-one"])
@pytest.mark.asyncio
async def test_a_chat_that_has_to_stay_says_why(make_view, mock_api_client, why):
    view = (
        make_view(CHAT_1, TG, active=TG)
        if why == "telegram"
        else make_view(CHAT_1, active=CHAT_1)
    )
    before = keys(view)

    with answering(True) as ask, patch("views.chat.show_snackbar") as snackbar:
        await view.on_remove_chat_click(None)

    ask.assert_not_awaited()
    mock_api_client.archive_session.assert_not_awaited()
    snackbar.assert_called_once()
    assert keys(view) == before


@pytest.mark.asyncio
async def test_a_chat_opened_during_the_question_is_not_the_one_removed(
    make_view, mock_api_client
):
    view = make_view(CHAT_1, CHAT_2, active=CHAT_1)

    async def yes(*_args, **_kwargs):
        view._activate_session(CHAT_2)
        return True

    with patch("views.chat.confirm_dialog", side_effect=yes):
        await view.on_remove_chat_click(None)

    mock_api_client.archive_session.assert_not_awaited()
    assert keys(view) == [CHAT_1, CHAT_2]


@pytest.mark.parametrize(
    ("ids", "session_id"),
    [((CHAT_1, CHAT_2), CHAT_3), ((CHAT_1,), CHAT_1), ((CHAT_1, TG), TG)],
)
def test_what_may_not_be_removed_changes_nothing(ids, session_id):
    settings = stored(*ids, active=ids[0])
    before = settings.model_dump()

    assert remove_chat_session(settings, session_id) is None
    assert settings.model_dump() == before


@pytest.mark.parametrize("saved", [True, False])
@pytest.mark.asyncio
async def test_a_chat_opened_while_another_is_removed_stays_open(
    make_view, mock_api_client, saved
):
    view = make_view(CHAT_1, CHAT_2, CHAT_3, active=CHAT_1)

    async def archive(*_args):
        view._activate_session(CHAT_3)
        view.settings.session_id = CHAT_3
        view.add_message("user", "here", notify=False)
        return ArchiveResult(archived=True, archive_id="archived:1")

    mock_api_client.archive_session = AsyncMock(side_effect=archive)

    with (
        answering(True),
        patch("views.chat.show_snackbar"),
        patch("views.chat.save_settings", return_value=saved),
    ):
        await view.on_remove_chat_click(None)

    assert view.session_id == view.settings.session_id == CHAT_3
    assert len(view.chat_list.controls) == 1, "its messages stay on the screen"
    assert keys(view) == ([CHAT_2, CHAT_3] if saved else [CHAT_1, CHAT_2, CHAT_3])
