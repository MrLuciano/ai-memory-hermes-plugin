# Compatibility with ai-memory and Hermes Agent

The plugin sits between two projects it does not control: [Hermes Agent](https://github.com/NousResearch/hermes-agent), which calls it as a memory provider, and [ai-memory](https://github.com/akitaonrails/ai-memory), which it calls over HTTP. This page records what it relies on in each, where that lives upstream, what the plugin does about it, and how the plugin was brought in line as upstream changed.

## Verified against

| Project | Version | Verified |
|---|---|---|
| ai-memory | **v3.6.7** (3.x) | every route, response shape, hook event and marker rule below |
| Hermes Agent | **v0.23.6** | every call into the provider, CLI registration, activation and the helpers the plugin imports |

"Verified" means the behaviour was read in the tagged upstream source and the plugin's tests pin it ([`tests/test_upstream_contracts.py`](../tests/test_upstream_contracts.py), [`tests/test_1281_compat.py`](../tests/test_1281_compat.py)). Upstream paths below are relative to each repository at that tag; line numbers move between releases, so search for the symbol named. Plugin references name the function in `plugins/memory/ai-memory/`.

## ai-memory

### HTTP API

| Contract | Upstream (v3.6.7) | What the plugin does |
|---|---|---|
| Admin routes: `GET /admin/status`, `GET /admin/search`, `GET /admin/read-page`, `POST /admin/write-page` | `crates/ai-memory-mcp/src/admin.rs:762-807` | `AiMemoryClient.status`, `search`, `read_page`, `write_page` |
| Hook routes: `POST /hook`, `POST /hook/batch`, `GET /handoff` | `crates/ai-memory-hooks/src/router.rs:942-956` | `send_hook`, `drain_spool`, `fetch_handoff` |
| `/admin/status` nests the lifetime counters under `counts` | `admin.rs:1358-1359` | `hermes ai-memory status` reads `counts` |
| Search hits are `PageHit { id, path, title, snippet, rank }`; the relevance field is `rank`, not `score` | `crates/ai-memory-store/src/reader.rs:1426` | the plugin never reads a `score` |
| Search snippets are HTML: `<mark>` around matches and escaped entities | `reader.rs:517` (`serialize_highlighted_snippet`) | snippets are decoded before they are injected (`_plain_snippet`) |
| Search scope is all-or-nothing: a lone `workspace` or `project` is rejected with HTTP 400 | `admin.rs:2015-2020` (`handle_search`) | `search` sends the pair or neither |
| `write-page` answers `{page_id, path, ...}` with no `ok`; `page_id` is authoritative | `admin.rs:8895` (`handle_write_page`) | a write is confirmed by `page_id`; a result without one is a tool failure |
| A page keeps a pin only if the write resends `pinned` | `admin.rs:8895` | `write_page` reads the live page first and resends its pin |
| `/hook` answers 202 **before** it stores the event | `router.rs:1153-1165` | a failed hook is spooled and replayed (`spool.py`) |
| `/hook/batch` answers a saturated batch with 429 **and** a valid ack listing what it committed | `router.rs:1484-1487` (`HookBatchAck::indexed`) | the drain reads the ack even on 429, so committed events are not re-sent |
| `ingest_key` dedupes a replay; keys are kept for 30 days | `crates/ai-memory-store/src/ops.rs:3969` (`INGEST_KEY_TTL_MICROS`) | each event gets a random `uuid4` key, stored with the spooled event so a replay keeps it |
| `pre-compact` (also `PreCompact`, `PreCompress`) is a hook event that checkpoints `sessions/<id>.md` without ending the session | `crates/ai-memory-hooks/src/payload.rs:586` | `on_pre_compress` sends `pre-compact` with the session id only |
| `/handoff` returns raw markdown; **200 with an empty body** means no handoff; 403 means one exists but was refused | `router.rs:2153-2178` (`handle_handoff`) | an empty body is "no handoff", 403 is an error |
| Bearer auth, port 49374 by default | `docs/use-cases.md:228` | `Authorization: Bearer <token>`; default `server_url` `http://127.0.0.1:49374` |

### `.ai-memory.toml` markers

| Contract | Upstream (v3.6.7) | What the plugin does |
|---|---|---|
| The walk stops at the first marker that declares more than `[capture]`; capture-only markers are transparent | `crates/ai-memory-cli/src/marker.rs:1259` (`declares_more_than_capture`) | the same key set, including `inject_on_subagent_start`, `deliver_on_session_start`, `inbox_notice_on_prompt`, `default_result_limit`, `min_relevance` (`config._marker_declares_settings`, `_MARKER_QUOTED_SETTINGS`, `_MARKER_FLAG_SETTINGS`) |
| A settings marker that pins no workspace resolves the server's `default` workspace | `crates/ai-memory-core/src/lib.rs:45` (`DEFAULT_WORKSPACE_NAME`) | `resolve_scope` returns workspace `default` with source `default`, which may write |
| The handoff delivery flag is read **outside** `[recovery]`; the recovery flag inside it (both are `deliver_on_session_start`) | `crates/ai-memory-cli/src/commands/hook_capture.rs:850`, `marker.rs:1511` | `marker_routing` reads them the same way |
| Clients forward the marker's routing params (`project_strategy`, `drop_subagent`, `default_global`, `briefing`, `briefing_budget`, `profile_contribute`, `profile_consume`, `default_result_limit`, `min_relevance`, `handoff`, `recovery`, identity) on hook and handoff requests; the delivery flags are honoured only when the client sends them | `docs/marker-file.md` ("hook capture and handoff lookup send the same … query params") | `marker_routing` builds them; `send_hook` and `fetch_handoff` forward them |
| The walk stops at `$HOME` for a directory inside it; outside `$HOME`, at the nearest directory holding a `.git` entry (any that exists, file or directory), else at `cwd` itself | `crates/ai-memory-cli/src/marker.rs:974-1039` (`find_marker_with_home`), `marker.rs:1422` (`checkout_root`) | `config._marker_walk_boundary` and `_checkout_root` use the same rule, so Hermes and the other hook clients resolve the same project |
| A marker is read line by line as UTF-8 with an optional BOM | `marker.rs` | the same, so a BOM does not hide `workspace` |

## Hermes Agent

| Contract | Upstream (v0.23.6) | What the plugin does |
|---|---|---|
| `MemoryProvider` has four abstract members: `name`, `is_available`, `initialize`, `get_tool_schemas` | `agent/memory_provider.py:84-167` | `AiMemoryProvider` implements them and the optional hooks |
| Tool schemas use the `parameters` key | `agent/memory_provider.py:167` | `get_tool_schemas` returns `parameters` |
| A provider loads from `memory.provider` alone; only `plugins.disabled` stops it, and the general plugin loader skips `exclusive` plugins | `plugins/memory/__init__.py:220-238`, `hermes_cli/plugins_discovery.py:297` | `plugin.yaml` declares `kind: exclusive`; the docs say `hermes plugins enable` is optional |
| `hermes plugins enable` adds the plugin to the allow-list and removes it from `plugins.disabled` | `hermes_cli/plugins_cmd.py:744` | — |
| Plugin CLI commands exist only for the **active** memory provider | `plugins/memory/__init__.py:661-703` (`discover_plugin_cli_commands`) | `hermes ai-memory …` needs ai-memory active |
| `register_cli` receives the plugin's own `ArgumentParser`, not a subparsers action | `hermes_cli/main.py:3012` | `register_cli(parser)` adds a subparser group to it |
| A hyphenated provider's `<name>_command` handler is never found (`ai-memory_command` is not an identifier) | `plugins/memory/__init__.py:701` | each subparser sets its own `func` |
| `python_dependencies` are checked, not installed: a missing one is reported with `hermes pm repair` | `hermes_cli/plugins_loader.py:549`, `agent/agent_init_plugin_deps.py:32` | `plugin.yaml` declares `httpx`; the install guide says to install it |
| A memory provider is imported as a package, so its modules load as `<package>.<stem>` | `plugins/memory/__init__.py:289-298` (`_load_package`), `hermes_cli/plugins_loader.py:879-880` | sibling imports are relative, with an absolute fallback; the plugin never touches `sys.path` |
| `cwd` reaches `initialize()` only when `agent.session_cwd` is set, which the classic CLI and `hermes -z` do not do | `agent/agent_init_memory_provider.py:153-154` | the session directory falls back to `agent.runtime_cwd.resolve_agent_cwd()` (`agent/runtime_cwd.py:107`), after `AI_MEMORY_CWD`; which itself ends at `os.getcwd()` (`runtime_cwd.py:107-109`) |
| Provider threads should inherit context through `spawn_context_thread` | `agent/memory_provider.py:29` | `_spawn_worker` uses it when importable, else a daemon thread |
| External prefetch is abandoned after 8 s | `agent/memory_manager.py:43` (`_EXTERNAL_PREFETCH_TIMEOUT_S`) | search times out at 5 s |
| `on_memory_write` is called once per changed entry, for `add`, `replace`, `remove`; a `patch` reaches the provider as `replace` | `agent/memory_manager.py:823`, `:853`, `:873` | each call mirrors the **whole** live store |
| The native store lives in `get_memory_dir()` = `$HERMES_HOME/memories` | `tools/memory_tool.py:38` | the mirror reads `MEMORY.md` / `USER.md` there, else `<HERMES_HOME>/memories` |
| Prefetched recall is fenced in `<memory-context>` by Hermes; `system_prompt_block()` output is joined as is | `agent/memory_context.py:170`, `agent/memory_manager.py:378` | the handoff is fenced in `<ai-memory-handoff>` by the plugin |
| A tool exception is wrapped as `{"error": "Memory tool 'x' failed: <exception text>"}` | `agent/memory_manager.py:656` | tools return a result instead of raising, so no URL, query or credential reaches the model |
| `on_pre_compress` runs before compaction with the old session id still bound | `agent/conversation_compression.py:2833` | the `pre-compact` checkpoint goes to the session being compacted |
| `hermes memory setup` prompts for each schema field; a secret, and a free-text field that names an `env_var`, is saved to Hermes' `.env` | `hermes_cli/memory_setup.py:218-254` | tokens never reach `ai-memory.json` |

Not adopted yet, from Hermes v0.23.6: the `resumed` init kwarg, `on_turn_start(previous_message=...)`, `pre_compress_checkpoint_api_version = 2` and `requires_hermes` in `plugin.yaml`. The plugin is a best-effort v1 provider: it writes nothing from non-primary runs.

## History of alignment changes

| Version | Change | Issue / PR |
|---|---|---|
| 0.1.3 | Support the ai-memory 1.17 and 1.28 API shapes; the Hermes memory lifecycle and project scope; asynchronous recall; the marker's `[briefing]` opt-in; a Windows installer that parses in PowerShell 5.1 | #1, #2, #3, #4, #5, #6 |
| 0.2.0 | Session-directory fallback to `resolve_agent_cwd()`; workspace-only markers derive the project; marker walk rules match upstream; minimal `session-end` payload; `add`/`replace` mirroring vocabulary; `parameters` tool schemas; empty-200 handoff; Windows installers that pin a release; verified against ai-memory 3.2.0 | #7, #12, #13, #14, #15 |
| 0.2.1–0.2.2 | Relative sibling imports instead of `sys.path` (a bare `cli` shadowed Hermes' own); project-scoped recall by default | #8, #10, #16, #17 |
| 0.2.3 | Hook spool drained through `/hook/batch`; `mirror_native_memory` | #9, #11, #18, #19 |
| 0.2.4 | ai-memory 3.6.7 and Hermes 0.23.6: `register_cli(parser)`, the full marker boundary key set, the `default` workspace, batch acks read on 429, `ingest_key`, forwarded marker routing params, decoded snippets | #24, #25 |
| 0.3.0 | `pre-compact` checkpoints, canonical page paths, verified writes that keep a pin, scope-labelled recall, tool failures as results (ported from the EmanuelNog fork) | #26, #27, #28, #29 |
| 0.3.1 | Routing read from the marker the walk found; handoff flag outside `[recovery]`; random `ingest_key`; whole-file mirror for per-entry `on_memory_write`; fenced handoff | #30, #31 |
| Unreleased | Malformed `.git` metadata no longer aborts initialization on Windows with Python 3.13+; the checkout-root rule kept identical to upstream's; CI on Ubuntu and Windows | #32, #33 |

The [changelog](../CHANGELOG.md) has the detail of each.

## Checking a new upstream release

1. Clone both projects at the new tags (`git clone --depth 1 --branch <tag> …`).
2. For each row above, find the named symbol and confirm the behaviour. A changed signature, route, response field or marker key is drift.
3. Hermes: compare `agent/memory_provider.py`, `agent/memory_manager.py`, `agent/agent_init_memory_provider.py`, `plugins/memory/__init__.py` and `hermes_cli/memory_setup.py` with the previous tag.
4. ai-memory: compare `crates/ai-memory-mcp/src/admin.rs`, `crates/ai-memory-hooks/src/router.rs`, `crates/ai-memory-hooks/src/payload.rs`, `crates/ai-memory-cli/src/marker.rs` and `docs/marker-file.md`, `docs/external-lifecycle.md`.
5. Record the findings in an issue, fix them with a regression test each, and update the versions on this page and in the README.
