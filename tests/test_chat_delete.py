from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from api.errors import APIError
from api.models import ArchiveResult
from api.stream import TextChunk
from state.chat_sessions import restart_chat_session
from state.settings import Settings, load_settings, save_settings
from views.chat import ChatView
from views.chat_archive import DELETE_FOR_GOOD, TO_ARCHIVE
from views.ui_utils import SETTINGS_NOT_SAVED_TEXT

CHAT_1 = "11111111-1111-1111-1111-111111111111"
CHAT_2 = "22222222-2222-2222-2222-222222222222"
CHAT_3 = "33333333-3333-3333-3333-333333333333"


def seed(session_id: str, chats: tuple[str, ...] = (CHAT_1, CHAT_2)) -> None:
    save_settings(
        Settings(
            user_id="user-1",
            session_id=session_id,
            chat_sessions=[
                {"id": chat, "name": f"Чат {number}"}
                for number, chat in enumerate(chats, start=1)
            ],
        )
    )


def make_view(mock_page, mock_api_client, **kwargs) -> ChatView:
    view = ChatView(mock_page, mock_api_client, **kwargs)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()
    mock_page.run_task.reset_mock()
    mock_api_client.reset_mock()
    return view


def confirming(answer: bool):
    """The answer "Изтрий завинаги" (True) or "Отказ" (False) to "Изтриване на чата"."""
    return choosing(DELETE_FOR_GOOD if answer else None)


def choosing(choice: str | None):
    return patch("views.chat.choice_dialog", new=AsyncMock(return_value=choice))


def dropdown_keys(view: ChatView) -> list[str]:
    return [option.key for option in view.session_dropdown.options]


def dropdown_names(view: ChatView) -> list[str]:
    return [option.text for option in view.session_dropdown.options]


# ------------------------------------------------------------- the button
def test_chat_has_a_delete_button_next_to_new_chat(mock_page, mock_api_client):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    buttons = view.top_row.controls[-1].controls
    assert buttons == [
        view.search_btn,
        view.archive_btn,
        view.delete_chat_btn,
        view.new_chat_btn,
    ]


def test_delete_button_is_disabled_while_an_answer_streams(mock_page, mock_api_client):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)

    view._set_streaming_ui(True)
    assert view.delete_chat_btn.disabled is True
    view._set_streaming_ui(False)
    assert view.delete_chat_btn.disabled is False


# -------------------------------------------------------------- deleting
@pytest.mark.asyncio
async def test_delete_keeps_the_chat_in_the_list_with_a_new_empty_session(
    mock_page, mock_api_client
):
    seed(CHAT_1)
    changes: list[str] = []
    view = make_view(mock_page, mock_api_client, on_session_changed=changes.append)

    with confirming(True) as dialog:
        await view.on_delete_chat_click(None)

    assert dialog.await_count == 1
    # The reader stays in "Чат 1" - the list and the name did not change ...
    new_id = view.session_id
    assert new_id not in (CHAT_1, CHAT_2)
    assert uuid.UUID(new_id)
    assert dropdown_keys(view) == [new_id, CHAT_2]
    assert dropdown_names(view) == ["Чат 1", "Чат 2"]
    assert view.session_dropdown.value == new_id
    assert changes == [new_id]
    # ... and there is no history to fetch for the new session.
    mock_page.run_task.assert_not_called()

    saved = load_settings()
    assert saved.session_id == new_id
    assert saved.chat_sessions == [
        {"id": new_id, "name": "Чат 1"},
        {"id": CHAT_2, "name": "Чат 2"},
    ]


@pytest.mark.asyncio
async def test_delete_clears_the_messages_on_the_screen(mock_page, mock_api_client):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    view.add_message("user", "здравей", notify=False)
    view.add_message("assistant", "здрасти", notify=False)
    assert len(view.chat_list.controls) == 2

    with confirming(True):
        await view.on_delete_chat_click(None)

    assert view.chat_list.controls == []


