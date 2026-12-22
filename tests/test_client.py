import contextlib
import json
import logging
from pathlib import Path

import httpx
import pytest
import respx
from tenacity import wait_none

import api.client as client_module
from api.client import APIClient
from api.errors import APIError, StreamError
from api.limits import (
    MAX_CONTENT_BYTES,
    MAX_UPLOAD_BYTES,
    SUPPORTED_EXTENSIONS,
    content_size,
    is_supported_file,
)
from api.models import IngestedFile, Memory, UploadResult
from api.stream import Proposals, Queued, Sources, TextChunk, Working


@pytest.fixture
def client():
    return APIClient(
        base_url="http://localhost:8080", user_id="123e4567-e89b-12d3-a456-426614174000"
    )


def a_file(tmp_path: Path, content: bytes = b"test content", name="test.txt") -> Path:
    """A file on the disk, as the picker hands it over: the client takes a path."""
    path = tmp_path / name
    path.write_bytes(content)
    return path


@pytest.mark.asyncio
async def test_client_context_manager():
    async with APIClient(
        base_url="http://localhost:8080", user_id="123e4567-e89b-12d3-a456-426614174000"
    ) as client:
        assert client.client.is_closed is False
    assert client.client.is_closed is True


@respx.mock
@pytest.mark.asyncio
async def test_set_base_url_sends_the_next_requests_to_the_new_address(client):
    old = respx.get("http://localhost:8080/healthz").mock(
        return_value=httpx.Response(200)
    )
    new = respx.get("http://127.0.0.1:9000/healthz").mock(
        return_value=httpx.Response(200)
    )

    client.set_base_url("http://127.0.0.1:9000")

    assert await client.check_health() is True
    assert new.called
    assert not old.called
    assert client.base_url == "http://127.0.0.1:9000"
    assert client.client.is_closed is False


@respx.mock
@pytest.mark.asyncio
async def test_check_health_success(client):
    respx.get("http://localhost:8080/healthz").mock(return_value=httpx.Response(200))
    result = await client.check_health()
    assert result is True


@respx.mock
@pytest.mark.asyncio
async def test_check_health_failure(client):
    respx.get("http://localhost:8080/healthz").mock(return_value=httpx.Response(500))
    result = await client.check_health()
    assert result is False


@respx.mock
@pytest.mark.asyncio
async def test_check_health_timeout(client):
    respx.get("http://localhost:8080/healthz").mock(
        side_effect=httpx.TimeoutException("Timeout")
    )
    result = await client.check_health()
    assert result is False


@respx.mock
@pytest.mark.asyncio
async def test_check_health_failure_status(client):
    respx.get("http://localhost:8080/healthz").mock(return_value=httpx.Response(500))
    result = await client.check_health()
    assert result is False


@respx.mock
@pytest.mark.asyncio
async def test_check_health_exception(client):
    respx.get("http://localhost:8080/healthz").mock(
        side_effect=httpx.ConnectError("Connection refused")
    )
    result = await client.check_health()
    assert result is False


@respx.mock
@pytest.mark.asyncio
async def test_upload_file_success(client, tmp_path):
    mock_response = {
        "id": "123e4567-e89b-12d3-a456-426614174001",
        "user_id": "123e4567-e89b-12d3-a456-426614174000",
        "file_name": "test.txt",
        "mime_type": "text/plain",
        "file_size": 1024,
        "status": "pending",
        "created_at": "2023-01-01T00:00:00Z",
        "updated_at": "2023-01-01T00:00:00Z",
    }
    respx.post("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(201, json=mock_response)
    )

    result = await client.upload_file(a_file(tmp_path), "test.txt", "text/plain")

    assert isinstance(result, UploadResult)
    assert isinstance(result.file, IngestedFile)
    assert result.file.id == "123e4567-e89b-12d3-a456-426614174001"
    assert result.file.file_name == "test.txt"
    assert result.duplicate is False


@respx.mock
@pytest.mark.asyncio
async def test_upload_file_conflict(client, tmp_path):
    respx.post("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(
            409,
            json={"id": "conflict_id", "file_name": "test.txt", "status": "completed"},
        )
    )

    result = await client.upload_file(a_file(tmp_path), "test.txt")
    assert result.duplicate is True
    assert result.file.id == "conflict_id"
    assert result.file.file_name == "test.txt"


@pytest.mark.asyncio
async def test_upload_file_too_large(client, tmp_path, monkeypatch):
    # A limit of ten bytes instead of a file of 500 MB.
    monkeypatch.setattr(client_module, "MAX_UPLOAD_BYTES", 10)

    with pytest.raises(ValueError, match="Maximum size is 500MB"):
        await client.upload_file(a_file(tmp_path, b"a" * 11), "large.txt")


def test_the_upload_limit_is_the_default_of_the_backend():
    assert MAX_UPLOAD_BYTES == 500 * 1024 * 1024


@respx.mock
@pytest.mark.asyncio
async def test_the_file_is_sent_from_the_disk_and_not_read_into_memory(
    client, tmp_path, monkeypatch
):
    content = bytes(range(256)) * 1024  # 256 KiB: four pieces of 64 KiB
    route = respx.post("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(201, json={"id": "f1", "file_name": "b.bin"})
    )
    path = a_file(tmp_path, content, "b.bin")

    def not_all_at_once(*_args, **_kwargs):
        raise AssertionError("the whole file was read into memory")

    monkeypatch.setattr(Path, "read_bytes", not_all_at_once)

    await client.upload_file(path, "name-on-the-backend.bin", "application/pdf")

    request = route.calls.last.request
    assert content in request.content
    assert b'filename="name-on-the-backend.bin"' in request.content
    assert b"Content-Type: application/pdf" in request.content
    # The length is known, so the backend gets no chunked body.
    assert int(request.headers["content-length"]) > len(content)
    assert "transfer-encoding" not in request.headers


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("status", [201, 409, 500])
async def test_the_file_is_closed_whatever_the_answer_was(client, tmp_path, status):
    respx.post("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(status, json={"id": "f1"})
    )
    path = a_file(tmp_path)

    try:
        await client.upload_file(path, "test.txt")
    except APIError:
        pass

    # A file that is still open cannot be deleted on Windows.
    path.unlink()
    assert not path.exists()


