"""The project of code of a conversation: the folder, the chip, reading it again before a message."""

from __future__ import annotations

import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from api.errors import APIError
from api.models import CodeProject
from api.stream import TextChunk
from state.settings import Settings, load_settings, save_settings
from views.chat import ChatView
from views.chat_project import PROJECT_LABEL
from views.code_folder import NO_CODE_TEXT, TOO_LARGE_TEXT, read_folder

CHAT_1 = "11111111-1111-1111-1111-111111111111"
CHAT_2 = "22222222-2222-2222-2222-222222222222"


def make_view(mock_page, mock_api_client) -> ChatView:
    chats = [{"id": CHAT_1, "name": "Чат 1"}, {"id": CHAT_2, "name": "Чат 2"}]
    save_settings(Settings(user_id="user-1", session_id=CHAT_1, chat_sessions=chats))
    view = ChatView(mock_page, mock_api_client)
    view.update = MagicMock()
    view.scroll_to_bottom = MagicMock()

    async def put(_session, payload):
        return CodeProject(
            name=payload["name"],
            folder=payload["folder"],
            digest=payload["digest"],
            files=len(payload["files"]),
            lines=7,
        )

    mock_api_client.put_session_project = AsyncMock(side_effect=put)
    mock_api_client.delete_session_project = AsyncMock()
    return view


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "Бот"
    root.mkdir()
    (root / "app.py").write_text('SECONDS = 60\nAPI_KEY = "hunter2"\n', "utf-8")
    (root / "test_app.py").write_text("", "utf-8")
    return root


@pytest.fixture(autouse=True)
def chosen(monkeypatch) -> AsyncMock:
    """The window of ``views.project_preview``: "Закачи", with nothing touched in it."""

    async def as_it_was(_page, _read, skipped):
        return frozenset(skipped)

    choose = AsyncMock(side_effect=as_it_was)
    monkeypatch.setattr("views.chat_project.choose_files", choose)
    return choose


def snackbars():
    return patch("views.chat_project.show_snackbar")


def chip_text(view: ChatView) -> str | None:
    if not view.project_row.visible:
        return None
    return view.project_row.controls[0].label.value


def attached(folder, **changes) -> CodeProject:
    digest = read_folder(str(folder)).digest
    return CodeProject(
        **{"name": "Бот", "folder": str(folder), "digest": digest, "files": 1} | changes
    )


@pytest.mark.asyncio
async def test_a_chosen_folder_is_read_and_attached(mock_page, mock_api_client, folder):
    view = make_view(mock_page, mock_api_client)
    item = next(i for i in view.mode_menu.items if i.content == PROJECT_LABEL)
    view.file_picker.get_directory_path = AsyncMock(return_value=str(folder))

    with snackbars() as snack:
        await item.on_click(None)

    session_id, payload = mock_api_client.put_session_project.await_args.args
    assert session_id == CHAT_1
    assert "hunter2" not in repr(payload)
    assert chip_text(view) == "🗂 Бот · 1 файл"
    told = snack.call_args.args[1]
    assert "Закачих „Бот“: 1 файл, 7 реда" in told
    assert "Настрана останаха 1 файл" in told
    assert "Скрих 1 стойности" in told
    assert view._is_unused() is False


@pytest.mark.asyncio
async def test_no_folder_chosen_changes_nothing(mock_page, mock_api_client):
    view = make_view(mock_page, mock_api_client)
    view.file_picker.get_directory_path = AsyncMock(return_value=None)
    await view.on_project_click()
    mock_api_client.put_session_project.assert_not_awaited()

    view.file_picker.get_directory_path = AsyncMock(side_effect=RuntimeError("no"))
    with snackbars() as snack:
        await view.on_project_click()
    assert "не се отвори" in snack.call_args.args[1]


