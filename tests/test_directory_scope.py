"""Filesystem/provider integration using temporary markers and an HTTP mock only."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from client import AiMemoryClient
from config import AiMemoryConfig, get_config_schema, load_config, save_config
from provider import AiMemoryProvider


@pytest.fixture
def http_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[AiMemoryProvider, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/handoff":
            return httpx.Response(404)
        if request.url.path == "/admin/search":
            return httpx.Response(200, json=[{"snippet": "mock recall"}])
        return httpx.Response(200, json={"ok": True})

    def factory(config: AiMemoryConfig) -> AiMemoryClient:
        client = AiMemoryClient(config)
        client._transport = httpx.MockTransport(handler)
        return client

    monkeypatch.setattr("provider.AiMemoryClient", factory)
    return AiMemoryProvider(), requests


@pytest.mark.parametrize("mode", ["global", "project"])
def test_search_scope_config_roundtrip(tmp_path: Path, mode: str) -> None:
    config = AiMemoryConfig(search_scope=mode)
    assert config.search_scope == mode
    save_config({"search_scope": mode}, str(tmp_path))
    assert load_config(str(tmp_path)).search_scope == mode
    field = next(item for item in get_config_schema() if item["key"] == "search_scope")
    # New installs get the narrower, project-scoped recall (#10).
    assert field["default"] == "project"
    assert set(field["choices"]) == {"global", "project"}
    assert set(field["choices"]) == {"global", "project"}


def test_global_search_is_the_default(
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    provider, requests = http_provider
    assert AiMemoryConfig().search_scope == "global"
    assert provider._search({"query": "shared"})["ok"]
    assert dict(requests[-1].url.params) == {"q": "shared", "limit": "5"}


@pytest.mark.parametrize("invalid", ["", "invalid", None])
def test_invalid_search_scope_is_rejected_without_writing(tmp_path: Path, invalid: Any) -> None:
    with pytest.raises(ValueError, match="search_scope"):
        AiMemoryConfig(search_scope=invalid)
    with pytest.raises(ValueError, match="search_scope"):
        save_config({"search_scope": invalid}, str(tmp_path))
    assert not (tmp_path / "ai-memory.json").exists()


@pytest.fixture
def deferred_workers(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    from types import SimpleNamespace

    workers: list[Any] = []

    def thread(*, target: Any, daemon: bool, name: str = "") -> SimpleNamespace:
        assert daemon
        return SimpleNamespace(start=lambda: workers.append(target), is_alive=lambda: False)

    monkeypatch.setattr("provider.threading.Thread", thread)
    return workers


@pytest.mark.parametrize("directory", ["absent", "missing", "file", "unmarked", "relative"])
def test_unknown_scope_blocks_every_write_and_handoff(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    deferred_workers: list[Any],
    directory: str,
) -> None:
    provider, requests = http_provider
    # A process cwd marker must never become the session's implicit scope.
    repo = tmp_path / "imperio_2026"
    repo.mkdir()
    (repo / ".ai-memory.toml").write_text('workspace = "ws"\nproject = "root"\n')
    path = repo / "nonexistent"
    if directory == "absent":
        cwd = ""
    elif directory == "file":
        path = repo / "file.py"
        path.write_text("pass\n")
        cwd = str(path)
    elif directory == "unmarked":
        path = tmp_path / "unmarked"
        path.mkdir()
        cwd = str(path)
    elif directory == "relative":
        cwd = "imperio_2026"
    else:
        cwd = str(path)
    provider.initialize("unknown", cwd=cwd)
    result = provider._write({"path": "note.md", "body": "private"})
    assert result["ok"] is False
    assert "scope" in result["error"]
    provider.on_memory_write("add", "memory", "private")
    provider.sync_turn("private", "answer")
    provider.on_session_end([])
    assert not deferred_workers
    assert not requests


def test_reinitialize_does_not_reuse_previous_marker_project(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    provider, requests = http_provider
    repo = tmp_path / "imperio_2026"
    repo.mkdir()
    (repo / ".ai-memory.toml").write_text('workspace = "ws"\nproject = "imperio_2026"\n')
    provider.initialize("first", cwd=str(repo))
    assert provider._write({"path": "note.md", "body": "first"})["ok"]
    requests.clear()
    provider.initialize("second", cwd="")
    assert not provider._write({"path": "note.md", "body": "must not leak"})["ok"]
    assert not requests


@pytest.mark.parametrize("source", ["file", "env", "kwargs"])
def test_explicit_default_project_allows_writes_without_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    source: str,
) -> None:
    provider, requests = http_provider
    kwargs: dict[str, Any] = {}
    if source == "file":
        (tmp_path / "ai-memory.json").write_text(json.dumps({"project": "hermes-default"}))
        kwargs["hermes_home"] = str(tmp_path)
    elif source == "env":
        monkeypatch.setenv("AI_MEMORY_PROJECT", "hermes-default")
    else:
        kwargs["project"] = "hermes-default"
    provider.initialize("explicit", **kwargs)
    assert provider._write({"path": "note.md", "body": "allowed"})["ok"]
    payload = json.loads(requests[-1].content)
    assert payload["project"] == "hermes-default"
    assert payload["workspace"] == "hermes"


@pytest.fixture
def monorepo(tmp_path: Path) -> Path:
    root = tmp_path / "imperio_2026"
    app = root / "apps" / "socorro_financeiro"
    (app / "src").mkdir(parents=True)
    (root / "src").mkdir()
    # tmp_path is outside $HOME; this checkout root is the walk boundary.
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / ".ai-memory.toml").write_text(
        'workspace = "imperio"\nproject = "imperio_2026"\n'
    )
    (app / ".ai-memory.toml").write_text(
        'workspace = "financeiro"\nproject = "socorro_financeiro"\n'
    )
    return root


@pytest.mark.parametrize(
    "directory,workspace,project",
    [
        (".", "imperio", "imperio_2026"),
        ("src", "imperio", "imperio_2026"),
        ("apps/socorro_financeiro", "financeiro", "socorro_financeiro"),
        ("apps/socorro_financeiro/src", "financeiro", "socorro_financeiro"),
    ],
)
def test_nearest_toml_routes_search_writes_handoff_and_hooks(
    tmp_path: Path,
    monorepo: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    deferred_workers: list[Any],
    directory: str,
    workspace: str,
    project: str,
) -> None:
    provider, requests = http_provider
    home = tmp_path / "profile"
    save_config({"search_scope": "project"}, str(home))
    cwd = str(monorepo / directory)
    provider.initialize("session", cwd=cwd, hermes_home=str(home), agent_workspace="hermes")
    assert dict(requests[-1].url.params) == {
        "agent": "hermes", "cwd": cwd, "workspace": workspace, "project": project,
    }
    assert provider._search({"query": "private"})["ok"]
    assert dict(requests[-1].url.params) == {
        "q": "private", "limit": "5", "workspace": workspace, "project": project,
    }
    provider._write({"path": "note.md", "body": "test"})
    # The mirror copies the profile's native store file.
    (home / "memories").mkdir(parents=True, exist_ok=True)
    (home / "memories" / "MEMORY.md").write_text("test", encoding="utf-8")
    provider.on_memory_write("add", "memory", "test")
    # The mirror is now background work (D4), so drain it before inspecting the
    # two synchronous write-page requests.
    deferred_workers.pop()()
    # Each write first reads the live page (to keep its pin), so filter by
    # route: both the reads and the writes must carry the marker's scope.
    writes = [r for r in requests if r.url.path == "/admin/write-page"]
    reads = [r for r in requests if r.url.path == "/admin/read-page"]
    assert len(writes) == 2
    assert len(reads) == 2
    for request in writes:
        body = json.loads(request.content)
        assert (body["workspace"], body["project"]) == (workspace, project)
    for request in reads:
        params = dict(request.url.params)
        assert (params["workspace"], params["project"]) == (workspace, project)
    provider.sync_turn("test prompt", "test answer")
    provider.on_session_end([])
    for worker in deferred_workers:
        worker()
    for request in requests[-2:]:
        params = dict(request.url.params)
        assert (params["workspace"], params["project"]) == (workspace, project)
        assert params["cwd"] == cwd
        assert params["session_id"] == "session"


@pytest.mark.parametrize("source", ["file", "env", "kwargs"])
def test_explicit_scope_overrides_nested_toml(
    tmp_path: Path,
    monorepo: Path,
    monkeypatch: pytest.MonkeyPatch,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    source: str,
) -> None:
    provider, requests = http_provider
    home = tmp_path / "profile"
    save_config({"search_scope": "project"}, str(home))
    kwargs: dict[str, Any] = {"hermes_home": str(home)}
    if source == "file":
        save_config({"workspace": "override-ws", "project": "override-project"}, str(home))
    elif source == "env":
        monkeypatch.setenv("AI_MEMORY_WORKSPACE", "override-ws")
        monkeypatch.setenv("AI_MEMORY_PROJECT", "override-project")
    else:
        kwargs.update(ai_memory_workspace="override-ws", project="override-project")
    provider.initialize("session", cwd=str(monorepo / "apps/socorro_financeiro/src"), **kwargs)
    provider._search({"query": "private"})
    assert requests[-1].url.params["workspace"] == "override-ws"
    assert requests[-1].url.params["project"] == "override-project"
    provider._write({"path": "note.md", "body": "allowed"})
    assert json.loads(requests[-1].content)["project"] == "override-project"


def test_project_search_falls_back_to_global_when_scope_is_unknown(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    deferred_workers: list[Any],
) -> None:
    """An unresolvable project scope falls back to global recall.

    The operator asked for narrower recall, not for none. Returning an error
    (the old behaviour) meant a fresh install with no marker got no recall at
    all, which is why the default could not safely be "project". The fallback
    is reported by scope_diagnostics()["search_scope_fallback"].
    """
    provider, requests = http_provider
    save_config({"search_scope": "project"}, str(tmp_path))
    provider.initialize("unknown", hermes_home=str(tmp_path))
    result = provider._search({"query": "private"})
    assert result["ok"] is True
    assert "workspace" not in dict(requests[-1].url.params)
    assert "project" not in dict(requests[-1].url.params)
    assert provider.scope_diagnostics()["search_scope_fallback"] is True
    # Background recall runs too, and is also unscoped.
    provider.queue_prefetch("private")
    assert deferred_workers
    deferred_workers.pop()()


@pytest.mark.parametrize("mode", ["global", "project"])
def test_queue_prefetch_uses_configured_scope_and_real_cache_update(
    tmp_path: Path,
    monorepo: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    deferred_workers: list[Any],
    mode: str,
) -> None:
    provider, requests = http_provider
    save_config({"search_scope": mode}, str(tmp_path))
    provider.initialize("session", cwd=str(monorepo), hermes_home=str(tmp_path))
    provider.queue_prefetch("test")
    assert not provider._prefetch_cache
    deferred_workers.pop()()
    key = ("session", mode, "imperio", "imperio_2026", "test")
    assert key in provider._prefetch_cache
    params = dict(requests[-1].url.params)
    expected = {"q": "test", "limit": "3"}
    if mode == "project":
        expected.update(workspace="imperio", project="imperio_2026")
    assert params == expected
    count = len(requests)
    assert provider.prefetch("test") == "mock recall"
    assert len(requests) == count


def test_queued_work_keeps_original_client_and_scope_after_reinitialize(
    monorepo: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    deferred_workers: list[Any],
) -> None:
    provider, requests = http_provider
    provider.initialize("old", cwd=str(monorepo), ai_memory_server_url="http://old.invalid")
    provider.sync_turn("original", "answer")
    provider.on_session_end([])
    provider.queue_prefetch("old query")
    provider.initialize("new", cwd=str(monorepo / "apps/socorro_financeiro"))
    requests.clear()
    for worker in deferred_workers:
        worker()
    assert requests
    assert all(request.url.host == "old.invalid" for request in requests)
    for request in requests[:2]:
        assert request.url.params["project"] == "imperio_2026"
        assert request.url.params["session_id"] == "old"
    assert not provider._prefetch_cache  # A stale worker must not repopulate it.


def test_initialize_without_home_honors_search_scope_environment(
    monorepo: Path,
    monkeypatch: pytest.MonkeyPatch,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    provider, requests = http_provider
    monkeypatch.setenv("AI_MEMORY_SEARCH_SCOPE", "project")
    provider.initialize("session", cwd=str(monorepo))
    provider._search({"query": "private"})
    assert requests[-1].url.params["project"] == "imperio_2026"


@pytest.mark.parametrize(
    ("marker", "writes_allowed"),
    [
        # Upstream derives the missing project (here: basename) instead of
        # disabling the marker's whole scope.
        ('workspace = "ws"\n', True),
        ('project = ""\n', False),
    ],
)
def test_marker_without_pinned_project_derives_or_stays_unscoped(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    marker: str,
    writes_allowed: bool,
) -> None:
    provider, requests = http_provider
    (tmp_path / ".ai-memory.toml").write_text(marker)
    provider.initialize("incomplete", cwd=str(tmp_path), agent_identity="profile")
    result = provider._write({"path": "note.md", "body": "private"})
    assert result["ok"] is writes_allowed
    if writes_allowed:
        payload = json.loads(requests[-1].content)
        assert payload["workspace"] == "ws"
        assert payload["project"] == tmp_path.name
    else:
        assert not requests


def test_cache_is_not_reused_between_search_modes(
    tmp_path: Path,
    monorepo: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    deferred_workers: list[Any],
) -> None:
    provider, requests = http_provider
    provider.initialize("session", cwd=str(monorepo))
    provider.queue_prefetch("query")
    deferred_workers.pop()()
    provider._config.search_scope = "project"
    requests.clear()
    assert provider.prefetch("query") == "mock recall"
    assert requests[-1].url.params["project"] == "imperio_2026"


def test_session_switch_discards_late_cache_without_dynamic_scope_change(
    monorepo: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    deferred_workers: list[Any],
) -> None:
    provider, requests = http_provider
    provider.initialize("old", cwd=str(monorepo))
    provider.queue_prefetch("query")
    provider.on_session_switch("new", cwd=str(monorepo / "apps/socorro_financeiro"))
    deferred_workers.pop()()
    assert not provider._prefetch_cache
    assert provider._config.project == "imperio_2026"
    provider._write({"path": "note.md", "body": "same construction scope"})
    assert json.loads(requests[-1].content)["project"] == "imperio_2026"


def test_failed_reinitialize_cannot_write_to_previous_project(
    tmp_path: Path,
    monorepo: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    provider, requests = http_provider
    provider.initialize("old", cwd=str(monorepo))
    (tmp_path / "ai-memory.json").write_text(json.dumps({"search_scope": "invalid"}))
    requests.clear()
    with pytest.raises(ValueError, match="search_scope"):
        provider.initialize("new", hermes_home=str(tmp_path))
    assert not provider._write({"path": "note.md", "body": "must not leak"})["ok"]
    assert not requests


def _git_checkout(root: Path, remote: str) -> Path:
    """A checkout with a git remote, so the project is derived from it."""
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / ".git" / "config").write_text(
        f'[remote "origin"]\n\turl = {remote}\n'
    )
    return root


def test_derived_project_warns_that_memories_moved(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A workspace-only marker resolves a derived project: old pages moved."""
    provider, _ = http_provider
    repo = _git_checkout(tmp_path / "repo", "git@github.com:acme/movvia.git")
    (repo / ".ai-memory.toml").write_text('workspace = "movvia"\n')
    with caplog.at_level("WARNING", logger="provider"):
        provider.initialize("session", cwd=str(repo))
    warnings = [r for r in caplog.records if "derived from the git remote" in r.message]
    assert len(warnings) == 1
    message = warnings[0].message
    assert "acme-movvia" in message
    assert "movvia" in message
    assert "AI_MEMORY_PROJECT" in message


