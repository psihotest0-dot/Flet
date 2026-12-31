"""The paperclip on a document (P117, 2026-12-06): a PDF, a DOCX, an EPUB is sent for its text."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft
import httpx
import pytest
import respx

from api.client import APIClient
from api.errors import APIError, FileTooLargeError
from api.limits import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS_TOTAL_BYTES,
    MAX_DOCUMENT_BYTES,
)
from api.models import ChatAttachment
from views.attachments import (
    DOCUMENT_NO_TEXT,
    DOCUMENT_PASSWORD_TEXT,
    DOCUMENT_PICTURE_TOO_BIG_TEXT,
    DOCUMENT_SLOW_TEXT,
    DOCUMENT_TEXT_TOO_BIG_TEXT,
    DOCUMENT_TOO_BIG_TEXT,
    DOCUMENT_UNREADABLE_TEXT,
    FILE_TOO_BIG_TEXT,
    TOO_MANY_FILES_TEXT,
    is_document,
)
from views.chat import ChatView
from views.chat_attachments import ChatAttachmentsMixin

BASE_URL = "http://localhost:8080"
USER_ID = "123e4567-e89b-12d3-a456-426614174000"
ANSWER = {
    "id": "d1",
    "name": "доклад.pdf",
    "bytes": 52000,
    "lines": 900,
    "tokens": 17000,
    "version": 1,
    "created_at": "2026-12-06T10:00:00Z",
    "updated_at": "2026-12-06T10:00:00Z",
    "created": True,
    "replaced": False,
    "unchanged": False,
}


def attachment(name: str) -> ChatAttachment:
    return ChatAttachment(id="d1", name=name, bytes=10, lines=1, tokens=3, version=1)


def picked(tmp_path, name, data: bytes):
    path = tmp_path / name
    path.write_bytes(data)
    return ft.FilePickerFile(id=0, name=name, size=len(data), path=str(path))


@pytest.fixture
def view(mock_page, mock_api_client):
    mock_api_client.list_attachments = AsyncMock(return_value=[])
    mock_api_client.upload_attachment = AsyncMock(
        side_effect=lambda session, name, text: attachment(name)
    )
    mock_api_client.upload_attachment_document = AsyncMock(
        side_effect=lambda session, path, name: attachment(name)
    )
    v = ChatView(mock_page, mock_api_client)
    v.update = MagicMock()
    v.scroll_to_bottom = MagicMock()
    return v


def test_the_new_limits():
    assert MAX_ATTACHMENT_BYTES == 1 << 20
    assert MAX_ATTACHMENTS_TOTAL_BYTES == 4 << 20
    assert MAX_DOCUMENT_BYTES == 50 << 20
    assert FILE_TOO_BIG_TEXT == "файлът е по-голям от 1 MB"
    assert "4 MB" in TOO_MANY_FILES_TEXT


def test_which_files_are_documents():
    for name in ("доклад.pdf", "Книга.EPUB", "notes.docx", "page.html", "scan.jpg"):
        assert is_document(name), name
    for name in ("main.go", "notes.txt", "README.md", "pdf", "file.pdf.txt"):
        assert not is_document(name), name


@respx.mock
@pytest.mark.asyncio
async def test_a_document_is_sent_as_a_form_with_the_conversation(tmp_path):
    route = respx.post(f"{BASE_URL}/chat/attachments/document").mock(
        return_value=httpx.Response(201, json=ANSWER)
    )
    path = tmp_path / "доклад.pdf"
    path.write_bytes(b"%PDF-1.4 the report")
    client = APIClient(base_url=BASE_URL, user_id=USER_ID)

    result = await client.upload_attachment_document("chat-1", path, "доклад.pdf")

    assert result.name == "доклад.pdf" and result.created is True
    request = route.calls[0].request
    assert request.headers["X-User-ID"] == USER_ID
    assert request.headers["Content-Type"].startswith("multipart/form-data")
    body = request.content
    assert b'name="session_id"' in body and b"chat-1" in body
    assert b"%PDF-1.4 the report" in body


@pytest.mark.asyncio
async def test_a_document_over_the_limit_is_not_sent(tmp_path):
    path = tmp_path / "big.pdf"
    with path.open("wb") as f:
        f.truncate(MAX_DOCUMENT_BYTES + 1)
    client = APIClient(base_url=BASE_URL, user_id=USER_ID)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE_URL}/chat/attachments/document")
        with pytest.raises(FileTooLargeError):
            await client.upload_attachment_document("chat-1", path, "big.pdf")
        assert not route.called


@pytest.mark.asyncio
async def test_the_paperclip_sends_documents_for_their_text_and_text_as_before(
    view, mock_api_client, tmp_path
):
    files = [
        picked(tmp_path, "доклад.pdf", b"%PDF-1.4 \x00 binary"),
        picked(tmp_path, "main.go", b"package main\n"),
    ]
    shown = []

    async def upload(*_args):
        (line,) = view.reading_rows.controls
        shown.append((view.reading_bar.visible, line.controls[0].value))
        return attachment("доклад.pdf")

    mock_api_client.upload_attachment_document = AsyncMock(side_effect=upload)
    with patch("views.chat_attachments.show_snackbar") as snackbar:
        await view.attach_files(files)

    sent = mock_api_client.upload_attachment_document.await_args
    assert sent.args[2] == "доклад.pdf"
    assert sent.args[1].name == "доклад.pdf", "the path of the document on the disk"
    assert [c.args[1] for c in mock_api_client.upload_attachment.await_args_list] == [
        "main.go"
    ]
    reports = [c.args[1] for c in snackbar.call_args_list]
    # Said for as long as it is read, over the input, and gone after it.
    assert shown == [(True, "Чета текста на „доклад.pdf“ (1 от 2)…")]
    assert view.reading_bar.visible is False
    assert any("доклад.pdf" in r and "main.go" in r for r in reports)


@pytest.mark.asyncio
async def test_the_files_go_to_the_chat_they_were_picked_in(
    view, mock_api_client, tmp_path
):
    """Another chat opened while a document is read: the rest still go to the first
    (review 2026-12-19, #17)."""
    view.session_id = "chat-a"

    async def slow_read(session_id, path, name):
        view.session_id = "chat-b"  # the person opened another chat meanwhile
        return attachment(name)

    mock_api_client.upload_attachment_document.side_effect = slow_read
    files = [
        picked(tmp_path, "доклад.pdf", b"%PDF-1.4 \x00 binary"),
        picked(tmp_path, "main.go", b"package main\n"),
    ]
    with patch("views.chat_attachments.show_snackbar"):
        await view.attach_files(files)

    assert mock_api_client.upload_attachment_document.await_args.args[0] == "chat-a"
    assert mock_api_client.upload_attachment.await_args.args[0] == "chat-a"


@pytest.mark.asyncio
async def test_pages_that_were_not_read_are_told(view, mock_api_client, tmp_path):
    """A scan with unread pages was reported as attached and nothing more (2026-12-31)."""
    stored = attachment("скан.pdf").model_copy(
        update={"unread_parts": "страници 2, 5-7"}
    )
    mock_api_client.upload_attachment_document = AsyncMock(
        side_effect=[stored, attachment("цял.pdf")]
    )
    files = [picked(tmp_path, n, b"%PDF-1.4 \x00") for n in ("скан.pdf", "цял.pdf")]
    with patch("views.chat_attachments.show_snackbar") as snackbar:
        await view.attach_files(files)

    said = [c.args[1] for c in snackbar.call_args_list]
    assert said == [
        "Прикачено към разговора: скан.pdf, цял.pdf",
        "Прикачени, но не са прочетени докрай — скан.pdf (страници 2, 5-7)",
    ]


@pytest.mark.asyncio
async def test_a_document_too_big_is_refused_before_it_is_sent(
    view, mock_api_client, tmp_path
):
    path = tmp_path / "huge.pdf"
    with path.open("wb") as f:
        f.truncate(MAX_DOCUMENT_BYTES + 1)
    big = ft.FilePickerFile(id=0, name="huge.pdf", size=0, path=str(path))

    with patch("views.chat_attachments.show_snackbar") as snackbar:
        await view.attach_files([big])

    mock_api_client.upload_attachment_document.assert_not_awaited()
    assert any(DOCUMENT_TOO_BIG_TEXT in c.args[1] for c in snackbar.call_args_list)


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (
            APIError(413, "the text of the document is too large to attach"),
            DOCUMENT_TEXT_TOO_BIG_TEXT,
        ),
        (APIError(413, "the document is over 50 MB"), DOCUMENT_TOO_BIG_TEXT),
        # the other 413s of the backend (review 2026-12-19, #35)
        (
            APIError(
                413,
                "the picture has too many pixels: 8000×8000 is 64 megapixels, at most 60",
            ),
            DOCUMENT_PICTURE_TOO_BIG_TEXT,
        ),
        (APIError(413, "file is too large"), DOCUMENT_TOO_BIG_TEXT),
        (
            APIError(413, "archive expands to more data than the allowed limit"),
            DOCUMENT_UNREADABLE_TEXT,
        ),
        (APIError(413, "extracted text is too large"), DOCUMENT_TEXT_TOO_BIG_TEXT),
        (
            APIError(415, "this kind of document cannot be read"),
            DOCUMENT_UNREADABLE_TEXT,
        ),
        (APIError(422, "no text was found in the document"), DOCUMENT_NO_TEXT),
        (
            APIError(422, "the document is protected by a password"),
            DOCUMENT_PASSWORD_TEXT,
        ),
        (
            APIError(422, "the text of the document could not be read"),
            DOCUMENT_UNREADABLE_TEXT,
        ),
        (
            APIError(422, "this conversation already has 20 attached files"),
            TOO_MANY_FILES_TEXT,
        ),
        (APIError(504, "reading the document took too long"), DOCUMENT_SLOW_TEXT),
        (FileTooLargeError("too large"), DOCUMENT_TOO_BIG_TEXT),
    ],
)
def test_why_a_document_was_not_taken_is_said_in_words_to_act_on(error, said):
    assert ChatAttachmentsMixin._document_error_text(error) == said


@pytest.mark.asyncio
async def test_a_document_the_backend_refuses_is_reported_with_its_reason(
    view, mock_api_client, tmp_path
):
    mock_api_client.upload_attachment_document = AsyncMock(
        side_effect=APIError(413, "the text of the document is too large to attach")
    )
    with patch("views.chat_attachments.show_snackbar") as snackbar:
        await view.attach_files([picked(tmp_path, "книга.pdf", b"%PDF-1.4")])

    reports = [c.args[1] for c in snackbar.call_args_list]
    problems = next(r for r in reports if r.startswith("Не са прикачени"))
    assert f"книга.pdf: {DOCUMENT_TEXT_TOO_BIG_TEXT}" in problems
    assert "библиотеката" in problems and "Анализ" in problems
