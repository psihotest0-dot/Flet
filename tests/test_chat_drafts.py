"""What is typed and not sent stays with its chat (``views.chat_drafts``)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from helpers import real_session

from api.models import ArchiveResult, ChatAttachment
from state.settings import Settings, load_settings, save_settings
from views.chat import FIELD_TAKEN_TEXT, ChatView
from views.chat_archive import TO_ARCHIVE
from views.chat_drafts import DRAFT_ICON

CHAT_1 = "11111111-1111-1111-1111-111111111111"
CHAT_2 = "22222222-2222-2222-2222-222222222222"
TG = "tg-1607252727"


@pytest.fixture
def view(mock_page, mock_api_client) -> ChatView:
    save_settings(
        Settings(
            user_id="user-1",
            session_id=CHAT_1,
            chat_sessions=[
                {"id": CHAT_1, "name": "Чат 1"},
                {"id": CHAT_2, "name": "Рецепти"},
                {"id": TG, "name": "Telegram"},
            ],
        )
    )
    mock_api_client.archive_session = AsyncMock(
        return_value=ArchiveResult(archived=True, archive_id="archived:1")
    )
    view = ChatView(mock_page, mock_api_client)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()
    return view


async def pick(view: ChatView, session_id: str) -> None:
    """Choose a chat from the list."""
    view.session_dropdown.value = session_id
    await view.on_session_change(None)


def type_text(view: ChatView, text: str) -> None:
    view.input_field.value = text
    view._input_text = text


def marked(view: ChatView) -> list[str]:
    """The chats the list shows as having something begun."""
    options = view.session_dropdown.options
    assert {o.trailing_icon for o in options} <= {None, DRAFT_ICON}
    return [o.key for o in options if o.trailing_icon]


# ------------------------------------------------------------- going between chats
@pytest.mark.asyncio
async def test_each_chat_keeps_its_own_text(view):
    type_text(view, "за първия")
    await pick(view, CHAT_2)
    assert view.input_field.value == "", "it is not sent to the wrong chat"

    type_text(view, "за втория")
    await pick(view, CHAT_1)
    assert view.input_field.value == "за първия"

    await pick(view, CHAT_2)
    assert view.input_field.value == "за втория"


@pytest.mark.asyncio
async def test_the_list_marks_the_chats_with_something_begun(view):
    assert marked(view) == []

    type_text(view, "започнато")
    await pick(view, CHAT_2)
    assert marked(view) == [CHAT_1]

    await pick(view, CHAT_1)
    assert marked(view) == [], "it is in the field now"


@pytest.mark.asyncio
async def test_the_marks_reach_a_real_page(view):
    # Flet freezes an option once a list with the same keys took its place: a mark put
    # on the option itself raised in the window and in no test with a mock page.
    session, connection = real_session()
    del view.update
    session.page.add(view)

    type_text(view, "започнато")
    await pick(view, CHAT_2)
    assert marked(view) == [CHAT_1]

    connection.sent.clear()
    await pick(view, CHAT_1)
    assert marked(view) == []
    assert connection.sent


@pytest.mark.asyncio
async def test_blanks_are_no_draft(view):
    type_text(view, "  \n ")
    await pick(view, CHAT_2)

    assert view._drafts == {}
    assert marked(view) == []


@pytest.mark.asyncio
async def test_a_draft_that_was_cleared_does_not_come_back(view):
    type_text(view, "започнато")
    await pick(view, CHAT_2)
    await pick(view, CHAT_1)
    type_text(view, "")
    await pick(view, CHAT_2)
    await pick(view, CHAT_1)

    assert view.input_field.value == ""


@pytest.mark.asyncio
async def test_a_new_chat_begins_with_an_empty_field(view):
    type_text(view, "за първия")

    await view.on_new_chat_click(None)

    assert view.input_field.value == ""
    assert marked(view) == [CHAT_1]
    await pick(view, CHAT_1)
    assert view.input_field.value == "за първия"


@pytest.mark.asyncio
async def test_a_draft_that_comes_back_is_not_taken_for_a_paste(view):
    long_text = "дълъг текст " * 2000
    type_text(view, long_text)
    await pick(view, CHAT_2)
    await pick(view, CHAT_1)

    with patch("views.chat_attachments.confirm_dialog", new=AsyncMock()) as ask:
        view.input_field.value = long_text + "."
        await view.on_input_change(None)

    ask.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_draft_is_written_to_the_settings(view):
    type_text(view, "нещо лично")
    await pick(view, CHAT_2)

    assert "нещо лично" not in load_settings().model_dump_json()


# ----------------------------------------------------- a chat that ends or begins again
@pytest.mark.parametrize("session_id", [CHAT_1, TG])
@pytest.mark.asyncio
async def test_an_emptied_chat_keeps_what_was_being_written(view, session_id):
    await pick(view, session_id)
    type_text(view, "следващото съобщение")

    with patch("views.chat.choice_dialog", new=AsyncMock(return_value=TO_ARCHIVE)):
        await view.on_delete_chat_click(None)

    assert (view.session_id == session_id) is (session_id == TG)
    assert view.input_field.value == "следващото съобщение"
    assert view._drafts == {}


@pytest.mark.asyncio
async def test_a_chat_left_while_it_is_emptied_keeps_its_text(view, mock_api_client):
    type_text(view, "за първия")

    async def archive(*_args):
        await pick(view, CHAT_2)
        type_text(view, "за втория")
        return ArchiveResult(archived=True, archive_id="archived:1")

    mock_api_client.archive_session = archive
    with patch("views.chat.choice_dialog", new=AsyncMock(return_value=TO_ARCHIVE)):
        await view.on_delete_chat_click(None)

    # The chat the person went to stays open; the text waits in the emptied one.
    assert view.session_id == CHAT_2
    assert view.input_field.value == "за втория"
    emptied = view.session_dropdown.options[0].key
    assert emptied != CHAT_1
    assert view._drafts == {emptied: "за първия"}


@pytest.mark.parametrize("text", ["започнато", ""])
@pytest.mark.asyncio
async def test_a_chat_taken_off_the_list_takes_its_text_along_and_says_so(view, text):
    type_text(view, text)

    with patch("views.chat.confirm_dialog", new=AsyncMock(return_value=True)) as ask:
        await view.on_remove_chat_click(None)

    assert ("Започнатото съобщение" in ask.await_args.args[2]) is bool(text)
    assert view.session_id == CHAT_2
    assert view.input_field.value == ""
    assert view._drafts == {}


@pytest.mark.asyncio
async def test_a_chat_that_could_not_be_taken_off_keeps_its_text(view, mock_api_client):
    type_text(view, "започнато")
    mock_api_client.archive_session.side_effect = httpx.ConnectError("down")

    with patch("views.chat.confirm_dialog", new=AsyncMock(return_value=True)):
        await view.on_remove_chat_click(None)

    assert view.session_id == CHAT_1
    assert view.input_field.value == "започнато"


# ------------------------------------------------------------- what ends after a wait
@pytest.mark.asyncio
async def test_a_paste_attached_after_the_chat_was_left_is_not_written_into_the_other(
    view, mock_api_client
):
    pasted = "ред\n" * 3000
    view.input_field.value = pasted
    view._input_text = ""

    async def attach(*_args, **_kwargs):
        await pick(view, CHAT_2)
        type_text(view, "за втория")
        return ChatAttachment(id="a1", name="paste_1.txt", size=1)

    with (
        patch(
            "views.chat_attachments.confirm_dialog", new=AsyncMock(return_value=True)
        ),
        patch.object(view, "_store_attachment", new=attach),
    ):
        await view.on_input_change(None)

    assert view.session_id == CHAT_2
    assert view.input_field.value == "за втория"
    assert view._drafts == {}, "the pasted text is a file now, nothing else was typed"


@pytest.mark.asyncio
async def test_a_message_that_failed_does_not_write_over_a_new_text(
    view, mock_api_client
):
    async def fails(*_args, **_kwargs):
        view.input_field.value = "вече пиша друго"
        raise httpx.ConnectError("down")
        yield

    mock_api_client.stream_chat = fails
    type_text(view, "първото")

    await view.send_message_click(None)

    assert view.input_field.value == "вече пиша друго"
    failed = view._last_assistant_msg.failed_turn
    assert failed is not None and failed.text == "първото", "it can be sent again"


# ================================================ a message another tab made ready
def test_a_ready_message_waits_in_the_field_to_be_sent(view):
    assert view.offer_message("платих сметка № 1") is True
    assert view.input_field.value == "платих сметка № 1"

    # It was not sent: another bill takes its place.
    assert view.offer_message("платих сметка № 2") is True
    assert view.input_field.value == "платих сметка № 2"


def test_a_ready_message_does_not_write_over_a_draft(view):
    type_text(view, "започнато")

    with patch("views.chat.show_notice") as notice:
        assert view.offer_message("платих сметка № 1") is False

    assert view.input_field.value == "започнато"
    assert notice.call_args.args[1] == FIELD_TAKEN_TEXT
