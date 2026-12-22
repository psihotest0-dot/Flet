"""The line over the input while a document or a bill is read by the backend."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

import views.chat_reading as reading_module
from tests.test_chat_modes import make_view, seed


@pytest.fixture
def view(mock_page, mock_api_client):
    seed()
    view = make_view(mock_page, mock_api_client)
    view.load_history = AsyncMock()
    return view


def test_the_line_is_there_for_the_length_of_the_block(view, mock_page):
    mock_page.run_task.reset_mock()
    assert view.reading_bar.visible is False

    with view._reading(view.session_id, "Чета „a“…"):
        assert view.reading_bar.visible is True
        assert view.reading_text.value == "Чета „a“…"
        with view._reading(view.session_id, "Чета „b“…"):
            assert view.reading_text.value == "Чета „a“…\nЧета „b“…"
        assert view.reading_text.value == "Чета „a“…"

    assert view.reading_bar.visible is False
    # One clock for all of them, stopped with the last.
    mock_page.run_task.assert_called_once_with(view._tick_readings)
    mock_page.run_task.return_value.cancel.assert_called_once()


def test_the_line_goes_away_after_a_failure_too(view):
    with pytest.raises(OSError), view._reading(view.session_id, "Чета…"):
        raise OSError("gone")
    assert view.reading_bar.visible is False


@pytest.mark.asyncio
async def test_the_seconds_are_counted(view, monkeypatch):
    monkeypatch.setattr(reading_module, "TICK", 0.01)
    with view._reading(view.session_id, "Чета…"):
        ticking = asyncio.create_task(view._tick_readings())
        view._readings[0].started -= 75
        await asyncio.sleep(0.05)
        assert view.reading_text.value == "Чета… 75 s"
        ticking.cancel()


def test_the_line_is_seen_only_in_the_chat_of_the_file(view):
    mine = view.session_id
    with view._reading(mine, "Чета…"):
        view.session_id = "another"
        view._reset_conversation()
        assert view.reading_bar.visible is False

        view.session_id = mine
        view._reset_conversation()
        assert view.reading_bar.visible is True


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
        assert view.reading_text.value == "Чета сметката „ток.pdf“…"
        view.session_id = "another"
        return "Прочетох сметката"

    mock_api_client.upload_bill = AsyncMock(side_effect=upload)
    with patch("views.chat_bills.show_notice") as notice:
        await view.send_bill(Path("ток.pdf"), "ток.pdf")

    view.load_history.assert_not_awaited()
    text = notice.call_args.args[1]
    assert "ток.pdf" in text and name in text


def test_closing_the_window_stops_the_clock(view, mock_page):
    with view._reading(view.session_id, "Чета…"):
        view.will_unmount()
        assert view._reading_tick is None