@pytest.mark.asyncio
async def test_the_next_message_goes_to_the_new_session(mock_page, mock_api_client):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    with confirming(True):
        await view.on_delete_chat_click(None)
    new_id = view.session_id

    async def stream(**_kwargs):
        yield TextChunk("здрасти")

    mock_api_client.stream_chat = MagicMock(
        side_effect=lambda **kwargs: stream(**kwargs)
    )
    view.input_field.value = "здравей"
    await view.send_message_click(None)

    # The old session id would bring the old conversation back into the prompt.
    assert mock_api_client.stream_chat.call_args.kwargs["session_id"] == new_id


@pytest.mark.asyncio
async def test_a_middle_chat_keeps_its_place(mock_page, mock_api_client):
    seed(CHAT_2, chats=(CHAT_1, CHAT_2, CHAT_3))
    view = make_view(mock_page, mock_api_client)

    with confirming(True):
        await view.on_delete_chat_click(None)

    new_id = view.session_id
    assert dropdown_keys(view) == [CHAT_1, new_id, CHAT_3]
    assert dropdown_names(view) == ["Чат 1", "Чат 2", "Чат 3"]


@pytest.mark.asyncio
async def test_deleting_the_only_chat_leaves_one_empty_chat_with_its_name(
    mock_page, mock_api_client
):
    seed(CHAT_1, chats=(CHAT_1,))
    view = make_view(mock_page, mock_api_client)

    with confirming(True):
        await view.on_delete_chat_click(None)

    assert view.session_id != CHAT_1
    saved = load_settings()
    assert saved.session_id == view.session_id
    assert saved.chat_sessions == [{"id": view.session_id, "name": "Чат 1"}]
    assert dropdown_keys(view) == [view.session_id]


@pytest.mark.asyncio
async def test_a_renamed_chat_keeps_its_name(mock_page, mock_api_client):
    save_settings(
        Settings(
            user_id="user-1",
            session_id=CHAT_1,
            chat_sessions=[{"id": CHAT_1, "name": "Пътуване до Рим"}],
        )
    )
    view = make_view(mock_page, mock_api_client)

    with confirming(True):
        await view.on_delete_chat_click(None)

    assert dropdown_names(view) == ["Пътуване до Рим"]


@pytest.mark.asyncio
async def test_the_old_conversation_is_deleted_on_the_backend(
    mock_page, mock_api_client
):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)

    with confirming(True):
        await view.on_delete_chat_click(None)

    mock_api_client.delete_session.assert_awaited_once_with(CHAT_1)
    # Nothing is archived: there is no history left to find.
    assert load_settings().archived_chats == []


@pytest.mark.asyncio
async def test_deleting_twice_deletes_both_old_sessions(mock_page, mock_api_client):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    with confirming(True):
        await view.on_delete_chat_click(None)
    second = view.session_id

    with confirming(True):
        await view.on_delete_chat_click(None)

    assert [c.args for c in mock_api_client.delete_session.await_args_list] == [
        (CHAT_1,),
        (second,),
    ]
    assert load_settings().archived_chats == []
    assert dropdown_names(view) == ["Чат 1", "Чат 2"]


@pytest.mark.asyncio
async def test_only_the_open_chat_is_deleted_and_nothing_else_is_called(
    mock_page, mock_api_client
):
    seed(CHAT_2)
    view = make_view(mock_page, mock_api_client)

    with confirming(True):
        await view.on_delete_chat_click(None)

    called = {name for name, _args, _kwargs in mock_api_client.method_calls}
    assert called <= {"delete_session"}
    mock_api_client.delete_session.assert_awaited_once_with(CHAT_2)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [APIError(500, "internal error"), httpx.ConnectError("backend is down")],
    ids=["backend error", "backend not reachable"],
)
async def test_a_failed_delete_on_the_backend_changes_nothing(
    mock_page, mock_api_client, failure
):
    seed(CHAT_1)
    before = load_settings()
    view = make_view(mock_page, mock_api_client)
    view.add_message("user", "здравей", notify=False)
    mock_api_client.delete_session.side_effect = failure

    with confirming(True), patch("views.chat.show_snackbar") as snackbar:
        await view.on_delete_chat_click(None)

    # The conversation still exists on the backend, so the chat must still show it.
    snackbar.assert_called_once()
    assert "не беше изтрит" in snackbar.call_args.args[1]
    assert view.session_id == CHAT_1
    assert dropdown_keys(view) == [CHAT_1, CHAT_2]
    assert len(view.chat_list.controls) == 1
    assert load_settings() == before