def test_pinned_project_does_not_warn(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A marker that pins the project has not moved, so no warning."""
    provider, _ = http_provider
    repo = _git_checkout(tmp_path / "repo", "git@github.com:acme/movvia.git")
    (repo / ".ai-memory.toml").write_text('workspace = "movvia"\nproject = "pinned"\n')
    with caplog.at_level("WARNING", logger="provider"):
        provider.initialize("session", cwd=str(repo))
    assert not [r for r in caplog.records if "derived from the git remote" in r.message]


def test_unmarked_directory_does_not_warn(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unmarked dir derives a project but stays fail-closed, so nothing moved."""
    provider, _ = http_provider
    repo = _git_checkout(tmp_path / "repo", "git@github.com:acme/movvia.git")
    with caplog.at_level("WARNING", logger="provider"):
        provider.initialize("session", cwd=str(repo))
    assert not [r for r in caplog.records if "derived from the git remote" in r.message]
    # Nothing was written there before either, which is why there is no warning.
    assert provider.scope_diagnostics()["writes_allowed"] is False


# ------------------------------------------------------ runtime cwd resolution
def _install_runtime_cwd(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    """Fake the guarded ``agent.runtime_cwd`` import without installing Hermes."""
    agent_module = ModuleType("agent")
    agent_module.__path__ = []
    runtime_module = ModuleType("agent.runtime_cwd")
    setattr(runtime_module, "resolve_agent_cwd", lambda: directory)
    monkeypatch.setitem(sys.modules, "agent", agent_module)
    monkeypatch.setitem(sys.modules, "agent.runtime_cwd", runtime_module)


def test_initialize_without_cwd_uses_runtime_resolver(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    """Hermes omits ``cwd`` on the interactive CLI; resolving it must restore writes."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".ai-memory.toml").write_text('workspace = "ws"\n')
    _install_runtime_cwd(monkeypatch, repo)

    provider, requests = http_provider
    provider.initialize("session")
    diagnostics = provider.scope_diagnostics()

    assert diagnostics["cwd_source"] == "runtime"
    assert diagnostics["cwd_normalized"] == str(repo)
    assert diagnostics["workspace_source"] == "marker"
    assert diagnostics["project_source"] == "derived"
    assert diagnostics["scope_known"] is True
    assert diagnostics["writes_allowed"] is True
    assert provider._write({"path": "note.md", "body": "ok"})["ok"]
    assert json.loads(requests[-1].content)["project"] == "repo"


def test_ai_memory_cwd_overrides_kwarg_and_runtime_resolver(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    env_dir = tmp_path / "env-dir"
    kwarg_dir = tmp_path / "kwarg-dir"
    runtime_dir = tmp_path / "runtime-dir"
    for directory, workspace in (
        (env_dir, "env-ws"),
        (kwarg_dir, "kwarg-ws"),
        (runtime_dir, "runtime-ws"),
    ):
        directory.mkdir()
        (directory / ".ai-memory.toml").write_text(f'workspace = "{workspace}"\n')
    _install_runtime_cwd(monkeypatch, runtime_dir)
    monkeypatch.setenv("AI_MEMORY_CWD", str(env_dir))

    provider, requests = http_provider
    provider.initialize("session", cwd=str(kwarg_dir))
    diagnostics = provider.scope_diagnostics()

    assert diagnostics["cwd_source"] == "environment"
    assert diagnostics["cwd_received"] == str(env_dir)
    assert diagnostics["workspace"] == "env-ws"
    assert diagnostics["project"] == "env-dir"
    assert provider._write({"path": "note.md", "body": "ok"})["ok"]
    payload = json.loads(requests[-1].content)
    assert (payload["workspace"], payload["project"]) == ("env-ws", "env-dir")


def test_nothing_resolvable_stays_read_only_and_is_diagnosable(
    monkeypatch: pytest.MonkeyPatch,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    monkeypatch.delenv("AI_MEMORY_CWD", raising=False)
    monkeypatch.setitem(sys.modules, "agent", None)

    provider, requests = http_provider
    provider.initialize("session")
    diagnostics = provider.scope_diagnostics()

    assert diagnostics["cwd_source"] == ""
    assert diagnostics["cwd_received"] == ""
    assert diagnostics["cwd_normalized"] == ""
    assert diagnostics["workspace_source"] == ""
    assert diagnostics["project_source"] == ""
    assert diagnostics["scope_known"] is False
    assert diagnostics["writes_allowed"] is False
    assert not provider._write({"path": "note.md", "body": "private"})["ok"]
    assert not requests


# --------------------------------------------------------- scope authorization
def test_workspace_only_marker_derives_project_and_authorizes_writes(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    """Upstream markers require workspace, project is optional; a derived project
    is a legitimate scope and must no longer disable every write."""
    (tmp_path / ".ai-memory.toml").write_text('workspace = "ws"\n')

    provider, requests = http_provider
    provider.initialize("session", cwd=str(tmp_path))
    diagnostics = provider.scope_diagnostics()

    assert diagnostics["workspace"] == "ws"
    assert diagnostics["workspace_source"] == "marker"
    assert diagnostics["project"] == tmp_path.name
    assert diagnostics["project_source"] == "derived"
    assert diagnostics["scope_known"] is True
    assert diagnostics["writes_allowed"] is True
    assert provider._write({"path": "note.md", "body": "ok"})["ok"]
    payload = json.loads(requests[-1].content)
    assert (payload["workspace"], payload["project"]) == ("ws", tmp_path.name)


def test_dataclass_default_project_without_provenance_stays_read_only(
    monkeypatch: pytest.MonkeyPatch,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    monkeypatch.delenv("AI_MEMORY_CWD", raising=False)
    monkeypatch.setitem(sys.modules, "agent", None)

    provider, requests = http_provider
    provider.initialize("session")
    diagnostics = provider.scope_diagnostics()

    assert diagnostics["project"] == "hermes-default"
    assert diagnostics["project_source"] == ""
    assert diagnostics["scope_known"] is False
    assert diagnostics["writes_allowed"] is False
    assert not provider._write({"path": "note.md", "body": "private"})["ok"]
    assert not requests


def test_explicit_project_outranks_a_derived_one(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    (tmp_path / ".ai-memory.toml").write_text('workspace = "ws"\n')

    provider, _ = http_provider
    provider.initialize("session", cwd=str(tmp_path), project="pinned-project")
    diagnostics = provider.scope_diagnostics()

    assert diagnostics["workspace_source"] == "marker"
    assert diagnostics["project"] == "pinned-project"
    assert diagnostics["project_source"] == "explicit"
    assert diagnostics["scope_known"] is True


def test_marker_project_outranks_derivation(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
) -> None:
    root = tmp_path / "repo"
    nested = root / "src"
    nested.mkdir(parents=True)
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / ".ai-memory.toml").write_text('workspace = "ws"\nproject = "pinned"\n')

    provider, _ = http_provider
    provider.initialize("session", cwd=str(nested))
    diagnostics = provider.scope_diagnostics()

    assert diagnostics["workspace_source"] == "marker"
    assert diagnostics["project"] == "pinned"
    assert diagnostics["project_source"] == "marker"
    assert diagnostics["scope_known"] is True


def test_new_install_defaults_to_project_scope(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    deferred_workers: list[Any],
) -> None:
    """A fresh install searches the project, not the whole server.

    The installers write {"search_scope": "project"} so a new install does not
    pull every project's pages into its context (#10). With a marker, the
    search is scoped to that project.
    """
    provider, requests = http_provider
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".ai-memory.toml").write_text('workspace = "w"\nproject = "p"\n')
    save_config({"search_scope": "project"}, str(tmp_path))
    provider.initialize("session", cwd=str(repo), hermes_home=str(tmp_path))
    provider._search({"query": "private"})
    params = dict(requests[-1].url.params)
    assert params["workspace"] == "w"
    assert params["project"] == "p"


def test_unknown_scope_falls_back_to_global_search(
    tmp_path: Path,
    http_provider: tuple[AiMemoryProvider, list[httpx.Request]],
    deferred_workers: list[Any],
) -> None:
    """Project mode with no resolvable scope searches globally rather than failing.

    Returning an error would leave a fresh install with no recall at all,
    which is why the default could not safely be "project" without this.
    """
    provider, requests = http_provider
    save_config({"search_scope": "project"}, str(tmp_path))
    provider.initialize("session", hermes_home=str(tmp_path))
    result = provider._search({"query": "private"})
    assert result["ok"] is True
    params = dict(requests[-1].url.params)
    assert "workspace" not in params
    assert "project" not in params
    assert provider.scope_diagnostics()["search_scope_fallback"] is True


def test_existing_install_without_the_key_keeps_global_scope(tmp_path: Path) -> None:
    """An existing config file without search_scope keeps the legacy behaviour.

    The dataclass default stays "global" so no current install changes
    silently; only new installs, which write the key explicitly, get "project".
    """
    (tmp_path / "ai-memory.json").write_text(json.dumps({"server_url": "http://x:1"}))
    assert load_config(str(tmp_path)).search_scope == "global"
