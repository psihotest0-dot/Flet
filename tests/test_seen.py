"""What was seen of the conversations is kept between the runs (``state.seen``)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from state import settings as settings_module
from state.seen import Seen, load_seen, save_seen, seen_file

AT = datetime(2026, 12, 22, 9, 30, 15, 123456, tzinfo=UTC)


def test_it_lies_beside_the_settings():
    assert seen_file().parent == settings_module.SETTINGS_FILE.parent
    assert seen_file().name == "seen.json"


def test_what_is_saved_is_read_back_to_the_microsecond():
    assert save_seen(Seen(until=AT, unread={"s-1": 2}))

    assert load_seen() == Seen(until=AT, unread={"s-1": 2})


def test_without_a_file_nothing_was_seen(caplog):
    assert load_seen() == Seen()
    assert caplog.records == [], "the first start is no trouble"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        "[]",
        '{"until": "2026-12-22T09:30:00"}',
        '{"unread": {"secret-chat": 0}}',
        '{"unread": {"secret-chat": "many"}}',
    ],
    ids=["empty", "broken", "a-list", "no-time-zone", "zero", "not-a-number"],
)
def test_a_file_that_cannot_be_read_is_the_same_as_none(text, caplog):
    seen_file().write_text(text, encoding="utf-8")

    assert load_seen() == Seen()
    assert len(caplog.records) == 1
    assert "secret-chat" not in caplog.text


def test_a_failed_save_says_so():
    seen_file().mkdir()

    assert save_seen(Seen(until=AT)) is False