# ------------------------------------------------------------- the archive (P107)
@pytest.mark.asyncio
async def test_to_the_archive_archives_the_conversation_with_the_name_of_the_chat(
    mock_page, mock_api_client
):
    seed(CHAT_2)
    view = make_view(mock_page, mock_api_client)
    view.add_message("user", "здравей", notify=False)
    mock_api_client.archive_session = AsyncMock(
        return_value=ArchiveResult(archived=True, archive_id="archived:1", messages=2)
    )

    with choosing(TO_ARCHIVE), patch("views.chat.show_snackbar") as snackbar:
        await view.on_delete_chat_click(None)

    mock_api_client.archive_session.assert_awaited_once_with(CHAT_2, "Чат 2")
    called = {name for name, _args, _kwargs in mock_api_client.method_calls}
    assert called <= {"archive_session"}, "nothing is deleted"
    # The chat goes on empty, as after a delete.
    assert view.session_id not in (CHAT_1, CHAT_2)
    assert dropdown_names(view) == ["Чат 1", "Чат 2"]
    assert view.chat_list.controls == []
    assert load_settings().session_id == view.session_id
    assert "в архива" in snackbar.call_args.args[1]
    assert snackbar.call_args.kwargs["success"] is True


@pytest.mark.asyncio
async def test_an_empty_conversation_is_not_said_to_be_in_the_archive(
    mock_page, mock_api_client
):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    mock_api_client.archive_session = AsyncMock(
        return_value=ArchiveResult(archived=False, messages=0)
    )

    with choosing(TO_ARCHIVE), patch("views.chat.show_snackbar") as snackbar:
        await view.on_delete_chat_click(None)

    assert "в архива" not in snackbar.call_args.args[1]
    assert view.session_id != CHAT_1


@pytest.mark.asyncio
async def test_a_failed_archive_changes_nothing(mock_page, mock_api_client):
    seed(CHAT_1)
    before = load_settings()
    view = make_view(mock_page, mock_api_client)
    view.add_message("user", "здравей", notify=False)
    mock_api_client.archive_session = AsyncMock(side_effect=APIError(500, "boom"))

    with choosing(TO_ARCHIVE), patch("views.chat.show_snackbar") as snackbar:
        await view.on_delete_chat_click(None)

    assert "не беше изтрит" in snackbar.call_args.args[1]
    assert view.session_id == CHAT_1
    assert len(view.chat_list.controls) == 1
    assert load_settings() == before
    mock_api_client.delete_session.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_question_offers_the_archive_and_the_delete_for_good(
    mock_page, mock_api_client
):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)

    with choosing(None) as dialog:
        await view.on_delete_chat_click(None)

    choices = dialog.await_args.args[3]
    assert [(c.key, c.destructive) for c in choices] == [
        (DELETE_FOR_GOOD, True),
        (TO_ARCHIVE, False),
    ]
    assert "архива" in dialog.await_args.args[2]
    mock_api_client.archive_session.assert_not_awaited()
    mock_api_client.delete_session.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_chat_the_backend_no_longer_has_is_deleted_without_error(
    mock_page, mock_api_client
):
    # The backend answers 204 for a session it does not have (after a first attempt
    # whose settings were not saved, for example), so asking again just works.
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    mock_api_client.delete_session.return_value = None

    with confirming(True):
        await view.on_delete_chat_click(None)

    assert view.session_id != CHAT_1


@pytest.mark.asyncio
async def test_an_emptied_chat_stays_empty_on_the_next_start(
    mock_page, mock_api_client
):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    with confirming(True):
        await view.on_delete_chat_click(None)

    reopened = make_view(mock_page, mock_api_client)

    assert reopened.session_id == view.session_id
    assert dropdown_keys(reopened) == [view.session_id, CHAT_2]
    assert dropdown_names(reopened) == ["Чат 1", "Чат 2"]