@respx.mock
@pytest.mark.asyncio
async def test_upload_file_server_error(client, tmp_path):
    respx.post("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(500, json={"error": "Internal Server Error"})
    )

    with pytest.raises(APIError) as exc_info:
        await client.upload_file(a_file(tmp_path), "test.txt", "text/plain")
    assert exc_info.value.status == 500


@respx.mock
@pytest.mark.asyncio
async def test_delete_file_success(client):
    respx.delete(
        "http://localhost:8080/v1/files/123e4567-e89b-12d3-a456-426614174001"
    ).mock(return_value=httpx.Response(204))

    await client.delete_file("123e4567-e89b-12d3-a456-426614174001")


@respx.mock
@pytest.mark.asyncio
async def test_delete_session_sends_the_user_and_the_session(client):
    route = respx.delete(
        "http://localhost:8080/chat/sessions/11111111-1111-1111-1111-111111111111"
    ).mock(return_value=httpx.Response(204))

    await client.delete_session("11111111-1111-1111-1111-111111111111")

    assert route.called
    assert (
        route.calls.last.request.headers["X-User-ID"]
        == "123e4567-e89b-12d3-a456-426614174000"
    )


@respx.mock
@pytest.mark.asyncio
async def test_archive_session_sends_the_name_and_reads_the_archive_id(client, caplog):
    session_id = "22222222-3333-4444-5555-666666666666"
    route = respx.post(
        f"http://localhost:8080/chat/sessions/{session_id}/archive"
    ).mock(
        return_value=httpx.Response(
            200,
            json={"archived": True, "archive_id": "archived:x", "messages": 4},
        )
    )
    caplog.set_level(logging.INFO, logger="api.client")

    result = await client.archive_session(session_id, "Чат 3")

    assert json.loads(route.calls.last.request.content) == {"name": "Чат 3"}
    assert (result.archived, result.archive_id, result.messages) == (
        True,
        "archived:x",
        4,
    )
    assert "Session 22222222 archived (4 messages)." in caplog.text
    assert session_id not in caplog.text


@respx.mock
@pytest.mark.asyncio
async def test_a_name_in_the_backends_refusal_stays_out_of_the_log(client, caplog):
    # A refused file write names the file of the user (AGENTS.md rule 7).
    reason = "Файлът „диагноза_Иван.md“ вече съществува. Отхвърли предложението."
    respx.post("http://localhost:8080/proposals/7/approve").mock(
        return_value=httpx.Response(422, text=reason)
    )
    caplog.set_level(logging.INFO, logger="api.client")

    with pytest.raises(APIError) as raised:
        await client.approve_proposal(7)

    assert raised.value.message == reason, "the screen still gets the whole reason"
    assert "диагноза_Иван" not in caplog.text
    assert "POST /proposals/7/approve -> HTTP 422: Файлът „…“ вече" in caplog.text


@pytest.mark.asyncio
async def test_a_probe_without_a_user_sends_no_user_id():
    seen: list[httpx.Request] = []
    client = APIClient(base_url="http://127.0.0.1:9", user_id=None)
    client.client = httpx.AsyncClient(
        base_url="http://127.0.0.1:9",
        headers=client.client.headers,
        transport=httpx.MockTransport(
            lambda request: seen.append(request) or httpx.Response(200)
        ),
    )

    assert await client.check_health() is True
    await client.aclose()

    assert "x-user-id" not in {name.lower() for name in seen[0].headers}


@respx.mock
@pytest.mark.asyncio
async def test_delete_session_logs_only_the_start_of_the_id(client, caplog):
    session_id = "22222222-3333-4444-5555-666666666666"
    respx.delete(f"http://localhost:8080/chat/sessions/{session_id}").mock(
        return_value=httpx.Response(204)
    )
    caplog.set_level(logging.INFO, logger="api.client")

    await client.delete_session(session_id)

    # AGENTS.md rule 7: the full session_id is the key to the conversation.
    assert "Session 22222222 deleted." in caplog.text
    assert session_id not in caplog.text


@respx.mock
@pytest.mark.asyncio
async def test_a_refused_session_delete_logs_only_the_start_of_the_id(client, caplog):
    session_id = "22222222-3333-4444-5555-666666666666"
    respx.delete(f"http://localhost:8080/chat/sessions/{session_id}").mock(
        return_value=httpx.Response(500, text="boom")
    )
    caplog.set_level(logging.WARNING, logger="api.client")

    with pytest.raises(APIError):
        await client.delete_session(session_id)

    # The path of the refused request is in the log, but not the whole key.
    assert "DELETE /chat/sessions/22222222... -> HTTP 500: boom" in caplog.text
    assert session_id not in caplog.text


@respx.mock
@pytest.mark.asyncio
async def test_a_refused_call_for_a_file_of_the_assistant_logs_no_file_name(
    client, caplog
):
    respx.get(url__regex=r"http://localhost:8080/workspace/files/.*").mock(
        return_value=httpx.Response(404, text="not found")
    )
    caplog.set_level(logging.WARNING, logger="api.client")

    with pytest.raises(APIError):
        await client.get_user_file("диагноза Иван.md")

    # The name of the file is the user's own text.
    assert "GET /workspace/files/{name} -> HTTP 404: not found" in caplog.text
    assert "диагноза" not in caplog.text
    assert "Иван" not in caplog.text


