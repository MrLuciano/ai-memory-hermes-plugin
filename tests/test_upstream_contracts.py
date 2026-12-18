"""Regressions for the upstream-contract alignment (issue #24).

Each test here failed before the corresponding fix.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from client import AiMemoryClient
from config import AiMemoryConfig, marker_routing
from provider import AiMemoryProvider

# --- A: register_cli receives an ArgumentParser, not a _SubParsersAction ---


def test_register_cli_accepts_the_object_hermes_passes() -> None:
    """Hermes passes the plugin's own ArgumentParser.

    hermes_cli/main.py::_attach_plugin_cli_command does
    ``plugin_parser = subparsers.add_parser(name); setup_fn(plugin_parser)``,
    so a plugin that calls ``add_parser`` on it raises AttributeError - which
    Hermes swallows, leaving the command with no subcommands.
    """
    import argparse

    from cli import register_cli

    parser = argparse.ArgumentParser(prog="hermes ai-memory")
    register_cli(parser)
    args = parser.parse_args(["status"])
    assert callable(args.func)


# --- B: the marker settings-boundary key set ---


@pytest.mark.parametrize(
    "marker",
    [
        '[handoff]\ndeliver_on_session_start = false\n',
        '[recovery]\ndeliver_on_session_start = true\n',
        "[retrieval]\nmin_relevance = 0.4\n",
        "[retrieval]\ndefault_result_limit = 25\n",
        "[briefing]\ninject_on_subagent_start = true\n",
        "[messaging]\ninbox_notice_on_prompt = true\n",
        # ai-memory 3.7.0 [workstream] keys (marker.rs:1264-1292 at v3.7.5)
        '[workstream]\nselect = "latest"\n',
        "[workstream]\nattach_direct_launches = true\n",
        "[workstream]\nlease_idle_secs = 600\n",
    ],
)
def test_a_boundary_marker_is_not_transparent(tmp_path: Path, marker: str) -> None:
    """A marker that declares any of upstream's boundary keys stops the walk.

    Upstream's declares_more_than_capture (marker.rs:1264-1302 at v3.7.5)
    lists seven quoted and twelve flag keys; we once handled five. A marker
    using one of the others was transparent to us, so the walk continued to a
    parent marker - or found nothing and the session fell back to
    hermes-default.
    """
    from config import resolve_scope

    (tmp_path / ".ai-memory.toml").write_text(marker)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text(
        '[remote "origin"]\n\turl = git@github.com:acme/real.git\n'
    )
    resolved = resolve_scope(str(tmp_path))
    # The marker IS the boundary, so the scope comes from it (or its default),
    # never from a parent directory.
    assert resolved["workspace"] == "default"
    assert resolved["project"] == "acme-real"
    assert resolved["workspace_source"] == "default"
    assert resolved["project_source"] == "derived"


def test_a_boundary_marker_without_scope_authorizes_writes(tmp_path: Path) -> None:
    """The derived project under a boundary marker is authorized.

    Upstream's server applies DEFAULT_WORKSPACE_NAME when the client sends
    no workspace, so the scope is known and writes are allowed. We used to
    leave the workspace unresolved and fail closed, disabling every write for
    a legitimate repository.
    """
    import provider as provider_module

    (tmp_path / ".ai-memory.toml").write_text(
        "[handoff]\ndeliver_on_session_start = false\n"
    )
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text(
        '[remote "origin"]\n\turl = git@github.com:acme/real.git\n'
    )

    class FakeClient:
        def fetch_handoff(self, **kwargs: object) -> None:
            return None

        def search(self, **kwargs: object) -> list[dict[str, object]]:
            return []

        def write_page(self, **kwargs: object) -> dict[str, str]:
            return {"page_id": "p"}

        def send_hook(self, **kwargs: object) -> None:
            return None

        def status(self) -> dict[str, object]:
            return {}

    p = provider_module.AiMemoryProvider(config=AiMemoryConfig(search_scope="project"))
    p._client = FakeClient()
    p.initialize("s", hermes_home=str(tmp_path), cwd=str(tmp_path))
    assert p.scope_diagnostics()["writes_allowed"] is True


# --- C: the batch ack body is read even on a 429 ---


def test_a_429_with_a_partial_ack_is_honoured(tmp_path: Path) -> None:
    """A saturated batch answers 429 with a VALID ack body.

    Upstream documents: "Inspect acknowledgements even on HTTP 429 or a partial
    failure" (docs/external-lifecycle.md). Raising on the status first
    discarded the acknowledgements, so events the server had already stored
    were re-sent on the next drain.
    """
    import spool

    home = str(tmp_path)
    spool_dir = spool.spool_dir(home)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hook":
            raise httpx.ConnectError("refused")
        seen.append(request)
        return httpx.Response(429, json={
            "accepted": 1,
            "accepted_indices": [0],
            "results": [{"index": 0, "outcome": "stored"}],
        })

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    client._spool_dir = spool_dir
    client.send_hook("user-prompt-submit", "s1", {"prompt": "one"})
    client.send_hook("user-prompt-submit", "s1", {"prompt": "two"})

    delivered = client.drain_spool()
    assert delivered == 1
    # The acknowledged event is gone; the unacknowledged one stays.
    assert len(list(spool_dir.glob("*.json"))) == 1


# --- D: a stable ingest_key ---


def test_a_spooled_event_carries_a_stable_ingest_key(tmp_path: Path) -> None:
    """ai-memory dedupes a replay on ingest_key.

    docs/external-lifecycle.md: "Stable retry identity" - the server claims
    the key and the observation in one transaction, so a re-sent spooled
    event is skipped rather than stored twice.
    """
    import spool

    home = str(tmp_path)
    spool_dir = spool.spool_dir(home)
    urls: list[str] = []

    state = {"first": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hook":
            if state["first"]:
                state["first"] = False
                raise httpx.ConnectError("refused")
            return httpx.Response(202, text="queued")
        urls.append(str(request.url))
        return httpx.Response(200, json={"accepted": 0, "results": []})

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    client._spool_dir = spool_dir
    # The first hook fails and is spooled; the next one succeeds and drains.
    client.send_hook("user-prompt-submit", "s1", {"prompt": "one"})
    client.send_hook("user-prompt-submit", "s1", {"prompt": "two"})

    assert urls, "no batch was posted"
    # The batch carries {url, body} items; the key travels in the item's url.
    # The spooled entry holds that same url.
    entries = [json.loads(p.read_text()) for p in spool_dir.glob("*.json")]
    assert entries, "the spool is empty"
    url = entries[0]["url"]
    assert "ingest_key=" in url
    key = url.split("ingest_key=")[1].split("&")[0]
    assert 1 <= len(key) <= 64
    assert all(c.isalnum() or c in "_-" for c in key)


def test_two_events_get_different_ingest_keys(tmp_path: Path) -> None:
    """Distinct events must not collide on the key."""
    import spool

    home = str(tmp_path)
    spool_dir = spool.spool_dir(home)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hook":
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"accepted": 0, "results": []})

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    client._spool_dir = spool_dir
    client.send_hook("user-prompt-submit", "s1", {"prompt": "one"})
    client.send_hook("user-prompt-submit", "s1", {"prompt": "two"})
    keys = set()
    for path in spool_dir.glob("*.json"):
        entry = json.loads(path.read_text())
        keys.add(entry["url"].split("ingest_key=")[1].split("&")[0])
    assert len(keys) == 2


def _spooled_keys(spool_dir: Path) -> list[str]:
    keys = []
    for path in sorted(spool_dir.glob("*.json")):
        entry = json.loads(path.read_text())
        keys.append(entry["url"].split("ingest_key=")[1].split("&")[0])
    return keys


def test_a_new_client_does_not_repeat_an_earlier_key(tmp_path: Path) -> None:
    """A session resumed in a new process must not reuse a key.

    The server keeps ingest keys for 30 days (ops.rs:3969), so a key
    derived from the session and a per-client counter made a resumed
    session's first prompt look like a replay of the original's.
    """
    import spool

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    keys: list[str] = []
    for index in range(2):
        spool_dir = spool.spool_dir(str(tmp_path / f"home{index}"))
        client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
        client._transport = httpx.MockTransport(handler)
        client._spool_dir = spool_dir
        client.send_hook("user-prompt-submit", "s1", {"prompt": "same"})
        keys.extend(_spooled_keys(spool_dir))
    assert len(keys) == 2
    assert keys[0] != keys[1]


def test_a_replayed_event_keeps_its_key(tmp_path: Path) -> None:
    """The drain re-sends the spooled URL, so the key does not change."""
    import spool

    spool_dir = spool.spool_dir(str(tmp_path))
    batches: list[dict[str, object]] = []
    state = {"fail": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hook":
            if state["fail"]:
                raise httpx.ConnectError("refused")
            return httpx.Response(202, text="queued")
        batches.append(json.loads(request.content))
        return httpx.Response(200, json={"accepted": 0, "results": []})

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    client._spool_dir = spool_dir
    client.send_hook("user-prompt-submit", "s1", {"prompt": "one"})
    spooled = _spooled_keys(spool_dir)
    assert len(spooled) == 1
    state["fail"] = False
    client.send_hook("user-prompt-submit", "s1", {"prompt": "two"})
    assert batches, "no batch was posted"
    sent = json.dumps(batches)
    assert spooled[0] in sent


# --- E: the marker's routing params are forwarded ---


def test_marker_routing_reads_the_delivery_flags(tmp_path: Path) -> None:
    """The delivery flags are section-scoped, as upstream reads them.

    The handoff flag is looked for everywhere OUTSIDE [recovery]
    (hook_capture.rs:850-854), so a [recovery] block cannot disable
    handoffs; the recovery flag is read INSIDE [recovery], so only a
    [recovery] block can disable recovery.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".ai-memory.toml").write_text(
        "[recovery]\ndeliver_on_session_start = false\n"
    )
    routing = marker_routing(str(repo))
    assert routing["recovery"] == "0"
    # A [recovery] block alone says nothing about handoffs.
    assert "handoff" not in routing