# ----------------------------------------------------------- not deleting
@pytest.mark.asyncio
async def test_declining_the_dialog_changes_nothing(mock_page, mock_api_client):
    seed(CHAT_1)
    before = load_settings()
    view = make_view(mock_page, mock_api_client)
    view.add_message("user", "здравей", notify=False)

    with confirming(False):
        await view.on_delete_chat_click(None)

    assert view.session_id == CHAT_1
    assert dropdown_keys(view) == [CHAT_1, CHAT_2]
    assert len(view.chat_list.controls) == 1
    assert load_settings() == before
    mock_page.run_task.assert_not_called()


@pytest.mark.asyncio
async def test_a_chat_that_is_still_answering_is_not_deleted(
    mock_page, mock_api_client
):
    seed(CHAT_1)
    before = load_settings()
    view = make_view(mock_page, mock_api_client)
    view._is_streaming = True

    with confirming(True) as dialog, patch("views.chat.show_snackbar") as snackbar:
        await view.on_delete_chat_click(None)

    dialog.assert_not_awaited()
    snackbar.assert_called_once()
    assert view.session_id == CHAT_1
    assert load_settings() == before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("choice", "said"),
    [
        pytest.param(DELETE_FOR_GOOD, "Разговорът е изтрит", id="deleted"),
        pytest.param(TO_ARCHIVE, "Разговорът е в архива", id="archived"),
    ],
)
async def test_failed_save_empties_the_screen_under_the_old_session(
    mock_page, mock_api_client, choice, said
):
    # Ф7 г: the backend has done it and left the old id empty; the screen must not
    # keep the conversation that is gone, and the settings stay as they were.
    seed(CHAT_1)
    before = load_settings()
    view = make_view(mock_page, mock_api_client)
    view.add_message("user", "здравей", notify=False)
    mock_api_client.archive_session = AsyncMock(
        return_value=ArchiveResult(archived=True, archive_id="archived:1", messages=2)
    )

    with (
        choosing(choice),
        patch("views.chat.save_settings", return_value=False),
        patch("views.chat.show_snackbar") as snackbar,
    ):
        await view.on_delete_chat_click(None)

    snackbar.assert_called_once()
    text = snackbar.call_args.args[1]
    assert text.startswith(SETTINGS_NOT_SAVED_TEXT)
    assert said in text
    assert view.session_id == CHAT_1
    assert dropdown_keys(view) == [CHAT_1, CHAT_2]
    assert view.chat_list.controls == []
    assert view.empty_state.visible
    assert load_settings() == before


@pytest.mark.asyncio
async def test_failed_save_leaves_the_settings_in_memory_as_they_were(
    mock_page, mock_api_client
):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    before = view.settings.snapshot()

    with (
        confirming(True),
        patch("views.chat.save_settings", return_value=False),
        patch("views.chat.show_snackbar"),
    ):
        await view.on_delete_chat_click(None)

    # The restart of the chat was half done in the shared object; it is undone,
    # or the next save would write a chat the screen never switched to.
    assert view.settings == before
    assert view.settings.session_id == CHAT_1


# ------------------------------------------------------- the settings side
def test_restarting_a_chat_that_is_not_listed_changes_nothing():
    settings = Settings(
        session_id=CHAT_1, chat_sessions=[{"id": CHAT_1, "name": "Чат 1"}]
    )

    assert restart_chat_session(settings, CHAT_2) is None
    assert settings.chat_sessions == [{"id": CHAT_1, "name": "Чат 1"}]
    assert settings.session_id == CHAT_1
    assert settings.archived_chats == []


def test_restarting_a_chat_gives_it_a_new_id_and_archives_nothing():
    settings = Settings(
        session_id=CHAT_1,
        chat_sessions=[
            {"id": CHAT_1, "name": "Чат 1"},
            {"id": CHAT_2, "name": "Чат 2"},
        ],
    )

    new_id = restart_chat_session(settings, CHAT_1)

    assert new_id not in (CHAT_1, CHAT_2)
    assert settings.session_id == new_id
    assert settings.chat_sessions == [
        {"id": new_id, "name": "Чат 1"},
        {"id": CHAT_2, "name": "Чат 2"},
    ]
    assert settings.archived_chats == []