@pytest.mark.parametrize(
    ("path", "logged"),
    [
        ("/v1/files/3f2a", "/v1/files/3f2a"),
        ("/memories/42", "/memories/42"),
        ("/workspace/files", "/workspace/files"),
        ("/workspace/files/notes.md", "/workspace/files/{name}"),
        ("/workspace/files/a b/c.md", "/workspace/files/{name}"),
        ("/chat/sessions/22222222-3333-4444", "/chat/sessions/22222222..."),
        ("/chat/sessions/abc", "/chat/sessions/abc..."),
        ("/chat/stream", "/chat/stream"),
    ],
)
def test_the_logged_path_keeps_out_a_file_name_and_a_whole_session_id(path, logged):
    assert client_module._loggable_path(path) == logged


@respx.mock
@pytest.mark.asyncio
async def test_delete_session_escapes_the_id_and_reports_a_refusal(client):
    # An id with characters that mean something in a path stays one path segment.
    route = respx.delete("http://localhost:8080/chat/sessions/a%2Fb%20c").mock(
        return_value=httpx.Response(400, text="invalid session id")
    )

    with pytest.raises(APIError) as exc_info:
        await client.delete_session("a/b c")

    assert route.called
    # respx compares decoded paths, so look at what really went on the wire.
    assert route.calls.last.request.url.raw_path == b"/chat/sessions/a%2Fb%20c"
    assert exc_info.value.status == 400
    assert exc_info.value.message == "invalid session id"


@respx.mock
@pytest.mark.asyncio
async def test_delete_file_not_found(client):
    respx.delete(
        "http://localhost:8080/v1/files/123e4567-e89b-12d3-a456-426614174001"
    ).mock(return_value=httpx.Response(404))

    with pytest.raises(APIError) as exc_info:
        await client.delete_file("123e4567-e89b-12d3-a456-426614174001")
    assert exc_info.value.status == 404


@respx.mock
@pytest.mark.asyncio
async def test_list_files_success(client):
    mock_response = [
        {
            "id": "123e4567-e89b-12d3-a456-426614174001",
            "user_id": "123e4567-e89b-12d3-a456-426614174000",
            "file_name": "test1.txt",
            "status": "uploaded",
        },
        {
            "id": "123e4567-e89b-12d3-a456-426614174002",
            "user_id": "123e4567-e89b-12d3-a456-426614174000",
            "file_name": "test2.txt",
            "status": "processing",
        },
    ]
    respx.get("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(200, json=mock_response)
    )

    result = await client.list_files()

    assert len(result) == 2
    assert isinstance(result[0], IngestedFile)
    assert result[0].id == "123e4567-e89b-12d3-a456-426614174001"
    assert result[0].file_name == "test1.txt"
    assert result[1].id == "123e4567-e89b-12d3-a456-426614174002"
    assert result[1].file_name == "test2.txt"


@respx.mock
@pytest.mark.asyncio
async def test_list_files_parses_embedding_metadata(client):
    mock_response = [
        {
            "id": "123e4567-e89b-12d3-a456-426614174001",
            "user_id": "123e4567-e89b-12d3-a456-426614174000",
            "file_name": "indexed.pdf",
            "mime_type": "application/pdf",
            "file_size": 2048,
            "status": "completed",
            "category": "general",
            "manual_override": False,
            "chunk_count": 42,
            "has_embeddings": True,
            "embedding_status": "completed",
            "created_at": "2023-01-01T00:00:00Z",
            "updated_at": "2023-01-01T00:00:00Z",
        },
        {
            "id": "123e4567-e89b-12d3-a456-426614174002",
            "file_name": "scan.pdf",
            "status": "completed",
            "category": "general",
            "chunk_count": 0,
            "has_embeddings": False,
            "embedding_status": "empty",
        },
    ]
    respx.get("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(200, json=mock_response)
    )

    result = await client.list_files()

    assert [file.chunk_count for file in result] == [42, 0]
    assert [file.has_embeddings for file in result] == [True, False]
    assert [file.embedding_status for file in result] == ["completed", "empty"]


@respx.mock
@pytest.mark.asyncio
async def test_get_file_status_success(client):
    mock_response = {
        "id": "123e4567-e89b-12d3-a456-426614174001",
        "user_id": "123e4567-e89b-12d3-a456-426614174000",
        "file_name": "test.txt",
        "status": "processing",
    }
    respx.get(
        "http://localhost:8080/v1/files/123e4567-e89b-12d3-a456-426614174001"
    ).mock(return_value=httpx.Response(200, json=mock_response))

    result = await client.get_file_status("123e4567-e89b-12d3-a456-426614174001")

    assert isinstance(result, IngestedFile)
    assert result.id == "123e4567-e89b-12d3-a456-426614174001"
    assert result.status == "processing"


@respx.mock
@pytest.mark.asyncio
async def test_update_file_category_success(client):
    mock_response = {
        "id": "123e4567-e89b-12d3-a456-426614174001",
        "user_id": "123e4567-e89b-12d3-a456-426614174000",
        "file_name": "test.txt",
        "category": "medicine",
        "manual_override": True,
    }
    respx.patch(
        "http://localhost:8080/v1/files/123e4567-e89b-12d3-a456-426614174001/category"
    ).mock(return_value=httpx.Response(200, json=mock_response))

    result = await client.update_file_category(
        "123e4567-e89b-12d3-a456-426614174001", "medicine"
    )

    assert isinstance(result, IngestedFile)
    assert result.id == "123e4567-e89b-12d3-a456-426614174001"
    assert result.category == "medicine"
    assert result.manual_override is True


@respx.mock
@pytest.mark.asyncio
async def test_update_file_category_not_found(client):
    respx.patch(
        "http://localhost:8080/v1/files/123e4567-e89b-12d3-a456-426614174001/category"
    ).mock(return_value=httpx.Response(404))

    with pytest.raises(APIError) as exc_info:
        await client.update_file_category(
            "123e4567-e89b-12d3-a456-426614174001", "medicine"
        )
    assert exc_info.value.status == 404


