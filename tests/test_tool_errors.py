"""Tool calls report an unavailable store as a result, never as an exception.

Hermes wraps a raised exception as ``{"error": "Memory tool 'x' failed:
<str(exc)>"}`` (agent/memory_manager.py:651-656): for an httpx error that is
the request URL, search query included, and it says nothing about retrying.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from client import AiMemoryClient
from config import AiMemoryConfig
from provider import AiMemoryProvider

Handler = Callable[[httpx.Request], httpx.Response]

TOOL_ARGS: dict[str, dict[str, Any]] = {
    "ai_memory_search": {"query": "private launch plan"},
    "ai_memory_write": {"path": "notes/plan", "body": "private launch plan"},
    "ai_memory_status": {},
}


def _provider(handler: Handler, *, server_url: str = "http://secret-host:49374") -> tuple[
    AiMemoryProvider, list[httpx.Request]
]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    cfg = AiMemoryConfig(
        server_url=server_url, auth_token="TOKEN-123", workspace="hermes", project="hermes-test"
    )
    provider = AiMemoryProvider(config=cfg)
    client = AiMemoryClient(cfg)
    client._transport = httpx.MockTransport(record)
    provider._client = client
    return provider, seen


def _call(provider: AiMemoryProvider, tool: str) -> tuple[str, dict[str, Any]]:
    raw = provider.handle_tool_call(tool, dict(TOOL_ARGS[tool]))
    return raw, json.loads(raw)


def _refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("[Errno 111] Connection refused to http://secret-host:49374")


def _assert_no_leak(raw: str) -> None:
    for secret in ("secret-host", "TOKEN-123", "private launch plan", "Errno"):
        assert secret not in raw


@pytest.mark.parametrize("tool", list(TOOL_ARGS))
def test_an_unreachable_server_is_a_transient_failure(tool: str) -> None:
    provider, _ = _provider(_refused)
    raw, result = _call(provider, tool)
    assert result["ok"] is False
    assert result["unavailable"] is True
    # The first refusal has not tripped the cooldown: one retry can help.
    assert result["retry"] is True
    assert "ConnectError" in result["reason"]
    _assert_no_leak(raw)


@pytest.mark.parametrize("tool", list(TOOL_ARGS))
def test_a_failed_result_leads_with_error_for_hermes_metrics(tool: str) -> None:
    """Hermes counts a result as failed only if it starts with {"error"."""
    provider, _ = _provider(_refused)
    raw, _ = _call(provider, tool)
    assert raw.lstrip().startswith('{"error"')


@pytest.mark.parametrize("tool", list(TOOL_ARGS))
def test_a_paused_client_answers_without_a_request(tool: str) -> None:
    provider, seen = _provider(_refused)
    client = provider._client
    client._last_failure = "ConnectError: [Errno 111] refused http://secret-host:49374/admin"
    client._blocked_until = time.monotonic() + 60
    raw, result = _call(provider, tool)
    assert seen == []
    assert result["unavailable"] is True
    assert result["retry"] is False
    assert "ConnectError" in result["reason"]
    assert "paused" in result["reason"]
    _assert_no_leak(raw)


@pytest.mark.parametrize("tool", list(TOOL_ARGS))
def test_the_failure_that_trips_the_cooldown_says_do_not_retry(tool: str) -> None:
    provider, _ = _provider(_refused)
    for _ in range(2):  # FAILURE_THRESHOLD is 3
        _call(provider, tool)
    _, result = _call(provider, tool)
    assert result["retry"] is False


@pytest.mark.parametrize("tool", list(TOOL_ARGS))
def test_no_server_url_is_reported_without_a_request(tool: str) -> None:
    provider, seen = _provider(_refused, server_url="")
    _, result = _call(provider, tool)
    assert seen == []
    assert result == {
        "error": AiMemoryProvider._UNAVAILABLE, "ok": False, "unavailable": True,
        "retry": False, "reason": "AI_MEMORY_SERVER_URL is not configured",
        **({"results": []} if tool == "ai_memory_search" else {}),
    }


@pytest.mark.parametrize(("status", "retry"), [(500, True), (503, True), (429, True)])
@pytest.mark.parametrize("tool", list(TOOL_ARGS))
def test_a_server_error_may_be_retried(tool: str, status: int, retry: bool) -> None:
    provider, _ = _provider(lambda request: httpx.Response(status, json={"error": "x"}))
    raw, result = _call(provider, tool)
    assert result["retry"] is retry
    assert result["unavailable"] is True
    assert f"HTTP {status}" in result["reason"]
    _assert_no_leak(raw)


@pytest.mark.parametrize("tool", list(TOOL_ARGS))
def test_a_rejected_request_is_not_retried(tool: str) -> None:
    provider, _ = _provider(lambda request: httpx.Response(400, json={"error": "bad"}))
    raw, result = _call(provider, tool)
    assert result["retry"] is False
    assert result["unavailable"] is False
    assert "HTTP 400" in result["reason"]
    _assert_no_leak(raw)


def test_a_write_without_a_scope_is_refused_without_a_request() -> None:
    provider, seen = _provider(_refused)
    provider._scope_known = False
    _, result = _call(provider, "ai_memory_write")
    assert seen == []
    assert result["ok"] is False
    assert result["retry"] is False
    # The store is fine (search still works): not "unavailable".
    assert result["unavailable"] is False
    assert "scope" in result["error"]


@pytest.mark.parametrize("query", ["", "   ", None, 3])
def test_an_empty_query_is_refused_locally(query: object) -> None:
    provider, seen = _provider(_refused)
    raw = provider.handle_tool_call("ai_memory_search", {"query": query})
    result = json.loads(raw)
    assert seen == []
    assert result["ok"] is False
    assert result["retry"] is False
    assert result["unavailable"] is False
    assert result["results"] == []


def test_an_invalid_path_is_refused_locally() -> None:
    provider, seen = _provider(_refused)
    result = json.loads(
        provider.handle_tool_call("ai_memory_write", {"path": "../x", "body": "b"})
    )
    assert seen == []
    assert result["retry"] is False
    assert result["unavailable"] is False


def test_an_unexpected_client_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    provider, _ = _provider(_refused)

    def boom(**kwargs: object) -> list[dict[str, object]]:
        raise KeyError("private launch plan")

    monkeypatch.setattr(provider._client, "search", boom)
    raw, result = _call(provider, "ai_memory_search")
    assert result["retry"] is False
    assert "KeyError" in result["reason"]
    _assert_no_leak(raw)


def test_a_healthy_server_still_answers_normally() -> None:
    def ok(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/search":
            return httpx.Response(200, json=[{"path": "a.md", "snippet": "s"}])
        if request.url.path == "/admin/read-page":
            return httpx.Response(404, json={"error": "missing"})
        if request.url.path == "/admin/write-page":
            return httpx.Response(200, json={"page_id": "p1", "path": "notes/plan.md"})
        return httpx.Response(200, json={"version": "3.6.7"})

    provider, _ = _provider(ok)
    assert _call(provider, "ai_memory_search")[1] == {
        "ok": True, "results": [{"path": "a.md", "snippet": "s"}],
    }
    assert _call(provider, "ai_memory_write")[1]["path"] == "notes/plan.md"
    assert _call(provider, "ai_memory_status")[1] == {"ok": True, "version": "3.6.7"}


# --- Q9 (#30): every tool answers with the result shape ---


def test_an_unknown_tool_returns_a_failure_result() -> None:
    provider, _ = _provider(lambda request: httpx.Response(200, json={}))
    result = json.loads(provider.handle_tool_call("ai_memory_nope", {}))
    assert next(iter(result)) == "error"
    assert result["ok"] is False
    assert result["retry"] is False
    assert result["unavailable"] is False


def test_an_unconfirmed_write_is_a_failure_result() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/read-page":
            return httpx.Response(404, json={"error": "missing"})
        return httpx.Response(200, json={"status": "queued"})

    provider, _ = _provider(handler)
    result = json.loads(
        provider.handle_tool_call("ai_memory_write", {"path": "notes/x", "body": "b"})
    )
    assert next(iter(result)) == "error"
    assert result["ok"] is False
    assert result["unavailable"] is False


def test_a_non_string_body_is_refused_without_a_request() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"page_id": "p1"})

    provider, _ = _provider(handler)
    result = json.loads(
        provider.handle_tool_call("ai_memory_write", {"path": "notes/x", "body": {"a": 1}})
    )
    assert result["ok"] is False
    assert result["retry"] is False
    assert requests == []

