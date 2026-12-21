"""Searching in the text of the conversations (``views.conversation_search``)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from api.models import Message
from views.conversation_search import (
    MAX_PAGES,
    PAGE_SIZE,
    SNIPPET_CHARS,
    Conversation,
    SearchedMessage,
    find_messages,
    is_query,
    marked,
    plain_text,
    read_conversation,
    snippet,
)

START = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def conversation(*texts: str, name: str = "Чат 1", day: int = 0) -> Conversation:
    return Conversation(
        name,
        name,
        False,
        tuple(
            SearchedMessage(i % 2 == 0, text, START + timedelta(days=day, minutes=i))
            for i, text in enumerate(texts)
        ),
    )


def found_texts(query: str, *conversations: Conversation) -> list[str]:
    return [f.message.text for f in find_messages(list(conversations), query)]


def hits(pieces: list[tuple[str, bool]]) -> list[str]:
    return [text for text, hit in pieces if hit]


# ------------------------------------------------------------------ what is found
@pytest.mark.parametrize(
    "query", ["сметка", "СМЕТКА", "смет", "  сметка  ", "ток сметка", "`сметка`"]
)
def test_a_word_is_found_in_any_case_and_order(query):
    talk = conversation("Сметката за ток дойде.", "Чудесно!")

    assert found_texts(query, talk) == ["Сметката за ток дойде."]


@pytest.mark.parametrize("query", ["", " ", "с", "**", "вода", "сметка вода", ".*"])
def test_what_is_not_there_is_not_found(query):
    assert found_texts(query, conversation("Сметката за ток дойде.")) == []


def test_the_newest_come_first_whatever_conversation_they_are_in():
    old = conversation("ток едно", "ток две", day=0)
    new = conversation("ток три", name="Чат 2", day=1)

    assert found_texts("ток", old, new) == ["ток три", "ток две", "ток едно"]


def test_a_message_without_a_time_is_last():
    timeless = Conversation("s", "s", True, (SearchedMessage(True, "ток", None),))

    found = find_messages([timeless, conversation("ток", day=-900)], "ток")

    assert [f.message.when is None for f in found] == [False, True]


def test_two_letters_are_enough_to_look_for():
    assert is_query("ДДС") and is_query("ок") and is_query("а б")
    assert not is_query("а") and not is_query("`а`") and not is_query("")


def test_the_signs_of_markdown_do_not_hide_a_word():
    assert plain_text(" **Ток**: `user_id` ") == "Ток: user_id"


# ------------------------------------------------------------- the piece that is shown
def test_words_that_stand_together_are_marked_together():
    text = "Ток има. Сметка за\nток няма."

    assert hits(marked(text, "сметка за ток")) == ["Сметка за\nток"]
    assert hits(marked(text, "ток сметка")) == ["Ток", "Сметка", "ток"]
    assert "".join(piece for piece, _ in marked(text, "ток")) == text


def test_the_longer_of_two_words_is_marked_whole():
    assert hits(marked("токът и ток", "ток токът")) == ["токът", "ток"]


def test_a_short_message_is_shown_whole_on_one_line():
    assert snippet("едно\n\nдве  три", "две") == [
        ("едно ", False),
        ("две", True),
        (" три", False),
    ]


def test_a_long_message_is_shown_around_the_first_place():
    text = "начало " * 100 + "търсеното " + "край " * 100

    pieces = snippet(text, "търсеното")
    line = "".join(piece for piece, _ in pieces)

    assert hits(pieces) == ["търсеното"]
    assert line.startswith("… начало ") and line.endswith(" …")
    assert len(line) <= SNIPPET_CHARS + 4


def test_a_place_inside_one_endless_word_is_still_shown():
    assert hits(snippet("a" * 500 + "търсеното" + "b" * 500, "търсеното")) == [
        "търсеното"
    ]


# --------------------------------------------------------------- reading them
class Pages:
    """A backend with one long conversation; counts what it was asked."""

    def __init__(self, count: int):
        self.messages = [
            Message(id=str(n), role="user", content=f"съобщение {n}", created_at=START)
            for n in range(count)
        ]
        self.asked: list[str | None] = []

    async def get_messages(self, session_id, limit=None, before=None):
        self.asked.append(before)
        end = len(self.messages) if before is None else int(before)
        return self.messages[max(0, end - limit) : end]


@pytest.mark.parametrize(
    ("count", "requests"),
    [(0, 1), (3, 1), (PAGE_SIZE, 2), (PAGE_SIZE + 1, 2), (3 * PAGE_SIZE - 1, 3)],
)
@pytest.mark.asyncio
async def test_a_conversation_is_read_back_to_its_start(count, requests):
    backend = Pages(count)

    read = await read_conversation(backend, "s1", "Чат 1", False)

    assert [m.text for m in read.messages] == [f"съобщение {n}" for n in range(count)]
    assert len(backend.asked) == requests
    assert read.cut is False


@pytest.mark.asyncio
async def test_an_endless_conversation_is_cut_and_says_so():
    backend = Pages(PAGE_SIZE * MAX_PAGES + 5)

    read = await read_conversation(backend, "s1", "Чат 1", False)

    assert len(backend.asked) == MAX_PAGES
    assert len(read.messages) == PAGE_SIZE * MAX_PAGES
    assert read.messages[-1].text == f"съобщение {PAGE_SIZE * MAX_PAGES + 4}"
    assert read.cut is True


@pytest.mark.asyncio
async def test_only_what_was_said_is_searched():
    backend = Pages(0)
    backend.messages = [
        Message(role="user", content="въпрос"),
        Message(role="system", content="указание"),
        Message(role="assistant", content="  "),
        Message(role="assistant", content=None),
        Message(role="assistant", content="**отговор**"),
    ]

    read = await read_conversation(backend, "s1", "Чат 1", False)

    assert [(m.by_user, m.text) for m in read.messages] == [
        (True, "въпрос"),
        (False, "отговор"),
    ]


@pytest.mark.asyncio
async def test_messages_without_ids_are_read_once():
    backend = Pages(PAGE_SIZE)
    for message in backend.messages:
        message.id = None

    read = await read_conversation(backend, "s1", "Чат 1", False)

    assert len(backend.asked) == 1
    assert len(read.messages) == PAGE_SIZE