@respx.mock
@pytest.mark.asyncio
async def test_create_memory_success(client):
    mock_response = {
        "id": "123e4567-e89b-12d3-a456-426614174001",
        "user_id": "123e4567-e89b-12d3-a456-426614174000",
        "content": "This is a memory",
        "status": "candidate",
        "importance": 1,
        "created_at": "2023-01-01T00:00:00Z",
        "updated_at": "2023-01-01T00:00:00Z",
    }
    respx.post("http://localhost:8080/memories").mock(
        return_value=httpx.Response(201, json=mock_response)
    )

    result = await client.create_memory("This is a memory")

    assert isinstance(result, Memory)
    assert result.id == "123e4567-e89b-12d3-a456-426614174001"
    assert result.content == "This is a memory"


@respx.mock
@pytest.mark.asyncio
async def test_create_memory_conflict(client):
    respx.post("http://localhost:8080/memories").mock(
        return_value=httpx.Response(409, json={"error": "Conflict"})
    )

    with pytest.raises(APIError) as exc_info:
        await client.create_memory("This is a memory")
    assert exc_info.value.status == 409


@respx.mock
@pytest.mark.asyncio
async def test_create_memory_server_error(client):
    respx.post("http://localhost:8080/memories").mock(
        return_value=httpx.Response(500, json={"error": "Internal Server Error"})
    )

    with pytest.raises(APIError) as exc_info:
        await client.create_memory("This is a memory")
    assert exc_info.value.status == 500


@respx.mock
@pytest.mark.asyncio
async def test_list_memories_success(client):
    mock_response = [
        {
            "id": "123e4567-e89b-12d3-a456-426614174001",
            "user_id": "123e4567-e89b-12d3-a456-426614174000",
            "content": "Memory 1",
            "status": "candidate",
        },
        {
            "id": "123e4567-e89b-12d3-a456-426614174002",
            "user_id": "123e4567-e89b-12d3-a456-426614174000",
            "content": "Memory 2",
            "status": "active",
        },
    ]
    respx.get("http://localhost:8080/memories").mock(
        return_value=httpx.Response(200, json=mock_response)
    )

    result = await client.list_memories()

    assert len(result) == 2
    assert isinstance(result[0], Memory)
    assert result[0].content == "Memory 1"
    assert result[1].content == "Memory 2"


@respx.mock
@pytest.mark.asyncio
async def test_list_memories_filtered(client):
    mock_response = [
        {
            "id": "123e4567-e89b-12d3-a456-426614174001",
            "user_id": "123e4567-e89b-12d3-a456-426614174000",
            "content": "Memory 1",
            "status": "candidate",
        },
        {
            "id": "123e4567-e89b-12d3-a456-426614174002",
            "user_id": "123e4567-e89b-12d3-a456-426614174000",
            "content": "Memory 2",
            "status": "active",
        },
    ]
    respx.get("http://localhost:8080/memories?status=active").mock(
        return_value=httpx.Response(200, json=[mock_response[1]])
    )

    result = await client.list_memories(status="active")

    assert len(result) == 1
    assert isinstance(result[0], Memory)
    assert result[0].content == "Memory 2"


@respx.mock
@pytest.mark.asyncio
async def test_update_memory_success(client):
    mock_response = {
        "id": "123e4567-e89b-12d3-a456-426614174001",
        "user_id": "123e4567-e89b-12d3-a456-426614174000",
        "content": "Updated memory",
        "status": "active",
        "importance": 2,
    }
    respx.put(
        "http://localhost:8080/memories/123e4567-e89b-12d3-a456-426614174001"
    ).mock(return_value=httpx.Response(200, json=mock_response))

    result = await client.update_memory(
        "123e4567-e89b-12d3-a456-426614174001",
        content="Updated memory",
        status="active",
        importance=2,
    )

    assert isinstance(result, Memory)
    assert result.content == "Updated memory"
    assert result.status == "active"
    assert result.importance == 2


@respx.mock
@pytest.mark.asyncio
async def test_update_memory_not_found(client):
    respx.put(
        "http://localhost:8080/memories/123e4567-e89b-12d3-a456-426614174001"
    ).mock(return_value=httpx.Response(404))

    with pytest.raises(APIError) as exc_info:
        await client.update_memory(
            "123e4567-e89b-12d3-a456-426614174001",
            content="Updated memory",
            status="active",
            importance=2,
        )
    assert exc_info.value.status == 404


@respx.mock
@pytest.mark.asyncio
async def test_delete_memory_success(client):
    respx.delete(
        "http://localhost:8080/memories/123e4567-e89b-12d3-a456-426614174001"
    ).mock(return_value=httpx.Response(204))

    await client.delete_memory("123e4567-e89b-12d3-a456-426614174001")


@respx.mock
@pytest.mark.asyncio
async def test_delete_memory_not_found(client):
    respx.delete(
        "http://localhost:8080/memories/123e4567-e89b-12d3-a456-426614174001"
    ).mock(return_value=httpx.Response(404))

    with pytest.raises(APIError) as exc_info:
        await client.delete_memory("123e4567-e89b-12d3-a456-426614174001")
    assert exc_info.value.status == 404


@respx.mock
@pytest.mark.asyncio
async def test_stream_chat_success(client):

    async def sse_stream():
        yield b'data: {"content": "Hello"}\n\n'
        yield b'data: {"source": "Doc 1"}\n\n'
        yield b"data: [DONE]\n\n"

    respx.post("http://localhost:8080/chat/stream").mock(
        return_value=httpx.Response(
            200, content=sse_stream(), headers={"Content-Type": "text/event-stream"}
        )
    )

    generator = client.stream_chat(session_id="session-123", content="Hi")
    results = [item async for item in generator]

    # A frame with nothing to show is still an event: the backend is alive.
    assert results == [TextChunk("Hello"), Working()]


