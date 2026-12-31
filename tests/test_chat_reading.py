"""The line over the input while a document or a bill is read by the backend."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import views.chat_reading as reading_module
from api.models import ChatAttachment
from tests.test_chat_modes import make_view, seed
from views.chat_reading import ReadingCancelled


@pytest.fixture
def view(mock_page, mock_api_client):
    seed()
    view = make_view(mock_page, mock_api_client)
    view.load_history = AsyncMock()
    view.load_attachments = AsyncMock()
    return view


class Backend:
    """Files the backend goes on reading until ``finish`` (or for ever)."""

    def __init__(self):
        self.asked = asyncio.Event()
        self.done = asyncio.Event()
        self.dropped: list[str] = []

    async def read(self, *args):
        self.asked.set()
        try:
            await self.done.wait()
        except asyncio.CancelledError:
            self.dropped.append(args[-1] if args else "")
            raise
        return "прочетено"


def lines(view) -> list[str]:
    assert view.reading_bar.visible is bool(view.reading_rows.controls)
    return [row.controls[0].value for row in view.reading_rows.controls]


async def start(view, text: str, work) -> asyncio.Task:
    task = asyncio.create_task(view._read_file(view.session_id, text, work))
    # One turn of the loop for the line, one for the request to begin.
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    return task


@pytest.mark.asyncio
async def test_the_line_is_there_while_the_file_is_read(view, mock_page):
    mock_page.run_task.reset_mock()
    assert lines(view) == []
    first, second = Backend(), Backend()

    a = await start(view, "Чета „a“…", first.read())
    b = await start(view, "Чета „b“…", second.read())
    assert lines(view) == ["Чета „a“…", "Чета „b“…"]

    second.done.set()
    assert await b == "прочетено"
    assert lines(view) == ["Чета „a“…"]
    first.done.set()
    await a
    assert lines(view) == []
    # One clock for all of them, stopped with the last.
    mock_page.run_task.assert_called_once_with(view._tick_readings)
    mock_page.run_task.return_value.cancel.assert_called_once()


@pytest.mark.asyncio
async def test_the_line_goes_away_after_a_failure_too(view):
    async def gone():
        raise OSError("gone")

    with pytest.raises(OSError):
        await view._read_file(view.session_id, "Чета…", gone())
    assert lines(view) == []


@pytest.mark.asyncio
async def test_the_seconds_are_counted(view, monkeypatch):
    monkeypatch.setattr(reading_module, "TICK", 0.01)
    backend = Backend()
    task = await start(view, "Чета…", backend.read())
    row = view.reading_rows.controls[0]
    ticking = asyncio.create_task(view._tick_readings())
    view._readings[0].started -= 75
    await asyncio.sleep(0.05)

    assert lines(view) == ["Чета… 75 s"]
    assert view.reading_rows.controls[0] is row, "the button is not made anew"
    ticking.cancel()
    backend.done.set()
    await task


@pytest.mark.asyncio
async def test_the_line_is_seen_only_in_the_chat_of_the_file(view):
    mine, backend = view.session_id, Backend()
    task = await start(view, "Чета…", backend.read())

    view.session_id = "another"
    view._reset_conversation()
    assert lines(view) == []

    view.session_id = mine
    view._reset_conversation()
    assert lines(view) == ["Чета…"]
    backend.done.set()
    await task


# ==================================================================== "Откажи"
@pytest.mark.asyncio
async def test_the_button_drops_the_request(view):
    backend = Backend()
    task = await start(view, "Чета…", backend.read("a.pdf"))

    view.reading_rows.controls[0].controls[1].on_click(None)

    with pytest.raises(ReadingCancelled):
        await task
    assert backend.dropped == ["a.pdf"]
    assert lines(view) == []


@pytest.mark.asyncio
async def test_a_handler_that_is_cancelled_itself_is_not_the_button(view):
    backend = Backend()
    task = await start(view, "Чета…", backend.read("a.pdf"))

    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert backend.dropped == ["a.pdf"], "the request goes with it"
    assert lines(view) == []


@pytest.mark.asyncio
async def test_a_cancelled_bill_is_said_and_is_no_error(view, mock_api_client, caplog):
    backend = Backend()
    mock_api_client.upload_bill = MagicMock(side_effect=backend.read)

    with (
        patch("views.chat_bills.show_notice") as notice,
        patch("views.chat_bills.show_snackbar") as snackbar,
        caplog.at_level("INFO"),
    ):
        task = asyncio.create_task(view.send_bill(Path("ток.pdf"), "ток.pdf"))
        async with asyncio.timeout(5):
            await backend.asked.wait()
        view._readings[0].cancel()
        await task

    assert notice.call_args.args[1] == "Четенето на „ток.pdf“ е спряно."
    snackbar.assert_not_called()
    view.load_history.assert_not_awaited()
    assert [r.levelname for r in caplog.records] == ["INFO"]
    assert "ток" not in caplog.text, "the name of a file is the user's own text"


@pytest.mark.asyncio
async def test_cancelling_one_document_leaves_the_rest_of_the_choice_too(
    view, mock_api_client, tmp_path
):
    files = []
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        (tmp_path / name).write_bytes(b"%PDF-1.4")
        files.append(MagicMock(path=str(tmp_path / name)))
        files[-1].name = name
    backend = Backend()

    async def upload(_session_id, _path, name):
        if name == "a.pdf":
            return ChatAttachment(id="d1", name=name)
        return await backend.read(name)

    mock_api_client.upload_attachment_document = MagicMock(side_effect=upload)
    with (
        patch("views.chat_attachments.show_notice") as notice,
        patch("views.chat_attachments.show_snackbar") as snackbar,
    ):
        task = asyncio.create_task(view.attach_files(files))
        async with asyncio.timeout(5):
            await backend.asked.wait()
        assert lines(view) == ["Чета текста на „b.pdf“ (2 от 3)…"]
        view._readings[0].cancel()
        await task

    assert mock_api_client.upload_attachment_document.call_count == 2
    snackbar.assert_called_once()
    assert snackbar.call_args.args[1] == "Прикачено към разговора: a.pdf"
    assert notice.call_args.args[1] == (
        "Четенето е спряно. Не са прикачени: b.pdf, c.pdf"
    )
    view.load_attachments.assert_awaited_once()


# ============================================================= after the reading
@pytest.mark.asyncio
async def test_a_bill_read_after_another_chat_was_opened_says_where_it_is(
    view, mock_api_client
):
    name = next(
        chat["name"]
        for chat in view.settings.chat_sessions
        if chat["id"] == view.session_id
    )

    async def upload(*_args):
        assert lines(view) == ["Чета сметката „ток.pdf“…"]
        view.session_id = "another"
        return "Прочетох сметката"

    mock_api_client.upload_bill = AsyncMock(side_effect=upload)
    with patch("views.chat_bills.show_notice") as notice:
        await view.send_bill(Path("ток.pdf"), "ток.pdf")

    view.load_history.assert_not_awaited()
    text = notice.call_args.args[1]
    assert "ток.pdf" in text and name in text


@pytest.mark.asyncio
async def test_closing_the_window_stops_the_clock(view, mock_page):
    backend = Backend()
    task = await start(view, "Чета…", backend.read())

    view.will_unmount()

    assert view._reading_tick is None
    backend.done.set()
    await task
