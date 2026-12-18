# ai-memory Hermes Memory Provider Plugin

Connects [Hermes Agent](https://github.com/NousResearch/hermes-agent) to [ai-memory](https://github.com/akitaonrails/ai-memory) as a first-class `MemoryProvider` plugin — automatic prefetch, turn sync, session finalization, and wiki search/write tools.

## Features

- **Background prefetch** — each turn's recall search runs on a tracked background worker after the turn and is injected before the next one
- **Turn capture** — background sync after each completed turn
- **Session finalization** — `session-end` hook on conversation close (the session id only, never the transcript)
- **Memory mirroring** — after each built-in `MEMORY.md` / `USER.md` change (`add`, `replace`, `remove`), the whole store is mirrored to the ai-memory wiki asynchronously, per store (`mirror_native_memory`)
- **Hermes CLI integration** — `hermes memory setup` plus the plugin's own `hermes ai-memory status | config | config-set | link | update`
- **Scope that matches the other agents** — explicit config, then the nearest `.ai-memory.toml`, then a project derived from the checkout's git remote (or directory name)
- **Safe in non-primary runs** — cron/subagent providers neither write nor consume the single-use handoff
- **3 tool schemas** — `ai_memory_search`, `ai_memory_write`, `ai_memory_status`
- **Tested** — pytest with a coverage gate (`fail_under` in `pyproject.toml`), linted with ruff, type-checked with mypy (the tests, and the plugin source with `--strict`)

## Quick Start

```bash
# Quick install via script (Linux/macOS)
bash <(curl -sL https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.sh)

# Allow the plugin (optional: clears a plugins.disabled entry)
hermes plugins enable ai-memory

# Activate it as the memory provider (sets memory.provider)
hermes memory setup

# Verify
hermes memory status
```

Activation is `hermes memory setup` (which sets `memory.provider`) or `memory.provider: ai-memory` in `config.yaml`. Hermes loads a memory provider from `memory.provider` alone; only an entry in `plugins.disabled` stops it. `hermes plugins enable ai-memory` adds it to the allow-list and clears that entry, so it is optional unless the plugin was disabled (Hermes v0.23.6 to v1.0.7). `plugins.enabled` does not choose the provider, and the general plugin loader skips `exclusive` plugins. The `hermes ai-memory …` commands exist only while ai-memory is the active provider.

Windows, installing from a clone, pinning a release and updating are covered in [docs/installation.md](docs/installation.md).

## Architecture

```
Hermes Agent → MemoryProvider ABC → AiMemoryProvider → AiMemoryClient → HTTP → ai-memory server
```

| Layer | File | Role |
|---|---|---|
| `__init__.py` | Entry point | `register()` — loads config, creates provider, calls `ctx.register_memory_provider()` |
| `provider.py` | AiMemoryProvider | Implements `MemoryProvider` ABC; lifecycle hooks, tool dispatch |
| `client.py` | AiMemoryClient | Typed HTTP wrapper; search, write page, send hook, fetch handoff |
| `config.py` | AiMemoryConfig | Config dataclass + JSON persistence + env-var fallback + secret filtering |
| `cli.py` | CLI | `hermes ai-memory` subcommands: `status`, `config`, `config-set`, `link`, `update` |
| `spool.py` | Hook spool | Keeps hook events the server did not take, for replay through `POST /hook/batch` |
| `plugin.yaml` | Manifest | Metadata + `python_dependencies` (Hermes validates but never installs) |

## Lifecycle

| Hermes hook | ai-memory call | Threading |
|---|---|---|
| `is_available()` | Checks `server_url` is configured | Sync |
| `initialize()` | Resolves workspace/project, fetches the handoff once | Sync |
| `prefetch(query, session_id)` | Consumes `queue_prefetch`'s cache, else `GET /admin/search` | Sync |
| `queue_prefetch(query, session_id)` | `GET /admin/search` cached for the next turn | Background worker |
| `recall_status()` | Hit count of the last `prefetch`, for the recall indicator | Sync |
| `sync_turn(user, assistant)` | `POST /hook?event=user-prompt-submit` | Background worker |
| `on_session_end(messages)` | `POST /hook?event=session-end` (session id only) | Background worker |
| `on_pre_compress(messages)` | `POST /hook?event=pre-compact` (session id only); checkpoints `sessions/<id>.md` without ending the session, returns `""` | Background worker |
| `on_memory_write(action, target, content)` | On `add` / `replace` / `remove`, reads the live `MEMORY.md` / `USER.md` and writes it whole to `hermes-memory/<store>.md` (`POST /admin/write-page`) | Background worker (async) |
| `handle_tool_call(name, args)` | Routes to search/write/status | Sync |

Background workers prefer Hermes' `agent.memory_provider.spawn_context_thread` (contextvars, profile isolation) and fall back to a daemon thread when Hermes is not importable. Threads are tracked, and `shutdown()` joins them, longest budget first, under an overall 15s cap (the 10s session-end budget plus 5s), so a session-end POST is not killed at process exit.

## Configuration

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `AI_MEMORY_SERVER_URL` | `http://127.0.0.1:49374` | ai-memory server address |
| `AI_MEMORY_API_KEY` | `""` | API key (sent as Bearer token) — **env-only, never written to disk** |
| `AI_MEMORY_AUTH_TOKEN` | `""` | Auth token (alias for api_key) — **env-only, never written to disk** |
| `AI_MEMORY_WORKSPACE` | `""` | Workspace name, overriding the file and the `.ai-memory.toml` marker |
| `AI_MEMORY_PROJECT` | `""` | Project name, overriding the file and the `.ai-memory.toml` marker |
| `AI_MEMORY_CWD` | `""` | Session directory, overriding the Hermes `cwd` kwarg and `resolve_agent_cwd()` |
| `AI_MEMORY_SEARCH_SCOPE` | `global` | Search/recall mode: `global` or `project` (new installs write `project` to the config file) |
| `AI_MEMORY_MIRROR_NATIVE_MEMORY` | `both` | Native stores mirrored into the wiki: `both`, `memory`, `user` or `none` |
| `AI_MEMORY_ALLOW_PROTECTED_WRITES` | off | Let `ai_memory_write` write under `_rules/` and `hermes-memory/` (`1`/`true`/`yes`/`on`) |

Env vars override file config, which overrides defaults. Secrets (`api_key`, `auth_token`) are **never persisted to `ai-memory.json`** — they must be set via environment variables.

### Config File (`$HERMES_HOME/ai-memory.json`)

Written by `hermes memory setup` wizard. Only non-secret values are stored:

```json
{
  "server_url": "http://127.0.0.1:49374",
  "search_scope": "project",
  "mirror_native_memory": "both"
}
```

`workspace`/`project` overrides set here (except the legacy-generated pair described below), or via `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`, are explicit: they win over the nearest applicable `.ai-memory.toml` at or above the absolute, existing session directory supplied during initialization.

`search_scope` controls how far recall reaches. `project` restricts the search tools and both recall paths to the resolved project; `global` searches every project on the server.

**New installs get `"search_scope": "project"`.** With `global`, recall pulls pages from *every* project on the server into the turn — on a server shared with other projects, including a client's, that is a confidentiality problem rather than noise. An **existing** config file without the key keeps `global`, so no current install changes silently.

For folder isolation with a single profile, keep `{"search_scope": "project"}` and omit fixed workspace/project overrides so the markers can route each new session. A nested marker in `imperio_2026/apps/socorro_financeiro` takes precedence over the root marker.

If the scope cannot be resolved — no marker and no explicit pin — the search falls back to global rather than failing, so recall never goes dark. `scope_diagnostics()["search_scope_fallback"]` reports when that happens. To switch an existing install:

```bash
hermes ai-memory config-set search_scope project
```

When the resolved directory is unusable, or neither workspace nor project resolves, writes (including mirrors, lifecycle hooks and handoff consumption) are blocked, and project-mode search falls back to global as described above. A configured non-default project remains supported. Resolved scope from a previous initialization is never a fallback for the next one.

### Session directory

Hermes only adds `cwd` to the provider initialization kwargs when `agent.session_cwd` is set; the interactive CLI does not set it. The plugin resolves the session directory in this order:

1. `AI_MEMORY_CWD` (explicit override)
2. the `cwd` kwarg from Hermes
3. `agent.runtime_cwd.resolve_agent_cwd()` (guarded import; unavailable when Hermes is not importable)

The directory must be absolute and existing. The plugin never calls `os.getcwd()` itself, but `resolve_agent_cwd()` returns Hermes' configured working directory (the session override, else `TERMINAL_CWD`), else the directory Hermes was launched from. An invalid `AI_MEMORY_CWD` fails closed rather than falling through to another directory. `scope_diagnostics()["cwd_source"]` reports which path was used: `environment`, `kwargs`, `runtime`, or empty when nothing resolved.

### Scope resolution and provenance

`config.resolve_scope(cwd, *, explicit_workspace="", explicit_project="")` resolves each field with precedence **explicit > marker > derived** and returns `workspace`, `project`, `workspace_source` / `project_source` (`explicit`, `marker`, `derived`, `default` for the workspace only, or empty) and `source`.

- **Explicit** — `workspace`/`project` in `ai-memory.json`, `AI_MEMORY_WORKSPACE`/`AI_MEMORY_PROJECT`, or initialization kwargs.
- **Marker** — the nearest `.ai-memory.toml` settings boundary at or above the session directory. A capture-only marker is transparent; the first marker that declares any other setting is the boundary, so an outer project does not leak through a `[briefing]`-only or otherwise settings-bearing marker.
- **Default** — a settings marker that pins no `workspace` resolves ai-memory's `default` workspace, the scope the native hook clients produce.
- **Derived** — when no project is explicit or pinned by the marker, the project comes from the checkout's git remote (`upstream`, else `origin`), normalized to the hostless repository path, lowercased, with `/` written as `-` (`git@github.com:acme/movvia.git` → `acme-movvia`; project names never contain `/`). With no valid remote, `basename(cwd)` is used.

Writes, mirroring, turn/session hooks and handoff consumption are authorized only when workspace and project both resolve non-empty and:

| Project provenance | Workspace provenance | Writes |
|---|---|---|
| `explicit` or `marker` | any | yes |
| `derived` | `explicit` or `marker` | yes |
| `derived` | `default` (a settings marker that pins no workspace) | yes |
| `derived` | empty | no (read-only) |
| empty (dataclass default only) | any | no (read-only) |

An unusable directory resolves no scope and stays read-only. A project that is only the dataclass default (`hermes-default`) with no provenance does not authorize writes, and neither does a derived project with no workspace. A repository therefore needs **either** an `.ai-memory.toml` settings marker (one that pins `workspace`, or declares any other setting and so resolves the `default` workspace) **or** an explicit `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT` pin before the plugin can write memory; without one it is intentionally read-only.

### Migration: workspace-only markers

`.ai-memory.toml` marks `workspace` as required and `project` as optional. Before 0.2.0 the plugin required an explicit project, so the documented workspace-only marker silently made the session read-only (recall still worked, so the failure was invisible). The plugin now derives the project, which is a breaking change for existing data:

- New memories for a repository that previously resolved no project now land in the git-remote-derived ai-memory project (for example `acme-movvia`).
- Anything previously written under `hermes` / `hermes-default` for such a repository is no longer found by project-scoped recall. Those pages still exist in ai-memory under the old project.
- Inspect the resolved scope and its provenance with `scope_diagnostics()` (see [Windows directory scope](docs/directory-scope-windows.md)).
- To keep the previous scope, pin it explicitly via `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`, `workspace`/`project` in `$HERMES_HOME/ai-memory.json`, or the initialization kwargs. Explicit values override marker and derivation.

The plugin warns at startup when a session resolves a derived project, naming the project now in use and the pins that keep the old location:

```
ai-memory scope: project 'acme-movvia' was derived from the git remote
(workspace 'movvia'). Memories written before 0.2.0 under the legacy default
project are not found by project-scoped recall. To keep writing where you did,
pin AI_MEMORY_WORKSPACE=movvia and AI_MEMORY_PROJECT=<your-project>, or set
workspace/project in $HERMES_HOME/ai-memory.json.
```

It appears only where the change matters — a derived project that is actually being written to. A pinned project, or an unmarked directory that stays read-only, produces no warning.

**Changing folders during an existing session does not update this provider's scope.** Start a new provider/session initialized with the target directory; switching the session ID alone is insufficient. The plugin resolves the session directory at initialization (see [Session directory](#session-directory)) and does not follow later directory changes. See [Scope Resolution](docs/reference.md#scope-resolution).

### Legacy scope defaults and explicit overrides

New installers/updaters omit fixed workspace/project values. In `hermes memory setup`, leave those prompts blank for directory routing; `search_scope` accepts only `global` or `project`. `hermes ai-memory config` also displays the read policy (not the session-specific TOML resolution).

For old files, a narrow compatibility rule applies **only in project mode** (including `AI_MEMORY_SEARCH_SCOPE=project`): the complete pair `workspace=hermes`, `project=hermes-default`, with no keys other than `server_url`, `workspace`, `project`, `search_scope`, `scope_origin`, is treated as automatic unless `scope_origin=explicit`. Resolution does not rewrite the file. Global mode is unchanged. Single-key overrides, custom values, additional configuration keys, environment variables and initialization kwargs remain explicit.

The old format cannot prove whether an identical pair was installed automatically or typed manually. For an intentional fixed pair, set `hermes ai-memory config-set scope_origin explicit` **before enabling project mode**, or re-save the workspace/project with `config-set`. Saving a nonblank scope via setup/CLI records `scope_origin=explicit`; `automatic` is also accepted, but never demotes customized values. Blank scope inputs remove those file overrides. Invalid origin/policy values are rejected before saving.

For automatic folder routing, set `hermes ai-memory config-set search_scope project` and leave scope overrides unset. Each new provider resolves the intended absolute directory from `AI_MEMORY_CWD`, the Hermes `cwd` kwarg, or `resolve_agent_cwd()`; scope does not change dynamically within an existing provider.

### Secrets & Security

`api_key` and `auth_token` are treated as **env-only secrets**:
- They are **never written** to `ai-memory.json` by `save_config()` or `hermes memory setup`
- If they already exist in the JSON file (e.g. from a previous version), they are still read, but **stripped the next time the plugin saves the file** (`config-set`, `hermes memory setup`, or `hermes ai-memory update` restoring it; the update scripts restore it as is)
- `config-set auth_token …` does not print the value back
- The client logs a warning when a token is configured and `server_url` is plain `http://` to a host that is not loopback
- Set them via environment variables and add to your shell profile or systemd environment:

```bash
# Shell profile (~/.bashrc, ~/.zshrc, etc.)
export AI_MEMORY_API_KEY=sk-your-key-here
export AI_MEMORY_AUTH_TOKEN=your-token-here

# Or systemd
Environment="AI_MEMORY_API_KEY=sk-your-key-here"
```

The CLI shows where each secret is sourced from:

```bash
hermes ai-memory config
# → auth_token: (set via env: AI_MEMORY_AUTH_TOKEN)
# → api_key:    (not set)
```

Attempting to write a secret via `hermes ai-memory config-set` shows the env var to use instead:

```bash
hermes ai-memory config-set auth_token my-secret
# → NOT WRITTEN TO DISK: auth_token is a secret — use an environment variable:
#   export AI_MEMORY_AUTH_TOKEN='<your auth_token>'
```

## Tools

| Tool | Description | Parameters |
|---|---|---|
| `ai_memory_search` | Search the wiki | `query` (req), `max_results` (opt, default 5) |
| `ai_memory_write` | Write or update one wiki page (updated in place when it exists) | `path` (req), `body` (req), `tags` (opt) |
| `ai_memory_status` | Server health check | none |

Every tool answers with a result, never an exception; a failure is `{"error", "ok": false, "unavailable", "retry", "reason"}` (see the [guide](docs/guide.md#when-the-store-cannot-answer)). `ai_memory_write` never pins a page from a `pinned: true` line in the body, and refuses `_rules/` and `hermes-memory/` paths unless `allow_protected_writes` is on.

### Reliability

ai-memory answers `POST /hook` with 202 before it stores the event, so a hook that fails — or one sent while the server is down or the client is paused — is written to a spool at `$HERMES_HOME/.ai-memory-hook-spool` (directory `0700`, files `0600`; the token is never stored). After the next successful hook the spool is replayed through `POST /hook/batch`, each event with its own `ingest_key` so the server recognises a replay. An event is dropped after 7 days or 5 refusals by the server; a transport failure costs no attempt. Uninstalling leaves the spool directory in place.

### Prompt safety

The previous-session handoff is fenced in `<ai-memory-handoff>` in the system prompt and labelled as untrusted reference data. When a repository's `.ai-memory.toml` names a project unrelated to its git remote, the plugin warns at startup.

## Development

```bash
uv sync
uv run ruff check .
uv run mypy tests
uv run python scripts/typecheck_plugin.py   # mypy --strict on the plugin source
uv run pytest --cov
```

### Project Structure

```
plugins/memory/ai-memory/
├── __init__.py       # Entry point — register()
├── plugin.yaml       # Hermes manifest
├── provider.py       # AiMemoryProvider
├── client.py         # AiMemoryClient (httpx)
├── config.py         # AiMemoryConfig + persistence
├── spool.py          # Durable spool for undelivered hook events
├── cli.py            # CLI subcommands
└── README.md         # In-plugin readme
scripts/
├── install.sh / install.ps1       # Install (verified release download)
├── update.sh / update.ps1         # Update (verified release download)
├── uninstall.sh / uninstall.ps1   # Uninstall
└── typecheck_plugin.py            # mypy --strict on the plugin source
.github/workflows/
└── release-assets.yml             # Release archives + SHA256SUMS
tests/
├── test_client.py            # 109 tests
├── test_provider.py          # 96 tests
├── test_scope_derivation.py  # 55 tests
├── test_cli.py               # 46 tests
├── test_directory_scope.py   # 45 tests
├── test_1281_compat.py       # 38 tests
├── test_spool.py             # 38 tests
├── test_tool_errors.py       # 38 tests
├── test_config.py            # 35 tests
├── test_legacy_scope.py      # 24 tests
├── test_upstream_contracts.py # 19 tests
├── test_entry.py             # 16 tests
└── test_cwd_diagnostics.py   # 9 tests
```

## Requirements

- Python 3.10+
- Hermes Agent **0.23.x–1.0.x** (verified against v0.23.6 and v1.0.7)
- ai-memory server **3.x** (verified against v3.7.5), HTTP API on port 49374 by default
- `httpx >= 0.28` in the environment Hermes runs in

What the plugin relies on in each project — routes, response shapes, hook events, marker rules, provider hooks, CLI registration — and how it was brought in line with each upstream release is in [docs/compatibility.md](docs/compatibility.md).

## Installation

The full guide is [docs/installation.md](docs/installation.md): prerequisites, the Linux/macOS and Windows scripts, installing by hand or from a clone, activation, verified release downloads, update, uninstall, and upgrading from older versions.

| Platform | Install | Update | Uninstall |
|---|---|---|---|
| Linux/macOS | [`scripts/install.sh`](scripts/install.sh) | [`scripts/update.sh`](scripts/update.sh) | [`scripts/uninstall.sh`](scripts/uninstall.sh) |
| Windows | [`scripts/install.ps1`](scripts/install.ps1) | [`scripts/update.ps1`](scripts/update.ps1) | [`scripts/uninstall.ps1`](scripts/uninstall.ps1) |

The scripts download the latest GitHub release and check it against its `SHA256SUMS` (`--ref=TAG` / `-Ref TAG` pins one). A release published before the `release-assets` workflow (v0.3.0 and earlier) has no checksums until the workflow is run for it; install from a clone until then. Run from a clone, they link the plugin to it instead. All of them take `--dry-run` / `-DryRun` and `--yes` / `-Yes`. Inside Hermes, `hermes ai-memory update` does the same verified update.

Windows one-liner:

```powershell
powershell -c "iex ((Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.ps1').Content)"
```

## References

- [Hermes Memory Provider Plugin docs](https://hermes-agent.nousresearch.com/docs/developer-guide/memory-provider-plugin)
- [ai-memory repository](https://github.com/akitaonrails/ai-memory)
- [docs/README.md](docs/README.md) — index of all documentation
- [docs/installation.md](docs/installation.md) — install, update, uninstall
- [docs/guide.md](docs/guide.md) — usage guide
- [docs/reference.md](docs/reference.md) — full API reference
- [docs/compatibility.md](docs/compatibility.md) — what the plugin relies on in ai-memory and Hermes
- [docs/common-problems.md](docs/common-problems.md) — troubleshooting

## Credits

This plugin connects two projects and owes them everything it does:

- **[ai-memory](https://github.com/akitaonrails/ai-memory)** by [@akitaonrails](https://github.com/akitaonrails) — the memory server, its wiki, hooks, handoffs and `.ai-memory.toml` markers.
- **[Hermes Agent](https://github.com/NousResearch/hermes-agent)** by [Nous Research](https://github.com/NousResearch) — the agent and its memory-provider plugin interface.

Contributions to this repository:

| Contributor | Contribution |
|---|---|
| [@jeantody](https://github.com/jeantody) | Support for the ai-memory 1.17 API responses ([#1](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/1)) |
| [@Tanasa25P](https://github.com/Tanasa25P) | Support for the ai-memory 1.28 API and the Hermes memory lifecycle ([#2](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/2)); a Windows installer that parses in PowerShell 5.1 ([#3](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/3)) |
| [@caminhar-deus](https://github.com/caminhar-deus) | Alignment with the Hermes memory lifecycle and project scope ([#4](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/4)) |
| [@sigismundo03](https://github.com/sigismundo03) | Isolated project memory scope and asynchronous recall ([#5](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/5)) |
| [@Apollyon81](https://github.com/Apollyon81) | Forwarding the marker's `[briefing]` opt-in on the session-start handoff ([#6](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/6)) |
| [@fabiomotta0311](https://github.com/fabiomotta0311) | Windows installers that find the archive root and print their errors ([#13](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/13), [#14](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/14)); reports that shaped release pinning, project-scoped recall and the mirror setting ([#10](https://github.com/MrLuciano/ai-memory-hermes-plugin/issues/10), [#11](https://github.com/MrLuciano/ai-memory-hermes-plugin/issues/11), [#12](https://github.com/MrLuciano/ai-memory-hermes-plugin/issues/12)) |
| [@mrnicholasbcarter-code](https://github.com/mrnicholasbcarter-code) | Reports of the missing session directory, `sys.path` shadowing and lost hook events ([#7](https://github.com/MrLuciano/ai-memory-hermes-plugin/issues/7), [#8](https://github.com/MrLuciano/ai-memory-hermes-plugin/issues/8), [#9](https://github.com/MrLuciano/ai-memory-hermes-plugin/issues/9)) |
| [@smerther-create](https://github.com/smerther-create) | The fix for initialization failing on Windows with Python 3.13+ over malformed `.git` metadata, and the CI workflow ([#32](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/32)) |
| [@EmanuelNog](https://github.com/EmanuelNog) | [A fork](https://github.com/EmanuelNog/ai-memory-hermes-plugin) whose ideas were ported in [#26](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/26): pre-compact checkpoints, canonical page paths, verified writes, scope-labelled recall and tool failures as results |