@respx.mock
@pytest.mark.asyncio
async def test_stream_chat_sends_the_user_header(client):
    async def sse_stream():
        yield b'data: {"content": "Hello"}\n\n'
        yield b"data: [DONE]\n\n"

    route = respx.post("http://localhost:8080/chat/stream").mock(
        return_value=httpx.Response(
            200, content=sse_stream(), headers={"Content-Type": "text/event-stream"}
        )
    )

    _ = [
        item
        async for item in client.stream_chat(session_id="session-123", content="Hi")
    ]

    # The header is set once on the httpx client, so the SSE request must carry it too.
    assert (
        route.calls.last.request.headers["X-User-ID"]
        == "123e4567-e89b-12d3-a456-426614174000"
    )


@respx.mock
@pytest.mark.asyncio
async def test_stream_chat_error(client):
    from api.errors import StreamError

    async def sse_stream():
        yield b'data: {"content": "Hello"}\n\n'
        yield b"event: error\n"
        yield b"data: Something went wrong\n\n"

    respx.post("http://localhost:8080/chat/stream").mock(
        return_value=httpx.Response(
            200, content=sse_stream(), headers={"Content-Type": "text/event-stream"}
        )
    )

    generator = client.stream_chat(session_id="session-123", content="Hi")

    with pytest.raises(StreamError) as exc_info:
        [item async for item in generator]

    assert str(exc_info.value) == "Something went wrong"


@respx.mock
@pytest.mark.asyncio
async def test_stream_chat_http_error(client):
    respx.post("http://localhost:8080/chat/stream").mock(
        return_value=httpx.Response(500, json={"error": "Internal Error"})
    )

    generator = client.stream_chat(session_id="session-123", content="Hi")
    with pytest.raises(APIError) as exc_info:
        async for _ in generator:
            pass
    assert exc_info.value.status == 500


@respx.mock
@pytest.mark.asyncio
async def test_stream_chat_json_decode_error(client):
    async def sse_stream():
        yield b"data: invalid_json\n\n"
        yield b"event: sources\n"
        yield b"data: invalid_sources_json\n\n"
        yield b"data: [DONE]\n\n"

    respx.post("http://localhost:8080/chat/stream").mock(
        return_value=httpx.Response(
            200, content=sse_stream(), headers={"Content-Type": "text/event-stream"}
        )
    )

    generator = client.stream_chat(session_id="session-123", content="Hi")
    results = [item async for item in generator]

    assert results == [TextChunk("invalid_json"), Working()]


@respx.mock
@pytest.mark.asyncio
async def test_get_messages_sends_limit_and_parses_sources(client):
    route = respx.get("http://localhost:8080/messages").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": "m1", "role": "user", "content": "question"},
                {
                    "id": "m2",
                    "role": "assistant",
                    "content": "answer",
                    "sources": [
                        {
                            "chunk_id": "c1",
                            "file_name": "book.pdf",
                            "page_number": 3,
                            "content_snippet": "text",
                            "score": 87.5,
                            "score_type": "cosine",
                            "source_type": "text",
                        }
                    ],
                },
            ],
        )
    )

    result = await client.get_messages("session-123", limit=100)

    params = route.calls.last.request.url.params
    assert params["session_id"] == "session-123"
    assert params["limit"] == "100"
    assert result[0].sources is None
    assert result[1].sources[0]["file_name"] == "book.pdf"
    assert result[1].sources[0]["page_number"] == 3


@respx.mock
@pytest.mark.asyncio
async def test_get_messages_omits_limit_by_default(client):
    route = respx.get("http://localhost:8080/messages").mock(
        return_value=httpx.Response(200, json=[])
    )

    await client.get_messages("session-123")

    assert "limit" not in route.calls.last.request.url.params
    assert "before" not in route.calls.last.request.url.params


@respx.mock
@pytest.mark.asyncio
async def test_get_messages_asks_for_the_ones_before_a_message(client):
    route = respx.get("http://localhost:8080/messages").mock(
        return_value=httpx.Response(
            200, json=[{"id": "m1", "role": "user", "content": "older"}]
        )
    )

    result = await client.get_messages("session-123", limit=101, before="m2")

    params = route.calls.last.request.url.params
    assert params["before"] == "m2"
    assert params["session_id"] == "session-123"
    assert params["limit"] == "101"
    assert [m.content for m in result] == ["older"]


@respx.mock
@pytest.mark.asyncio
async def test_get_recent_messages_asks_for_no_conversation_in_particular(client):
    route = respx.get("http://localhost:8080/messages").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": "m1", "role": "assistant", "content": "a", "session_id": "s-1"},
                {"id": "m2", "role": "assistant", "content": "b", "session_id": "s-2"},
            ],
        )
    )

    result = await client.get_recent_messages(2)

    params = route.calls.last.request.url.params
    assert params["limit"] == "2"
    assert "session_id" not in params
    assert [m.session_id for m in result] == ["s-1", "s-2"]


@respx.mock
@pytest.mark.asyncio
async def test_get_messages_before_an_unknown_message_is_a_404(client):
    respx.get("http://localhost:8080/messages").mock(
        return_value=httpx.Response(404, text="message not found")
    )

    with pytest.raises(APIError) as exc_info:
        await client.get_messages("session-123", before="gone")

    assert exc_info.value.status == 404


@respx.mock
@pytest.mark.asyncio
async def test_list_telegram_sessions_reads_the_conversations(client):
    route = respx.get("http://localhost:8080/telegram/sessions").mock(
        return_value=httpx.Response(
            200,
            json={
                "sessions": [
                    {"session_id": "tg-1", "name": "Telegram"},
                    {"session_id": "tg-2", "name": "Telegram 2"},
                ]
            },
        )
    )

    result = await client.list_telegram_sessions()

    assert route.called
    assert [(s.session_id, s.name) for s in result] == [
        ("tg-1", "Telegram"),
        ("tg-2", "Telegram 2"),
    ]


@respx.mock
@pytest.mark.asyncio
async def test_list_telegram_sessions_may_be_empty(client):
    respx.get("http://localhost:8080/telegram/sessions").mock(
        return_value=httpx.Response(200, json={"sessions": []})
    )

    assert await client.list_telegram_sessions() == []