def test_marker_routing_reads_the_handoff_section(tmp_path: Path) -> None:
    """``[handoff] deliver_on_session_start = false`` turns handoffs off."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".ai-memory.toml").write_text(
        "[handoff]\ndeliver_on_session_start = false\n"
        "[recovery]\ndeliver_on_session_start = true\n"
    )
    routing = marker_routing(str(repo))
    assert routing["handoff"] == "0"
    assert routing["recovery"] == "1"


def test_marker_routing_from_a_subdirectory(tmp_path: Path) -> None:
    """Routing comes from the marker the walk found, not from ``cwd``.

    A capture-only marker in the subdirectory is transparent to the walk, so
    the repository root's settings still apply there.
    """
    repo = tmp_path / "repo"
    sub = repo / "src" / "pkg"
    sub.mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (repo / ".ai-memory.toml").write_text(
        'project = "demo"\nproject_strategy = "fixed"\n'
        "[handoff]\ndeliver_on_session_start = false\n"
    )
    (sub / ".ai-memory.toml").write_text("[capture]\n")
    at_root = marker_routing(str(repo))
    assert at_root["project_strategy"] == "fixed"
    assert at_root["handoff"] == "0"
    assert marker_routing(str(sub)) == at_root


def test_marker_routing_does_not_forward_a_falsy_briefing(tmp_path: Path) -> None:
    """The server reads the briefing flag truthily (1/true/yes/on).

    Forwarding "off" would make the server treat it as ENABLED.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".ai-memory.toml").write_text(
        '[briefing]\ninject_on_session_start = "off"\n'
    )
    assert "briefing" not in marker_routing(str(repo))

    (repo / ".ai-memory.toml").write_text(
        '[briefing]\ninject_on_session_start = "true"\n'
    )
    assert marker_routing(str(repo))["briefing"] == "true"


def test_the_hook_request_forwards_the_routing_params(tmp_path: Path) -> None:
    """The hook request sends the marker's routing params."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".ai-memory.toml").write_text(
        'workspace = "acme"\n'
        'project = "app"\n'
        'project_strategy = "repo-root"\n'
        "[retrieval]\nmin_relevance = 0.4\n"
    )
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(202, text="queued")

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    client.send_hook("user-prompt-submit", "s1", {"prompt": "x"}, cwd=str(repo))
    assert seen["project_strategy"] == "repo-root"
    assert seen["min_relevance"] == "0.4"


# --- F: snippets are injected as plain text ---


def test_a_search_snippet_is_injected_as_plain_text() -> None:
    """ai-memory serves snippets as HTML.

    The FTS highlight markers become <mark>/</mark> and the page text is
    HTML-escaped. Injecting that verbatim showed the model raw markup.
    """
    out = AiMemoryProvider._format_recall([
        {"title": "T", "path": "p.md",
         "snippet": "a <mark>hit</mark> &amp; a &lt;tag&gt;"},
    ])
    assert "<mark>" not in out
    assert "&amp;" not in out
    assert "hit & a <tag>" in out