@pytest.mark.asyncio
async def test_a_project_that_is_not_taken_says_why(
    mock_page, mock_api_client, folder, tmp_path
):
    view = make_view(mock_page, mock_api_client)
    (tmp_path / "празна").mkdir()
    refused = [
        (tmp_path / "празна", None, NO_CODE_TEXT),
        (folder, APIError(413, "too large"), TOO_LARGE_TEXT),
        (folder, APIError(404, "404 page not found"), "рестартирай го"),
        (folder, PermissionError(13, "no"), "не може да се прочете"),
        (folder, APIError(500, "грешка"), "HTTP 500"),
    ]
    for where, error, words in refused:
        mock_api_client.put_session_project = AsyncMock(side_effect=error)
        with snackbars() as snack:
            await view.attach_project(CHAT_1, str(where))
        assert "не беше закачен" in snack.call_args.args[1]
        assert words in snack.call_args.args[1]
        assert chip_text(view) is None


@pytest.mark.asyncio
async def test_a_folder_read_for_the_chat_that_was_left_shows_no_chip(
    mock_page, mock_api_client, folder
):
    view = make_view(mock_page, mock_api_client)
    view.session_id = CHAT_2
    with snackbars():
        await view.attach_project(CHAT_1, str(folder))
    assert mock_api_client.put_session_project.await_args.args[0] == CHAT_1
    assert chip_text(view) is None


@pytest.mark.asyncio
async def test_the_project_of_the_open_chat_is_shown(
    mock_page, mock_api_client, folder
):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.get_session_project = AsyncMock(return_value=attached(folder))
    await view.load_project()
    assert chip_text(view) == "🗂 Бот · 1 файл"

    mock_api_client.get_session_project = AsyncMock(side_effect=APIError(404, "no"))
    await view.load_project()
    assert chip_text(view) == "🗂 Бот · 1 файл", "a failure changes nothing"

    view._activate_session(CHAT_2)
    assert chip_text(view) is None

    async def switched(_session):
        view.session_id = CHAT_1
        return attached(folder)

    mock_api_client.get_session_project = AsyncMock(side_effect=switched)
    await view.load_project()
    assert chip_text(view) is None, "the answer was for the chat that was left"


@pytest.mark.asyncio
async def test_the_cross_takes_the_project_away(mock_page, mock_api_client, folder):
    view = make_view(mock_page, mock_api_client)
    view.code_project = attached(folder)
    view._render_project()
    mock_api_client.delete_session_project = AsyncMock(side_effect=APIError(500, "не"))
    with snackbars() as snack:
        await view.on_project_remove()
    assert "не беше махнат" in snack.call_args.args[1]
    assert chip_text(view) is not None

    mock_api_client.delete_session_project = AsyncMock()
    with snackbars():
        await view.on_project_remove()
    mock_api_client.delete_session_project.assert_awaited_once_with(CHAT_1)
    assert chip_text(view) is None


@pytest.mark.asyncio
async def test_changed_code_is_given_again_before_the_message(
    mock_page, mock_api_client, folder
):
    view = make_view(mock_page, mock_api_client)
    order = []
    put = mock_api_client.put_session_project.side_effect

    async def putting(session_id, payload):
        order.append("project")
        return await put(session_id, payload)

    async def answer(**_kwargs):
        order.append("message")
        yield TextChunk("Ето.")

    mock_api_client.put_session_project = AsyncMock(side_effect=putting)
    mock_api_client.stream_chat = MagicMock(side_effect=answer)

    async def ask() -> list[str]:
        order.clear()
        view.input_field.value = "къде е?"
        await view.send_message_click(None)
        return list(order)

    assert await ask() == ["message"], "no project"
    view.code_project = attached(folder)
    assert await ask() == ["message"], "the same as the backend has"
    (folder / "app.py").write_text("SECONDS = 6000\n", "utf-8")
    assert await ask() == ["project", "message"]
    assert await ask() == ["message"], "nothing has changed since"
    os.utime(folder / "app.py", (1, 1))
    assert await ask() == ["message"], "only its time has changed"