@respx.mock
@pytest.mark.asyncio
async def test_list_telegram_sessions_on_an_older_backend_is_a_404(client):
    respx.get("http://localhost:8080/telegram/sessions").mock(
        return_value=httpx.Response(404)
    )

    with pytest.raises(APIError) as exc_info:
        await client.list_telegram_sessions()

    assert exc_info.value.status == 404


@respx.mock
@pytest.mark.asyncio
async def test_a_chat_request_asks_to_be_told_that_it_waits(client):
    async def sse_stream():
        yield b"data: [DONE]\n\n"

    stream = respx.post("http://localhost:8080/chat/stream").mock(
        return_value=httpx.Response(
            200, content=sse_stream(), headers={"Content-Type": "text/event-stream"}
        )
    )
    regenerate = respx.post("http://localhost:8080/chat/regenerate").mock(
        return_value=httpx.Response(
            200, content=sse_stream(), headers={"Content-Type": "text/event-stream"}
        )
    )

    _ = [e async for e in client.stream_chat("session-123", "Hi")]
    _ = [e async for e in client.regenerate_chat("session-123")]

    for route in (stream, regenerate):
        sent = json.loads(route.calls.last.request.content)
        for ask in (
            "queue_events",
            "plan_events",
            "noted_events",
            "status_events",
            "replace_events",
            "yes_events",
        ):
            assert sent[ask] is True, ask


@respx.mock
@pytest.mark.asyncio
async def test_the_waiting_frame_is_an_event_of_its_own(client):
    async def sse_stream():
        yield b"event: queued\ndata: {}\n\n"
        yield b'data: {"content": "Hello"}\n\n'
        yield b"data: [DONE]\n\n"

    respx.post("http://localhost:8080/chat/stream").mock(
        return_value=httpx.Response(
            200, content=sse_stream(), headers={"Content-Type": "text/event-stream"}
        )
    )

    events = [e async for e in client.stream_chat("session-123", "Hi")]

    assert events == [Queued(), TextChunk("Hello")]


# ------------------------------------------------------------------- APIError
@respx.mock
@pytest.mark.asyncio
async def test_api_error_carries_the_backend_text(client):
    # The backend answers with http.Error: a plain sentence plus a newline.
    respx.put("http://localhost:8080/memories/m1").mock(
        return_value=httpx.Response(
            400,
            text="importance must be between 1 and 10\n",
            headers={"Content-Type": "text/plain; charset=utf-8"},
        )
    )

    with pytest.raises(APIError) as exc_info:
        await client.update_memory("m1", content="x", status="active", importance=0)

    error = exc_info.value
    assert error.status == 400
    assert error.message == "importance must be between 1 and 10"
    # The UI shows str(error) - not httpx's "Client error '400 Bad Request' ...".
    assert str(error) == "importance must be between 1 and 10"
    assert isinstance(error.__cause__, httpx.HTTPStatusError)


@respx.mock
@pytest.mark.asyncio
async def test_api_error_trims_a_long_body(client):
    respx.post("http://localhost:8080/memories").mock(
        return_value=httpx.Response(500, text="boom " * 200)
    )

    with pytest.raises(APIError) as exc_info:
        await client.create_memory("x")

    assert len(exc_info.value.message) <= 200
    assert exc_info.value.message.endswith("...")


@respx.mock
@pytest.mark.asyncio
async def test_api_error_without_a_body_names_the_status(client):
    respx.delete("http://localhost:8080/memories/m1").mock(
        return_value=httpx.Response(404)
    )

    with pytest.raises(APIError) as exc_info:
        await client.delete_memory("m1")

    assert exc_info.value.message == "HTTP 404 Not Found"


@respx.mock
@pytest.mark.asyncio
async def test_upload_error_shows_the_backend_text(client, tmp_path):
    respx.post("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(413, text="file too large\n")
    )

    with pytest.raises(APIError, match="file too large") as exc_info:
        await client.upload_file(a_file(tmp_path, b"x", "big.bin"), "big.bin")

    assert exc_info.value.status == 413


@respx.mock
@pytest.mark.asyncio
async def test_category_error_shows_the_backend_text(client):
    respx.patch("http://localhost:8080/v1/files/f1/category").mock(
        return_value=httpx.Response(400, text="invalid category\n")
    )

    with pytest.raises(APIError, match="invalid category"):
        await client.update_file_category("f1", "nope")


@respx.mock
@pytest.mark.asyncio
async def test_stream_error_status_carries_the_backend_text(client):
    respx.post("http://localhost:8080/chat/regenerate").mock(
        return_value=httpx.Response(
            400, text="no user message found to regenerate from\n"
        )
    )

    with pytest.raises(APIError) as exc_info:
        async for _ in client.regenerate_chat(session_id="session-123"):
            pass

    assert exc_info.value.status == 400
    assert exc_info.value.message == "no user message found to regenerate from"


@pytest.fixture
def no_retry_delay(monkeypatch):
    """Skip tenacity's back-off so a retried GET does not slow the tests down."""
    monkeypatch.setattr(APIClient._get.retry, "wait", wait_none())


@respx.mock
@pytest.mark.asyncio
async def test_get_does_not_repeat_a_rejected_request(client, no_retry_delay):
    route = respx.get("http://localhost:8080/memories").mock(
        return_value=httpx.Response(
            400, text="status must be one of: candidate, active\n"
        )
    )

    with pytest.raises(APIError) as exc_info:
        await client.list_memories(status="nope")

    # A 4xx is final: one request, and the backend's text instead of a RetryError.
    assert route.call_count == 1
    assert exc_info.value.status == 400
    assert exc_info.value.message == "status must be one of: candidate, active"


@respx.mock
@pytest.mark.asyncio
async def test_get_repeats_a_server_error_and_then_raises_it(client, no_retry_delay):
    route = respx.get("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(503, text="database unavailable\n")
    )

    with pytest.raises(APIError) as exc_info:
        await client.list_files()

    assert route.call_count == 3
    assert exc_info.value.status == 503
    assert exc_info.value.message == "database unavailable"


