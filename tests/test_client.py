from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any
from unittest.mock import ANY, MagicMock

import httpx
import pytest
from client import (
    FAILURE_THRESHOLD,
    HOOK_TIMEOUT,
    SEARCH_TIMEOUT,
    SESSION_END_TIMEOUT,
    AiMemoryClient,
)
from config import AiMemoryConfig


@pytest.fixture
def client() -> AiMemoryClient:
    return AiMemoryClient(
        AiMemoryConfig(
            server_url="http://localhost:49374",
            auth_token="test-token",
        )
    )


def test_client_search_success(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/admin/search"
        assert request.headers["Authorization"] == "Bearer test-token"
        assert dict(request.url.params) == {
            "q": "test query",
            "limit": "3",
            "workspace": "hermes",
            "project": "hermes-test",
        }
        return httpx.Response(200, json=[{"path": "test.md"}])

    client._transport = httpx.MockTransport(handler)
    results = client.search("test query", workspace="hermes", project="hermes-test", limit=3)
    assert len(results) == 1
    assert results[0]["path"] == "test.md"


def test_client_search_raises_on_http_error(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    client._transport = httpx.MockTransport(handler)
    with pytest.raises(httpx.HTTPStatusError):
        client.search("test query")


def test_client_write_page_success(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        body = json.loads(request.content)
        assert body["path"] == "notes/test.md"
        assert body["body"] == "# Hello"
        return httpx.Response(200, json={"ok": True, "path": "notes/test.md"})

    client._transport = httpx.MockTransport(handler)
    result = client.write_page(
        "notes/test.md", "# Hello", workspace="hermes", project="hermes-test"
    )
    assert result["ok"] is True


def test_client_write_page_with_tags(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["tags"] == ["test", "docs"]
        return httpx.Response(200, json={"ok": True})

    client._transport = httpx.MockTransport(handler)
    result = client.write_page(
        "notes/test.md",
        "# Hello",
        tags=["test", "docs"],
        workspace="hermes",
        project="hermes-test",
    )
    assert result["ok"] is True


def test_client_write_page_always_sends_required_scope(client: AiMemoryClient) -> None:
    # Upstream declares workspace/project as required strings, so both must
    # be present even when the caller passes them positionally-empty.
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["workspace"] == "hermes"
        assert body["project"] == "hermes-test"
        return httpx.Response(200, json={"ok": True})

    client._transport = httpx.MockTransport(handler)
    client.write_page("notes/test.md", "# Hello", workspace="hermes", project="hermes-test")


@pytest.mark.parametrize(
    ("workspace", "project"),
    [("", "hermes-test"), ("hermes", ""), ("", ""), ("   ", "hermes-test")],
)
def test_client_write_page_rejects_missing_scope(
    client: AiMemoryClient, workspace: str, project: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - must not run
        raise AssertionError("write_page must not hit the wire without a scope")

    client._transport = httpx.MockTransport(handler)
    with pytest.raises(ValueError, match="workspace and project"):
        client.write_page("notes/test.md", "# Hello", workspace=workspace, project=project)


def test_client_status_success(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "pages": 10})

    client._transport = httpx.MockTransport(handler)
    result = client.status()
    assert result["ok"] is True
    assert result["pages"] == 10


def test_client_status_raises_on_connection_error(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client._transport = httpx.MockTransport(handler)
    with pytest.raises(httpx.ConnectError):
        client.status()


def test_client_send_hook(client: AiMemoryClient) -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"ok": True})

    client._transport = httpx.MockTransport(handler)
    client.send_hook(
        event="user-prompt",
        session_id="test-session",
        payload={"user": "hello", "assistant": "hi"},
        workspace="hermes",
        project="hermes-test",
    )
    assert len(sent) == 1
    assert "event=user-prompt" in str(sent[0].url)


def test_client_send_hook_does_not_raise(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client._transport = httpx.MockTransport(handler)
    client.send_hook("user-prompt", "test-session")


def test_client_fetch_handoff_returns_summary(client: AiMemoryClient) -> None:
    # ai-memory 3.x (verified against 3.6.7) serves the handoff as markdown.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="  Continue working on X  ")

    client._transport = httpx.MockTransport(handler)
    result = client.fetch_handoff()
    assert result == "Continue working on X"


def test_client_fetch_handoff_returns_none_on_404(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    client._transport = httpx.MockTransport(handler)
    result = client.fetch_handoff()
    assert result is None


def test_client_fetch_handoff_raises_on_500(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    client._transport = httpx.MockTransport(handler)
    with pytest.raises(httpx.HTTPStatusError):
        client.fetch_handoff()


def _briefing_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker: str
) -> Path:
    home = tmp_path / "home"
    repo = home / "repo"
    repo.mkdir(parents=True)
    (repo / ".ai-memory.toml").write_text(marker, encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return repo


def test_client_fetch_handoff_forwards_briefing_opt_in(
    client: AiMemoryClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _briefing_repo(
        tmp_path,
        monkeypatch,
        "[briefing]\ninject_on_session_start = true\nmax_chars = 6000\n",
    )
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(200, text="brief")

    client._transport = httpx.MockTransport(handler)
    result = client.fetch_handoff(
        cwd=str(repo), workspace="custom-ws", project="custom-proj"
    )
    assert result == "brief"
    assert seen == {
        "agent": "hermes",
        "cwd": str(repo),
        "briefing": "true",
        "briefing_budget": "6000",
        "workspace": "custom-ws",
        "project": "custom-proj",
    }


def test_client_fetch_handoff_omits_briefing_without_opt_in(
    client: AiMemoryClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _briefing_repo(tmp_path, monkeypatch, 'workspace = "acme"\n')
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(200, text="handoff")

    client._transport = httpx.MockTransport(handler)
    client.fetch_handoff(cwd=str(repo))
    assert seen["cwd"] == str(repo)
    assert "briefing" not in seen
    assert "briefing_budget" not in seen


def test_client_fetch_handoff_treats_falsy_opt_in_as_absent(
    client: AiMemoryClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _briefing_repo(
        tmp_path, monkeypatch, '[briefing]\ninject_on_session_start = "off"\n'
    )
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(200, text="handoff")

    client._transport = httpx.MockTransport(handler)
    client.fetch_handoff(cwd=str(repo))
    assert "briefing" not in seen


def test_client_no_auth_header_when_no_token() -> None:
    client = AiMemoryClient(AiMemoryConfig(server_url="http://localhost:49374"))
    assert "authorization" not in client._client.headers


def test_client_search_passes_workspace_project(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["workspace"] == "custom-ws"
        assert request.url.params["project"] == "custom-proj"
        return httpx.Response(200, json=[])

    client._transport = httpx.MockTransport(handler)
    client.search("q", workspace="custom-ws", project="custom-proj")


def _ok_response(json_data: object) -> httpx.Response:
    return httpx.Response(
        200,
        json=json_data,
        request=httpx.Request("GET", "http://test"),
    )


def test_client_search_uses_search_timeout(client: AiMemoryClient) -> None:
    client._request = MagicMock()
    client._request.return_value = _ok_response([])
    client.search("test query")
    client._request.assert_called_once_with(
        "GET",
        "/admin/search",
        params={"q": "test query", "limit": 3},
        timeout=SEARCH_TIMEOUT,
    )


def test_client_search_timeout_stays_under_hermes_prefetch_bound() -> None:
    # Hermes abandons a provider prefetch after 8s
    # (agent/memory_manager.py:42), so the search budget must sit below it.
    assert SEARCH_TIMEOUT < 8.0
    # Session end is not a prefetch and keeps its longer write budget.
    assert SESSION_END_TIMEOUT > SEARCH_TIMEOUT


def test_client_send_hook_uses_hook_timeout(client: AiMemoryClient) -> None:
    client._request = MagicMock()
    client._request.return_value = _ok_response({"ok": True})
    client.send_hook("user-prompt", "test-session")
    client._request.assert_called_once_with(
        "POST", "/hook", params=ANY, json=ANY, timeout=HOOK_TIMEOUT
    )


def test_client_search_handles_non_dict_response(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=["not", "a", "dict"])

    client._transport = httpx.MockTransport(handler)
    results = client.search("test query")
    assert results == []


def test_client_search_normalizes_legacy_envelope_and_applies_limit(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [{"path": "first.md"}, "invalid", {"path": "second.md"}],
            },
        )

    client._transport = httpx.MockTransport(handler)
    assert client.search("test query", limit=1) == [{"path": "first.md"}]


def test_client_write_page_with_tier_and_pinned(client: AiMemoryClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["tier"] == "semantic"
        assert body["pinned"] is True
        return httpx.Response(200, json={"ok": True})

    client._transport = httpx.MockTransport(handler)
    result = client.write_page(
        "notes/test.md",
        "# Hello",
        tier="semantic",
        pinned=True,
        workspace="hermes",
        project="hermes-test",
    )
    assert result["ok"] is True


def test_client_send_hook_passes_cwd(client: AiMemoryClient) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    client._transport = httpx.MockTransport(handler)
    client.send_hook("user-prompt-submit", "test-session", cwd="/repo/app")
    assert seen[0].url.params["cwd"] == "/repo/app"


def test_client_send_hook_timeout_override(client: AiMemoryClient) -> None:
    client._request = MagicMock()
    client._request.return_value = _ok_response({"ok": True})
    client.send_hook("session-end", "test-session", timeout=SESSION_END_TIMEOUT)
    assert client._request.call_args.kwargs["timeout"] == SESSION_END_TIMEOUT


def test_client_pauses_after_repeated_transport_failures(client: AiMemoryClient) -> None:
    """A server that is down must not cost a timeout on every single turn."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client._transport = httpx.MockTransport(handler)
    for _ in range(FAILURE_THRESHOLD):
        with pytest.raises(httpx.ConnectError):
            client.status()

    assert "ConnectError" in client.last_failure()
    with pytest.raises(RuntimeError, match="paused"):
        client.status()


def test_client_clears_failure_state_after_a_successful_request(
    client: AiMemoryClient,
) -> None:
    def failing(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client._transport = httpx.MockTransport(failing)
    with pytest.raises(httpx.ConnectError):
        client.status()

    client._transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    client.status()
    assert client.last_failure() == ""


def test_client_send_hook_is_dropped_while_paused(client: AiMemoryClient) -> None:
    """While paused, a hook is dropped instead of paying the timeout again."""

    def failing(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client._transport = httpx.MockTransport(failing)
    for _ in range(FAILURE_THRESHOLD):
        client.send_hook("user-prompt-submit", "test-session")

    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"ok": True})

    client._transport = httpx.MockTransport(handler)
    client.send_hook("user-prompt-submit", "test-session")
    assert calls == []


# --- Canonical page paths: one live page per fact ---


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("_rules/x", "_rules/x.md"),
        ("_rules/x.md", "_rules/x.md"),
        ("_rules/x.MD", "_rules/x.MD"),
        ("_rules\\x", "_rules/x.md"),
        ("./_rules/x", "_rules/x.md"),
        ("././_rules/x", "_rules/x.md"),
        ("_rules//x", "_rules/x.md"),
        ("/_rules/x", "_rules/x.md"),
        ("//_rules/./x", "_rules/x.md"),
        ("  gotchas/y  ", "gotchas/y.md"),
        # The mirror path is already canonical and must not move.
        ("hermes-memory/memory.md", "hermes-memory/memory.md"),
        ("hermes-memory/user.md", "hermes-memory/user.md"),
    ],
)
def test_normalise_page_path(raw: str, canonical: str) -> None:
    from client import normalise_page_path

    assert normalise_page_path(raw) == canonical


@pytest.mark.parametrize(
    "raw", ["", "   ", "/", "./", "../x", "a/../b", "a\\..\\b", "C:/x", "c:\\x"]
)
def test_normalise_page_path_rejects(raw: str) -> None:
    from client import normalise_page_path

    with pytest.raises(ValueError):
        normalise_page_path(raw)


def test_write_page_posts_the_canonical_path() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"page_id": "p1", "path": "_rules/x.md"})

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    result = client.write_page("./_rules\\x", "body", workspace="w", project="p")
    assert seen[0]["path"] == "_rules/x.md"
    assert result["path"] == "_rules/x.md"


def test_write_page_reports_the_canonical_path_without_a_server_echo() -> None:
    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"page_id": "p1"})
    )
    assert client.write_page("x", "body", workspace="w", project="p")["path"] == "x.md"


def test_write_page_rejects_an_escaping_path_without_a_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may be sent")

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    with pytest.raises(ValueError):
        client.write_page("../outside", "body", workspace="w", project="p")


# --- Verified writes: pin preservation, no-op skip, timeout recovery ---


class _FakeWiki:
    """A minimal /admin/read-page + /admin/write-page server with one page."""

    def __init__(self, page: dict[str, object] | None = None) -> None:
        self.page = page
        self.writes: list[dict[str, object]] = []
        self.reads = 0
        self.fail_read = False
        self.timeouts = 0  # write timeouts to raise before answering
        self.land_on_timeout = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/read-page":
            self.reads += 1
            assert request.url.params["workspace"] == "w"
            assert request.url.params["project"] == "p"
            if self.fail_read:
                raise httpx.ConnectError("read refused")
            if self.page is None:
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(200, json=self.page)
        if request.url.path == "/admin/write-page":
            payload = json.loads(request.content)
            self.writes.append(payload)
            if self.timeouts:
                self.timeouts -= 1
                if self.land_on_timeout:
                    self._store(payload)
                raise httpx.ReadTimeout("write timed out")
            self._store(payload)
            return httpx.Response(200, json={"page_id": "p1", "path": payload["path"]})
        raise AssertionError(f"unexpected request {request.url}")

    def _store(self, payload: dict[str, object]) -> None:
        frontmatter: dict[str, object] = {"tier": payload.get("tier", "semantic")}
        if payload.get("tags"):
            frontmatter["tags"] = payload["tags"]
        if payload.get("pinned"):
            frontmatter["pinned"] = True
        self.page = {
            "path": payload["path"], "workspace": "w", "project": "p",
            "title": None, "body": payload["body"], "frontmatter": frontmatter,
        }


def _wiki_client(wiki: _FakeWiki) -> AiMemoryClient:
    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(wiki)
    return client


def _page(body: str, **frontmatter: object) -> dict[str, object]:
    return {"path": "x.md", "workspace": "w", "project": "p", "title": None,
            "body": body, "frontmatter": {"tier": "semantic", **frontmatter}}


def test_a_new_page_is_written_and_reported_as_new() -> None:
    wiki = _FakeWiki()
    result = _wiki_client(wiki).write_page("x", "body", workspace="w", project="p")
    assert len(wiki.writes) == 1
    assert "pinned" not in wiki.writes[0]
    assert result["existed"] is False
    assert "previous_chars" not in result
    assert result["page_id"] == "p1"


def test_a_pinned_page_keeps_its_pin_on_rewrite() -> None:
    """ai-memory removes a pin a write does not resend (wiki.rs:4510-4513)."""
    wiki = _FakeWiki(_page("old body", pinned=True))
    result = _wiki_client(wiki).write_page("x", "new body", workspace="w", project="p")
    assert wiki.writes[0]["pinned"] is True
    assert result["existed"] is True
    assert result["previous_chars"] == len("old body")


def test_a_pin_declared_in_the_body_frontmatter_is_sent() -> None:
    wiki = _FakeWiki()
    body = "---\ntitle: Rule\npinned: true\n---\n# Rule\n"
    _wiki_client(wiki).write_page("x", body, workspace="w", project="p")
    assert wiki.writes[0]["pinned"] is True


def test_a_body_pin_is_ignored_when_not_honoured() -> None:
    """The model's tool write cannot pin a page through its body (#30)."""
    wiki = _FakeWiki()
    body = "---\ntitle: Rule\npinned: true\n---\n# Rule\n"
    _wiki_client(wiki).write_page("x", body, workspace="w", project="p", honour_body_pin=False)
    assert "pinned" not in wiki.writes[0]


def test_a_live_pin_survives_when_the_body_pin_is_not_honoured() -> None:
    wiki = _FakeWiki(_page("old body", pinned=True))
    _wiki_client(wiki).write_page(
        "x", "new body", workspace="w", project="p", honour_body_pin=False
    )
    assert wiki.writes[0]["pinned"] is True


@pytest.mark.parametrize(
    "body",
    [
        "# Rule\npinned: true\n",  # not in a frontmatter block
        "---\npinned: false\n---\n",
        "---\ntitle: x\n",  # unterminated block
    ],
)
def test_no_pin_without_a_frontmatter_declaration(body: str) -> None:
    wiki = _FakeWiki()
    _wiki_client(wiki).write_page("x", body, workspace="w", project="p")
    assert "pinned" not in wiki.writes[0]


def test_an_identical_write_is_skipped() -> None:
    wiki = _FakeWiki(_page("same body\n", tags=["a"]))
    result = _wiki_client(wiki).write_page("x", "same body", tags=["a"], workspace="w",
                                           project="p")
    assert wiki.writes == []
    assert result == {"ok": True, "path": "x.md", "unchanged": True, "existed": True,
                      "previous_chars": len("same body\n")}


def test_an_identical_pinned_page_is_skipped_without_unpinning() -> None:
    wiki = _FakeWiki(_page("same", pinned=True))
    result = _wiki_client(wiki).write_page("x", "same", workspace="w", project="p")
    assert wiki.writes == []
    assert result["unchanged"] is True


@pytest.mark.parametrize(
    ("kwargs", "frontmatter"),
    [
        ({"tags": ["b"]}, {"tags": ["a"]}),  # tags-only change
        ({}, {"tags": ["a"]}),  # tags removed
        ({"tier": "episodic"}, {}),  # tier-only change
        ({"pinned": True}, {}),  # newly pinned
    ],
)
def test_a_metadata_only_change_is_still_written(
    kwargs: dict[str, Any], frontmatter: dict[str, object]
) -> None:
    """The skip must not swallow a change the server would store."""
    wiki = _FakeWiki(_page("same", **frontmatter))
    result = _wiki_client(wiki).write_page("x", "same", workspace="w", project="p", **kwargs)
    assert len(wiki.writes) == 1
    assert "unchanged" not in result


def test_a_failed_read_does_not_block_the_write() -> None:
    wiki = _FakeWiki(_page("old", pinned=True))
    wiki.fail_read = True
    result = _wiki_client(wiki).write_page("x", "new", workspace="w", project="p")
    assert len(wiki.writes) == 1
    # Unknown, not "absent": the result does not claim the page was new.
    assert "existed" not in result
    assert result["page_id"] == "p1"


def test_a_read_error_status_does_not_block_the_write() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/read-page":
            return httpx.Response(500, json={"error": "disk"})
        return httpx.Response(200, json={"page_id": "p1", "path": "x.md"})

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    assert client.write_page("x", "b", workspace="w", project="p")["page_id"] == "p1"


def test_a_timed_out_write_that_landed_is_reported_as_written() -> None:
    wiki = _FakeWiki()
    wiki.timeouts = 1
    wiki.land_on_timeout = True
    result = _wiki_client(wiki).write_page("x", "body", workspace="w", project="p")
    assert len(wiki.writes) == 1  # no resend
    assert result["ok"] is True
    assert result["recovered_after_timeout"] is True
    assert result["path"] == "x.md"


def test_a_timed_out_write_that_was_lost_is_resent_once_in_full() -> None:
    wiki = _FakeWiki()
    wiki.timeouts = 1
    result = _wiki_client(wiki).write_page("x", "body", tags=["t"], pinned=True,
                                           workspace="w", project="p")
    assert len(wiki.writes) == 2
    assert wiki.writes[0] == wiki.writes[1]
    assert result["page_id"] == "p1"


def test_a_write_that_times_out_twice_raises() -> None:
    wiki = _FakeWiki()
    wiki.timeouts = 2
    with pytest.raises(httpx.TimeoutException):
        _wiki_client(wiki).write_page("x", "body", workspace="w", project="p")
    assert len(wiki.writes) == 2


def test_read_page_returns_none_for_a_missing_page() -> None:
    wiki = _FakeWiki()
    assert _wiki_client(wiki).read_page("x.md", "w", "p") is None


# --- #27: tags shape, advisory reads, bounded timeout recovery ---


@pytest.mark.parametrize(
    ("tags", "sent"),
    [
        ("deploy", ["deploy"]),
        (["a", 3, "", "b", None], ["a", "b"]),
        (("x",), ["x"]),
        ({"a": 1}, None),
        ("   ", None),
    ],
)
def test_tags_are_coerced_to_a_list_of_strings(tags: object, sent: list[str] | None) -> None:
    """A model that sends tags="deploy" must not get one tag per character."""
    wiki = _FakeWiki()
    _wiki_client(wiki).write_page("x", "b", tags=tags, workspace="w", project="p")
    assert wiki.writes[0].get("tags") == sent


def test_failed_reads_do_not_trip_the_breaker() -> None:
    """Against a down server each write is one failure, not two (read + write).

    With the read counted, the client paused on the second write of a turn.
    """
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    for _ in range(2):
        with pytest.raises(httpx.ConnectError):
            client.write_page("x", "b", workspace="w", project="p")
    assert client._consecutive_failures == 2
    assert client.last_failure() == ""


def test_a_read_does_not_clear_a_write_failure() -> None:
    """A successful advisory read must not reset the count the writes built up."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/read-page":
            return httpx.Response(404, json={"error": "missing"})
        raise httpx.ConnectError("write refused")

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    for _ in range(3):
        with pytest.raises(httpx.ConnectError):
            client.write_page("x", "b", workspace="w", project="p")
    assert client.last_failure().startswith("ConnectError")


def test_a_timeout_with_an_unreadable_page_is_not_resent() -> None:
    """Neither the write nor the read answered: resending would only cost another 10s."""
    posts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/read-page":
            if posts:
                raise httpx.ReadTimeout("read timed out")
            return httpx.Response(404, json={"error": "missing"})
        posts.append(1)
        raise httpx.ReadTimeout("write timed out")

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    with pytest.raises(httpx.TimeoutException):
        client.write_page("x", "b", workspace="w", project="p")
    assert len(posts) == 1


def test_a_timeout_with_the_page_known_absent_is_resent_once() -> None:
    wiki = _FakeWiki()
    wiki.timeouts = 1
    result = _wiki_client(wiki).write_page("x", "b", workspace="w", project="p")
    assert len(wiki.writes) == 2
    assert result["page_id"] == "p1"


# --- #27 finding 1: the timeout read-back checks the whole page state ---


@pytest.mark.parametrize(
    ("kwargs", "frontmatter"),
    [
        ({"tags": ["a", "b"]}, {"tags": ["a"]}),
        ({"tier": "episodic"}, {}),
        ({"pinned": True}, {}),
    ],
)
def test_a_lost_metadata_only_write_is_resent(
    kwargs: dict[str, Any], frontmatter: dict[str, object]
) -> None:
    """Same body, new tags/tier/pin, POST lost: the body match alone is not success."""
    wiki = _FakeWiki(_page("same", **frontmatter))
    wiki.timeouts = 1
    result = _wiki_client(wiki).write_page("x", "same", workspace="w", project="p", **kwargs)
    assert len(wiki.writes) == 2
    assert "recovered_after_timeout" not in result
    assert result["page_id"] == "p1"


def test_a_landed_metadata_only_write_is_recovered() -> None:
    wiki = _FakeWiki(_page("same", tags=["a"]))
    wiki.timeouts = 1
    wiki.land_on_timeout = True
    result = _wiki_client(wiki).write_page("x", "same", tags=["a", "b"], workspace="w",
                                           project="p")
    assert len(wiki.writes) == 1
    assert result["recovered_after_timeout"] is True


# --- #27 finding 2: a page saved before canonical paths is updated in place ---


class _TwoPageWiki(_FakeWiki):
    """A wiki keyed by path, to hold a legacy page next to the canonical one."""

    def __init__(self, pages: dict[str, dict[str, object]]) -> None:
        super().__init__()
        self.pages = pages
        self.read_paths: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/read-page":
            path = request.url.params["path"]
            self.read_paths.append(path)
            if self.fail_read:
                raise httpx.ConnectError("read refused")
            page = self.pages.get(path)
            if page is None:
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(200, json=page)
        payload = json.loads(request.content)
        self.writes.append(payload)
        return httpx.Response(200, json={"page_id": "p1", "path": payload["path"]})


def test_a_legacy_page_without_md_is_updated_in_place() -> None:
    wiki = _TwoPageWiki({"_rules/x": _page("old rule", pinned=True)})
    result = _wiki_client(wiki).write_page("_rules/x", "new rule", workspace="w", project="p")
    assert wiki.read_paths == ["_rules/x.md", "_rules/x"]
    assert wiki.writes[0]["path"] == "_rules/x"
    assert wiki.writes[0]["pinned"] is True  # the legacy page's pin is kept too
    assert result["path"] == "_rules/x"
    assert result["existed"] is True
    assert result["previous_chars"] == len("old rule")


def test_a_legacy_page_holding_the_same_state_is_skipped() -> None:
    wiki = _TwoPageWiki({"_rules/x": _page("same")})
    result = _wiki_client(wiki).write_page("_rules/x", "same", workspace="w", project="p")
    assert wiki.writes == []
    assert result["unchanged"] is True
    assert result["path"] == "_rules/x"


def test_a_new_page_goes_to_the_canonical_path() -> None:
    wiki = _TwoPageWiki({})
    result = _wiki_client(wiki).write_page("_rules/x", "rule", workspace="w", project="p")
    assert wiki.read_paths == ["_rules/x.md", "_rules/x"]
    assert wiki.writes[0]["path"] == "_rules/x.md"
    assert result["existed"] is False


def test_the_canonical_page_wins_over_a_legacy_one() -> None:
    wiki = _TwoPageWiki({"_rules/x.md": _page("canonical"), "_rules/x": _page("legacy")})
    _wiki_client(wiki).write_page("_rules/x", "rule", workspace="w", project="p")
    assert wiki.read_paths == ["_rules/x.md"]
    assert wiki.writes[0]["path"] == "_rules/x.md"


@pytest.mark.parametrize("path", ["_rules/x.md", "hermes-memory/memory.md"])
def test_an_md_path_never_probes_a_legacy_spelling(path: str) -> None:
    wiki = _TwoPageWiki({})
    _wiki_client(wiki).write_page(path, "rule", workspace="w", project="p")
    assert wiki.read_paths == [path]
    assert wiki.writes[0]["path"] == path


def test_a_failed_read_keeps_the_canonical_path() -> None:
    wiki = _TwoPageWiki({"_rules/x": _page("legacy")})
    wiki.fail_read = True
    result = _wiki_client(wiki).write_page("_rules/x", "rule", workspace="w", project="p")
    assert wiki.read_paths == ["_rules/x.md"]
    assert wiki.writes[0]["path"] == "_rules/x.md"
    assert "existed" not in result


# --- #27 finding 4: writes to one page are serialised ---


class _SlowFirstWrite(_FakeWiki):
    """Holds the first POST until released, so a second write can race it."""

    def __init__(self, page: dict[str, object] | None) -> None:
        super().__init__(page)
        self.in_post = threading.Event()
        self.release = threading.Event()
        self._first = True
        self._guard = threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/write-page":
            with self._guard:
                first, self._first = self._first, False
            if first:
                self.in_post.set()
                assert self.release.wait(5)
        return super().__call__(request)


def test_a_second_write_waits_instead_of_skipping_on_stale_state() -> None:
    """Page holds A; write B is in flight; write A must not be skipped as unchanged.

    Unlocked, the second write read A, judged itself a no-op and returned;
    B then landed, and the newest content (A) was lost.
    """
    wiki = _SlowFirstWrite(_page("A"))
    client = _wiki_client(wiki)
    results: dict[str, dict[str, Any]] = {}

    first = threading.Thread(
        target=lambda: results.__setitem__(
            "B", client.write_page("x", "B", workspace="w", project="p"))
    )
    second = threading.Thread(
        target=lambda: results.__setitem__(
            "A", client.write_page("x", "A", workspace="w", project="p"))
    )
    first.start()
    assert wiki.in_post.wait(5)
    second.start()
    second.join(0.3)
    assert second.is_alive(), "the second write must wait for the first"
    wiki.release.set()
    first.join(5)
    second.join(5)

    assert "unchanged" not in results["A"]
    assert wiki.page is not None and wiki.page["body"] == "A"
    assert [w["body"] for w in wiki.writes] == ["B", "A"]


def test_a_write_to_another_page_is_not_blocked() -> None:
    wiki = _SlowFirstWrite(None)
    client = _wiki_client(wiki)
    blocked = threading.Thread(
        target=lambda: client.write_page("x", "B", workspace="w", project="p")
    )
    blocked.start()
    assert wiki.in_post.wait(5)
    # Same client, different page: completes while x is held.
    assert client.write_page("y", "C", workspace="w", project="p")["page_id"] == "p1"
    wiki.release.set()
    blocked.join(5)


def test_both_spellings_of_a_page_share_one_lock() -> None:
    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    assert client._page_lock("w", "p", "x.md") is client._page_lock("w", "p", "x.md")
    assert client._page_lock("w", "p", "x.md") is not client._page_lock("w", "p", "y.md")
    assert client._page_lock("w", "p", "x.md") is not client._page_lock("w", "q", "x.md")


# --- #27 finding 7: an explicit pinned=False unpins ---


def test_an_explicit_unpin_is_sent_and_not_skipped() -> None:
    wiki = _FakeWiki(_page("same", pinned=True))
    result = _wiki_client(wiki).write_page("x", "same", pinned=False, workspace="w",
                                           project="p")
    assert len(wiki.writes) == 1
    assert "pinned" not in wiki.writes[0]
    assert "unchanged" not in result


def test_an_explicit_unpin_overrides_a_body_declaration() -> None:
    wiki = _FakeWiki()
    _wiki_client(wiki).write_page("x", "---\npinned: true\n---\nbody", pinned=False,
                                  workspace="w", project="p")
    assert "pinned" not in wiki.writes[0]


def test_the_default_keeps_the_live_pin() -> None:
    wiki = _FakeWiki(_page("old", pinned=True))
    _wiki_client(wiki).write_page("x", "new", workspace="w", project="p")
    assert wiki.writes[0]["pinned"] is True


# --- S7 (#30): a token over plain http to a remote host ---


@pytest.mark.parametrize(
    ("url", "warned"),
    [
        ("http://memory.example.com:49374", True),
        ("http://10.0.0.5:49374", True),
        ("http://127.0.0.1:49374", False),
        ("http://localhost:49374", False),
        ("http://[::1]:49374", False),
        ("https://memory.example.com", False),
    ],
)
def test_a_cleartext_token_to_a_remote_host_is_warned(
    caplog: pytest.LogCaptureFixture, url: str, warned: bool
) -> None:
    with caplog.at_level("WARNING"):
        AiMemoryClient(AiMemoryConfig(server_url=url, auth_token="t0ken"))
    messages = [r.getMessage() for r in caplog.records if "unencrypted" in r.getMessage()]
    assert bool(messages) is warned
    assert all("t0ken" not in m for m in messages)


def test_no_warning_without_a_token(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING"):
        AiMemoryClient(AiMemoryConfig(server_url="http://memory.example.com"))
    assert not [r for r in caplog.records if "unencrypted" in r.getMessage()]