@pytest.mark.asyncio
async def test_a_folder_that_is_gone_does_not_stop_the_message(
    mock_page, mock_api_client, tmp_path
):
    view = make_view(mock_page, mock_api_client)
    view.code_project = CodeProject(name="Бот", folder=str(tmp_path / "gone"))

    async def answer(**_kwargs):
        yield TextChunk("Ето.")

    mock_api_client.stream_chat = MagicMock(side_effect=answer)
    with snackbars() as snack:
        for _ in range(2):
            view.input_field.value = "къде е?"
            await view.send_message_click(None)
    assert mock_api_client.stream_chat.call_count == 2
    snack.assert_called_once()
    assert "по кода, който е прочела преди" in snack.call_args.args[1]


@pytest.mark.asyncio
async def test_each_chat_gets_the_changed_code_of_the_same_folder(
    mock_page, mock_api_client, folder
):
    view = make_view(mock_page, mock_api_client)
    given = []
    put = mock_api_client.put_session_project.side_effect

    async def putting(session_id, payload):
        given.append(session_id)
        return await put(session_id, payload)

    async def answer(**_kwargs):
        yield TextChunk("Ето.")

    mock_api_client.put_session_project = AsyncMock(side_effect=putting)
    mock_api_client.stream_chat = MagicMock(side_effect=answer)
    before = attached(folder)
    (folder / "app.py").write_text("SECONDS = 6000\n", "utf-8")

    for chat in (CHAT_1, CHAT_2):
        view.session_id = chat
        view.code_project = before
        view.input_field.value = "къде е?"
        await view.send_message_click(None)

    assert given == [CHAT_1, CHAT_2]


async def stop_while_the_code_is_read(view, monkeypatch, stop) -> None:
    """Send a message and call ``stop`` before the folder has been looked at."""
    reading, go_on = asyncio.Event(), asyncio.Event()

    async def read_again(_session_id):
        reading.set()
        await go_on.wait()

    monkeypatch.setattr(view, "_read_project_again", read_again)
    view.input_field.value = "къде е?"
    sending = asyncio.ensure_future(view.send_message_click(None))
    await reading.wait()
    await stop()
    go_on.set()
    await sending


@pytest.mark.asyncio
async def test_stop_while_the_code_is_read_sends_nothing(
    mock_page, mock_api_client, monkeypatch
):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.stream_chat = MagicMock()

    await stop_while_the_code_is_read(
        view, monkeypatch, lambda: view.stop_generation_click(None)
    )

    mock_api_client.stream_chat.assert_not_called()
    assert view._is_streaming is False
    last = view._last_assistant_msg
    assert last.stopped_note.visible is True
    assert last.failed_turn.text == "къде е?", "Опитай отново sends it"


@pytest.mark.asyncio
async def test_a_message_that_was_not_sent_waits_in_the_chat_that_was_left(
    mock_page, mock_api_client, monkeypatch
):
    view = make_view(mock_page, mock_api_client)
    mock_api_client.stream_chat = MagicMock()

    async def leave():
        view.input_field.value = "и още нещо"
        view._activate_session(CHAT_2)

    await stop_while_the_code_is_read(view, monkeypatch, leave)

    mock_api_client.stream_chat.assert_not_called()
    assert view._drafts[CHAT_1] == "къде е?\n\nи още нещо"
    assert not view.input_field.value


# --------------------------------------------------- the window before it is sent
@pytest.fixture
def two_files(folder):
    (folder / "keys.py").write_text("PIN = 1234\n", "utf-8")
    return folder


def sent_paths(mock_api_client) -> list[str]:
    payload = mock_api_client.put_session_project.await_args.args[1]
    return [file["path"] for file in payload["files"]]


@pytest.mark.asyncio
async def test_a_no_in_the_window_sends_nothing(
    mock_page, mock_api_client, folder, chosen
):
    view = make_view(mock_page, mock_api_client)
    chosen.side_effect = None
    chosen.return_value = None

    with snackbars() as snack:
        await view.attach_project(CHAT_1, str(folder))

    mock_api_client.put_session_project.assert_not_awaited()
    snack.assert_not_called()
    assert view.settings.project_skips == {}