@respx.mock
@pytest.mark.asyncio
async def test_get_recovers_from_a_transient_server_error(client, no_retry_delay):
    route = respx.get("http://localhost:8080/v1/files").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=[])]
    )

    assert await client.list_files() == []
    assert route.call_count == 2


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method, path", [("list_proposals", "/proposals"), ("list_rules", "/rules")]
)
async def test_proposal_and_rule_lists_are_repeated_like_every_other_get(
    client, no_retry_delay, method, path
):
    # The README promises that every GET is repeated up to 3 times.
    route = respx.get(f"http://localhost:8080{path}").mock(
        side_effect=[httpx.ConnectError("refused"), httpx.Response(200, json=[])]
    )

    assert await getattr(client, method)() == []
    assert route.call_count == 2
    assert route.calls.last.request.headers["X-User-ID"] == client.user_id


@respx.mock
@pytest.mark.asyncio
async def test_get_reports_an_unreachable_backend_as_the_connection_error(
    client, no_retry_delay
):
    route = respx.get("http://localhost:8080/v1/files").mock(
        side_effect=httpx.ConnectError("refused")
    )

    with pytest.raises(httpx.ConnectError):
        await client.list_files()

    assert route.call_count == 3


def test_content_size_counts_utf8_bytes_like_the_backend():
    assert MAX_CONTENT_BYTES == 32000
    assert content_size("abc") == 3
    # A Cyrillic letter is two bytes, so 16000 of them already reach the limit.
    assert content_size("я" * 16000) == MAX_CONTENT_BYTES


@respx.mock
@pytest.mark.asyncio
async def test_create_memory_always_sends_a_valid_importance(client):
    # The backend reads a missing importance as 0 and answers 400.
    route = respx.post("http://localhost:8080/memories").mock(
        return_value=httpx.Response(201, json={"id": "m1", "content": "x"})
    )

    await client.create_memory("x")
    await client.create_memory("y", importance=9)

    sent = [json.loads(call.request.content) for call in route.calls]
    assert [body["importance"] for body in sent] == [5, 9]


@pytest.mark.parametrize(
    "name",
    [
        "a.txt",
        "A.PDF",
        "book.epub",
        "scan.TIFF",
        "photo.jpeg",
        "notes.md",
        "table.xlsx",
        "page.htm",
    ],
)
def test_supported_files(name):
    assert is_supported_file(name)


@pytest.mark.parametrize(
    "name",
    [
        "old.doc",
        "text.rtf",
        "slides.pptx",
        "archive.zip",
        "noextension",
        ".txt.bak",
        "logo.svg",
        "",
    ],
)
def test_unsupported_files(name):
    assert not is_supported_file(name)


def test_picker_extensions_are_lowercase_without_dots():
    # FilePicker wants bare extensions.
    assert all(ext == ext.lower() and "." not in ext for ext in SUPPORTED_EXTENSIONS)


# --------------------------------------------------------------------- logging
@respx.mock
@pytest.mark.asyncio
async def test_refused_request_is_logged_with_method_path_and_status(client, caplog):
    respx.put("http://localhost:8080/memories/m1").mock(
        return_value=httpx.Response(400, text="importance must be between 1 and 10\n")
    )

    with caplog.at_level(logging.WARNING, logger="api.client"), pytest.raises(APIError):
        await client.update_memory("m1", "x", "active", 11)

    record = next(r for r in caplog.records if r.name == "api.client")
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        "PUT /memories/m1 -> HTTP 400: importance must be between 1 and 10"
    )


@respx.mock
@pytest.mark.asyncio
async def test_server_error_is_logged_as_an_error_and_without_the_query(
    client, caplog, no_retry_delay
):
    respx.get("http://localhost:8080/messages").mock(return_value=httpx.Response(503))

    with caplog.at_level(logging.WARNING, logger="api.client"), pytest.raises(APIError):
        await client.get_messages("secret-session-id")

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert errors
    assert "GET /messages -> HTTP 503" in errors[0].getMessage()
    # The query string carries the session id - it must stay out of the log.
    assert "secret-session-id" not in caplog.text


@respx.mock
@pytest.mark.asyncio
async def test_repeated_request_is_logged(client, caplog, no_retry_delay):
    respx.get("http://localhost:8080/v1/files").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=[])]
    )

    with caplog.at_level(logging.WARNING, logger="api.client"):
        await client.list_files()

    assert any("Retrying" in r.getMessage() for r in caplog.records)


@respx.mock
@pytest.mark.asyncio
async def test_changes_are_logged_without_the_text_of_the_memory(client, caplog):
    respx.post("http://localhost:8080/memories").mock(
        return_value=httpx.Response(
            201, json={"id": "m1", "content": "my private fact"}
        )
    )
    respx.delete("http://localhost:8080/memories/m1").mock(
        return_value=httpx.Response(204)
    )

    with caplog.at_level(logging.INFO, logger="api.client"):
        await client.create_memory("my private fact", importance=7)
        await client.delete_memory("m1")

    assert "Memory m1 created (status candidate, importance 7)." in caplog.text
    assert "Memory m1 deleted." in caplog.text
    assert "my private fact" not in caplog.text


@respx.mock
@pytest.mark.asyncio
async def test_upload_is_logged(client, caplog, tmp_path):
    respx.post("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(201, json={"id": "f1", "file_name": "a.txt"})
    )

    with caplog.at_level(logging.INFO, logger="api.client"):
        await client.upload_file(a_file(tmp_path, b"hello", "a.txt"), "a.txt")

    assert "File uploaded (5 bytes, id f1)." in caplog.text
    # The name of a file is the user's own text; only the id is logged.
    assert "a.txt" not in caplog.text