def test_entries_written_by_earlier_versions_are_left_alone():
    settings = Settings(
        session_id=CHAT_1,
        chat_sessions=[
            {"id": CHAT_1, "name": "Чат 1"},
            {"id": CHAT_2, "name": "Чат 2"},
        ],
        archived_chats=[{"id": CHAT_3, "name": "Стар чат"}],
    )

    restart_chat_session(settings, CHAT_1)

    assert settings.archived_chats == [{"id": CHAT_3, "name": "Стар чат"}]


def test_archived_chats_survive_saving(mock_page):
    save_settings(
        Settings(
            user_id="user-1",
            session_id=CHAT_1,
            chat_sessions=[{"id": CHAT_1, "name": "Чат 1"}],
            archived_chats=[{"id": CHAT_2, "name": "Чат 2"}],
        )
    )
    assert load_settings().archived_chats == [{"id": CHAT_2, "name": "Чат 2"}]


def test_a_settings_file_from_before_archiving_still_loads(isolated_settings):
    isolated_settings.write_text(
        json.dumps({"user_id": "user-1", "session_id": CHAT_1}), encoding="utf-8"
    )

    settings = load_settings()

    assert settings.archived_chats == []
    assert (settings.user_id, settings.session_id) == ("user-1", CHAT_1)


# ------------------------------------------- the user goes on while the backend works
def meanwhile(view, api, name: str, what) -> None:
    """``what`` happens while the backend is at the request ``name``."""
    result = getattr(api, name).return_value

    async def answer(*_args):
        await what()
        return result

    setattr(api, name, AsyncMock(side_effect=answer))


@pytest.mark.parametrize("saved", [True, False])
@pytest.mark.asyncio
async def test_a_chat_opened_during_the_deletion_stays_open(
    mock_page, mock_api_client, saved
):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    view._set_input("draft of the first")

    async def leave():
        view._activate_session(CHAT_2)
        view.settings.session_id = CHAT_2
        view.add_message("user", "here", notify=False)

    meanwhile(view, mock_api_client, "delete_session", leave)

    with confirming(True), patch("views.chat.save_settings", return_value=saved):
        await view.on_delete_chat_click(None)

    assert view.session_id == CHAT_2
    assert view.settings.session_id == CHAT_2
    assert len(view.chat_list.controls) == 1, "its messages stay on the screen"
    first = dropdown_keys(view)[0]
    assert (first == CHAT_1) is not saved
    assert view._drafts[first] == "draft of the first"
    if saved:
        assert view.session_dropdown.value == CHAT_2


@pytest.mark.asyncio
async def test_nothing_is_sent_into_a_conversation_that_is_being_deleted(
    mock_page, mock_api_client
):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)
    answer = view.add_message("assistant", "да или не?", notify=False)
    view._last_assistant_msg, view._last_assistant_row = answer, answer.row
    mock_api_client.stream_chat = MagicMock()
    mock_api_client.regenerate_chat = MagicMock()

    async def send():
        view._set_input("късно")
        await view.send_message_click(None)
        await view.send_answer(answer, "да")
        await view.regenerate_last()

    meanwhile(view, mock_api_client, "delete_session", send)

    with confirming(True):
        await view.on_delete_chat_click(None)

    mock_api_client.stream_chat.assert_not_called()
    mock_api_client.regenerate_chat.assert_not_called()
    assert view.input_field.value == "късно", "it waits in the field"
    assert view._emptying is None


@pytest.mark.asyncio
async def test_a_chat_opened_behind_the_question_is_not_deleted(
    mock_page, mock_api_client
):
    seed(CHAT_1)
    view = make_view(mock_page, mock_api_client)

    async def choose(*_args):
        view._activate_session(CHAT_2)
        return DELETE_FOR_GOOD

    with patch("views.chat.choice_dialog", new=choose):
        await view.on_delete_chat_click(None)

    mock_api_client.delete_session.assert_not_awaited()