@pytest.mark.asyncio
async def test_a_file_that_is_taken_out_never_goes(
    mock_page, mock_api_client, two_files, chosen
):
    view = make_view(mock_page, mock_api_client)

    async def answer(**_kwargs):
        yield TextChunk("Ето.")

    mock_api_client.stream_chat = MagicMock(side_effect=answer)
    chosen.side_effect = None
    chosen.return_value = frozenset({"keys.py"})

    with snackbars() as snack:
        await view.attach_project(CHAT_1, str(two_files))

    assert sent_paths(mock_api_client) == ["app.py"]
    assert mock_api_client.put_session_project.await_args.args[1]["left_out"] == 2
    told = snack.call_args.args[1]
    assert "Без 1 файл, които махна" in told
    assert "Настрана останаха 1 файл (тестове" in told
    assert load_settings().project_skips == {str(two_files): ["keys.py"]}

    # Nor before a message, when the folder has changed - after a restart too.
    (two_files / "app.py").write_text("SECONDS = 1\n", "utf-8")
    (two_files / "keys.py").write_text("PIN = 5678\n", "utf-8")
    later = ChatView(mock_page, mock_api_client)
    later.update = later.scroll_to_bottom = MagicMock()
    later.code_project = view.code_project
    later.input_field.value = "къде е?"
    await later.send_message_click(None)

    assert mock_api_client.put_session_project.await_count == 2
    assert sent_paths(mock_api_client) == ["app.py"]


@pytest.mark.asyncio
async def test_what_was_taken_out_comes_without_a_tick_the_next_time(
    mock_page, mock_api_client, two_files, chosen
):
    view = make_view(mock_page, mock_api_client)
    skips = {str(two_files): ["gone.py", "keys.py"], "C:/друга": ["x.py"]}
    view.settings.project_skips = skips
    before = attached(two_files)
    view._project_stamps = {(CHAT_2, str(two_files)): "s", (CHAT_2, "C:/друга"): "s"}

    with snackbars():
        await view.attach_project(CHAT_1, str(two_files))
    assert chosen.await_args.args[2] == {"gone.py", "keys.py"}
    assert view.settings.project_skips == skips
    assert (CHAT_2, str(two_files)) in view._project_stamps

    # It gets its tick back; what is not in the folder now stays on the list.
    chosen.side_effect = None
    chosen.return_value = frozenset()
    with snackbars():
        await view.attach_project(CHAT_1, str(two_files))
    assert sent_paths(mock_api_client) == ["app.py", "keys.py"]
    assert view.settings.project_skips[str(two_files)] == ["gone.py"]
    assert view.code_project.digest == before.digest
    # The other chat with the folder looks at it again.
    assert (CHAT_2, str(two_files)) not in view._project_stamps
    assert (CHAT_2, "C:/друга") in view._project_stamps


@pytest.mark.asyncio
async def test_nothing_goes_when_the_choice_could_not_be_saved(
    mock_page, mock_api_client, two_files, chosen
):
    view = make_view(mock_page, mock_api_client)
    chosen.side_effect = None
    chosen.return_value = frozenset({"keys.py"})

    with snackbars() as snack, patch("views.chat_project.save_settings", lambda _s: 0):
        await view.attach_project(CHAT_1, str(two_files))

    mock_api_client.put_session_project.assert_not_awaited()
    assert "не беше закачен" in snack.call_args.args[1]
    assert view.settings.project_skips == {}


@pytest.mark.asyncio
async def test_what_was_shown_is_what_goes(
    mock_page, mock_api_client, two_files, chosen
):
    view = make_view(mock_page, mock_api_client)

    async def slowly(_page, _read, _skipped):
        (two_files / "app.py").write_text('NOT_SHOWN = "x"\n', "utf-8")
        return frozenset()

    chosen.side_effect = slowly
    with snackbars():
        await view.attach_project(CHAT_1, str(two_files))

    payload = mock_api_client.put_session_project.await_args.args[1]
    assert "NOT_SHOWN" not in repr(payload)