@respx.mock
@pytest.mark.asyncio
async def test_duplicate_upload_is_logged_without_the_name(client, caplog, tmp_path):
    respx.post("http://localhost:8080/v1/files").mock(
        return_value=httpx.Response(409, json={"id": "f1", "file_name": "a.txt"})
    )

    with caplog.at_level(logging.INFO, logger="api.client"):
        result = await client.upload_file(a_file(tmp_path, b"hello", "a.txt"), "a.txt")

    assert result.duplicate is True
    assert "already uploaded (id f1)" in caplog.text
    assert "a.txt" not in caplog.text


# ------------------------------------------------------------------- SSE reader
def _sse_response(*frames: bytes) -> httpx.Response:
    async def body():
        for frame in frames:
            yield frame

    return httpx.Response(
        200, content=body(), headers={"Content-Type": "text/event-stream"}
    )


@pytest.mark.parametrize(
    ("method", "path", "args", "sent"),
    [
        (
            "stream_chat",
            "/chat/stream",
            ("s1", "Hi"),
            {
                "session_id": "s1",
                "content": "Hi",
                "queue_events": True,
                "plan_events": True,
                "noted_events": True,
                "status_events": True,
                "replace_events": True,
                "yes_events": True,
            },
        ),
        (
            "regenerate_chat",
            "/chat/regenerate",
            ("s1",),
            {
                "session_id": "s1",
                "queue_events": True,
                "plan_events": True,
                "noted_events": True,
                "status_events": True,
                "replace_events": True,
                "yes_events": True,
            },
        ),
    ],
)
@respx.mock
@pytest.mark.asyncio
async def test_both_chat_endpoints_share_one_reader(client, method, path, args, sent):
    route = respx.post(f"http://localhost:8080{path}").mock(
        return_value=_sse_response(
            b'event: sources\ndata: [{"title": "a.pdf"}]\n\n',
            b'data: {"content": "Hello"}\n\n',
            b'event: proposals\ndata: [{"id": 1}]\n\n',
            b"data: [DONE]\n\n",
        )
    )

    results = [item async for item in getattr(client, method)(*args)]

    assert results == [
        Sources([{"title": "a.pdf"}]),
        TextChunk("Hello"),
        Proposals([{"id": 1}]),
    ]
    assert json.loads(route.calls[0].request.content) == sent
    assert route.calls[0].request.headers["X-User-ID"] == client.user_id


@respx.mock
@pytest.mark.asyncio
async def test_stream_error_frame_of_the_backend_is_unwrapped(client):
    # What internal/agent/orchestrator_stream.go writes for a failed generation.
    respx.post("http://localhost:8080/chat/stream").mock(
        return_value=_sse_response(
            b'event: error\ndata: {"error": "Failed to generate a response. (request_id: abc)"}\n\n'
        )
    )

    with pytest.raises(StreamError) as exc_info:
        [item async for item in client.stream_chat("s1", "Hi")]

    assert str(exc_info.value) == "Failed to generate a response. (request_id: abc)"


@respx.mock
@pytest.mark.asyncio
async def test_stream_chunk_with_an_error_key_raises(client):
    respx.post("http://localhost:8080/chat/regenerate").mock(
        return_value=_sse_response(b'data: {"error": "model is down"}\n\n')
    )

    with pytest.raises(StreamError, match="model is down"):
        [item async for item in client.regenerate_chat("s1")]


@respx.mock
@pytest.mark.asyncio
async def test_stream_chunk_that_is_not_an_object_does_not_crash(client):
    respx.post("http://localhost:8080/chat/stream").mock(
        return_value=_sse_response(
            b"data: 123\n\n", b'data: "text"\n\n', b"data: [DONE]\n\n"
        )
    )

    assert [item async for item in client.stream_chat("s1", "Hi")] == [
        Working(),
        TextChunk("text"),
    ]


@respx.mock
@pytest.mark.asyncio
async def test_undecodable_frame_is_logged_by_size_not_by_content(client, caplog):
    respx.post("http://localhost:8080/chat/stream").mock(
        return_value=_sse_response(
            b"data: private words of the answer\n\n", b"data: [DONE]\n\n"
        )
    )

    with caplog.at_level(logging.ERROR, logger="api.client"):
        results = [item async for item in client.stream_chat("s1", "Hi")]

    assert results == [TextChunk("private words of the answer")]
    assert "Could not decode a stream chunk (27 characters)" in caplog.text
    assert "private words" not in caplog.text


@respx.mock
@pytest.mark.asyncio
async def test_refused_stream_request_is_logged_and_raised(client, caplog):
    respx.post("http://localhost:8080/chat/regenerate").mock(
        return_value=httpx.Response(
            400, text="no user message found to regenerate from\n"
        )
    )

    with (
        caplog.at_level(logging.WARNING, logger="api.client"),
        pytest.raises(APIError) as exc_info,
    ):
        [item async for item in client.regenerate_chat("s1")]

    assert exc_info.value.status == 400
    assert "POST /chat/regenerate -> HTTP 400: no user message found" in caplog.text


# ------------------------------------------------- how long a write may take
@respx.mock
@pytest.mark.parametrize(
    "write",
    [
        lambda c: c.create_memory("x"),
        lambda c: c.update_memory("m1", "x", "active", 5),
        lambda c: c.approve_proposal(1),
    ],
    ids=["create", "update", "approve"],
)
@pytest.mark.asyncio
async def test_a_write_that_saves_a_memory_waits_for_its_embedding(client, write):
    # The backend waits up to 30 s for the embedder. Given up after httpx's 5 s, the
    # memory was "not saved" on the screen and saved on the backend.
    route = respx.route().mock(return_value=httpx.Response(200, json={"id": "1"}))

    with contextlib.suppress(ValueError):  # the answer is not what is looked at
        await write(client)

    timeout = route.calls.last.request.extensions["timeout"]
    assert timeout["read"] > 30
    assert timeout["connect"] == 5.0, "a backend that is away is still said at once"
