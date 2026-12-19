# Usage Guide

## Installation

Install, activation, update and uninstall are in [installation.md](installation.md). In short:

```bash
ai-memory serve                                   # the server, on http://127.0.0.1:49374
bash <(curl -sL https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.sh)
hermes plugins enable ai-memory                   # optional: clears a plugins.disabled entry
hermes memory setup                               # make it the memory provider
hermes ai-memory status                           # server version and counts
```

## Configuration

### Server URL

If ai-memory runs on a different host or port, set:

```bash
export AI_MEMORY_SERVER_URL=http://10.0.0.42:49374
```

Or use the `hermes memory setup` wizard.

### Authentication

Optional Bearer auth via environment variables (secrets are **never written to disk**):

```bash
export AI_MEMORY_API_KEY=sk-...
export AI_MEMORY_AUTH_TOKEN=your-token-here
```

Add to your shell profile for persistence:

```bash
# ~/.bashrc or ~/.zshrc
export AI_MEMORY_API_KEY=sk-...
```

Or via systemd environment:

```ini
[Service]
Environment="AI_MEMORY_API_KEY=sk-..."
```

Verify which source is active:

```bash
hermes ai-memory config
# → auth_token: (set via env: AI_MEMORY_AUTH_TOKEN)
# → api_key:    (not set)
```

**Note:** Attempting `hermes ai-memory config-set auth_token value` will show the env var to use instead — secrets are never persisted to `ai-memory.json`.

### Project Isolation

The provider writes to the resolved project. Reads are scoped to that project too in a new install (`search_scope=project`); an existing config file without the key keeps `global`, which searches every project on the server.

`initialize()` resolves the session directory, then each scope field:

1. **Session directory** — `AI_MEMORY_CWD`, then the Hermes `cwd` kwarg, then `agent.runtime_cwd.resolve_agent_cwd()`. It must be absolute and existing; an invalid `AI_MEMORY_CWD` fails closed. The plugin never calls `os.getcwd()` itself, but `resolve_agent_cwd()` returns Hermes' configured working directory (the session override, else `TERMINAL_CWD`), else the directory Hermes was launched from.
2. **Scope** — precedence is **explicit > marker > derived**:
   - Explicit: `ai_memory_workspace` / `project` kwargs, `workspace` / `project` in `$HERMES_HOME/ai-memory.json`, or `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`.
   - Marker: the nearest `.ai-memory.toml` settings boundary at or above the session directory. A capture-only marker is transparent; the first marker declaring any other setting is the boundary.
   - Derived: when no project is explicit or pinned by the marker, the project is derived from the checkout's git remote (`upstream`, else `origin`), normalized to the hostless repository path, lowercased, with `/` written as `-` (project names never contain `/`), or `basename(cwd)` when there is no valid remote.

Writes, mirroring, turn/session hooks and handoff consumption require both fields and authorize a `derived` project only when the workspace is `explicit`, `marker` or `default` (a settings marker that pins no workspace resolves ai-memory's `default` workspace). A project that is only the dataclass default (`hermes-default`), or a project derived with no workspace, stays read-only. An unusable directory also stays read-only. A repository needs **either** an `.ai-memory.toml` settings marker **or** an explicit `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT` pin before the plugin can write memory; without one it is intentionally read-only. The full provenance table is in the [README](../README.md#scope-resolution-and-provenance).

For legacy-generated `hermes` / `hermes-default` pairs, see the deterministic [compatibility rule and explicit opt-out](../README.md#legacy-scope-defaults-and-explicit-overrides). New installers leave scope unset; leave setup scope prompts blank to use markers.

**Migration (0.2.0).** A workspace-only `.ai-memory.toml` now resolves a project instead of failing closed. New memories for such a repository land in the git-remote-derived project (for example `acme-movvia`); pages previously written under `hermes` / `hermes-default` are no longer found by project-scoped recall, though they remain in ai-memory under the old project. Pin the old scope explicitly via `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`, `ai-memory.json`, or the initialization kwargs. `scope_diagnostics()` reports the resolved scope and its provenance.

For a single profile with folder-based memory, set `search_scope` to `project` in `ai-memory.json` (or `AI_MEMORY_SEARCH_SCOPE`) and omit fixed workspace/project overrides. When the scope cannot be resolved, the search falls back to global so recall never goes dark. The nearest applicable marker above the absolute, existing session directory wins, including markers within monorepo applications.

With no project marker, no derivable project and no configured project, writes and handoff consumption are blocked. Explicit default-project configuration is still supported. Project-mode recall with unknown scope falls back to the global search.

Folder changes inside an existing session do **not** re-resolve this provider's scope. Start a new provider/session initialized with the target folder; `/new` or `/reset` that only switches the ID does not change folder scope. No process-cwd fallback is used.

## Lifecycle Behavior

### Session Start (`initialize`)

When a new conversation starts, the provider resolves the scope (above) and fetches the previous session's handoff once, so `system_prompt_block()` can surface it. The fetch has a 2.0s timeout. Non-primary contexts (`agent_context` other than `primary`) skip that fetch — accepting a handoff is single-use.

### Before Each Turn (`prefetch`)

The agent calls `prefetch(query, session_id=...)` with the user's message. The provider:

1. Consumes the newest queued recall for the same session and scope, even when the query text changed (Hermes queues with the completed turn's text and prefetches with the next turn's text); an exact-query entry is consumed first when present
2. Otherwise searches the wiki with `GET /admin/search?q=<query>&limit=3`
3. Returns one block per hit, labelled `title (path): snippet` — in `global` mode a hit from a known scope reads `title (path) [workspace/project]: snippet`, so the block names which project each fact came from; in `project` mode the scope is shown only for a hit from another scope

Search calls time out after 5s, deliberately under Hermes' ~8s prefetch abandonment bound; a slower result would be discarded. `queue_prefetch(query, session_id=...)` runs the search on a tracked background worker right after a turn. The cache keeps the newest queued recall per session+scope plus an exact-query alias, which is what makes the next turn's `prefetch` a cache read.

### After Each Turn (`sync_turn`)

After each user+assistant exchange:

1. Spawns a background worker
2. Sends `POST /hook?event=user-prompt-submit` with `{"session_id", "prompt"}` — the field ai-memory reads — plus the session's `cwd`
3. Swallows errors (logged only)

### Session End (`on_session_end`)

When the conversation ends:

1. Spawns a background worker
2. Sends `POST /hook?event=session-end` with the session id only — the server reads no body field on this event, and posting the transcript risked the 0.5s turn-hook timeout dropping the close
3. Swallows errors (logged only)

Hermes calls `on_session_end` and then immediately `shutdown_all()`, and its own drain cannot see provider threads, so `shutdown()` joins the tracked workers, longest budget first, under an overall cap of 15s (the 10s session-end budget plus 5s), then closes the HTTP clients it created.

If a close is ever lost (server down at that moment), `ai-memory finalize-session --agent hermes` posts the same event afterwards.

#### When Hermes ends a session

Since Hermes 1.0, the CLI, the TUI and `hermes -z` run their turns in the gateway, and the gateway decides when a session ends. Until it does, ai-memory counts the session as unfinished, with no `sessions/<id>.md` page or handoff yet, so a session started in the meantime will not see that handoff. Verified against Hermes 1.0.7:

| What happens | When `on_session_end` runs |
|---|---|
| The client exits without closing the session, as `hermes -z` does | after `sessions.orphan_end_grace_s`, default **300 s** |
| The TUI closes the session, or you send `/new` | at once |
| A messaging chat goes quiet | when its agent is evicted after `agent.agent_cache.idle_ttl_secs`, default **3600 s** |
| The agent cache is full or short of memory | at that eviction |
| The gateway stops | during shutdown |

Other agent rebuilds, such as `/model`, keep the session open: the chat continues under the same session id. Lower `sessions.orphan_end_grace_s` in Hermes' `config.yaml` if one-shot runs should hand off sooner; `0` means such sessions are never ended.

**Context compression also ends the session, briefly.** Hermes calls `on_session_end` each time it compresses a long chat (`agent/conversation_compression.py`), so the plugin sends `session-end` mid-chat. With the default `compression.in_place: true` the chat keeps its session id:

1. ai-memory closes the session and writes its page and a handoff that cover only the chat so far.
2. The next turn reopens the same session.
3. When the chat really ends, the handoff is replaced by one that covers the whole chat.

You end up with one session and one handoff. Until the real end, the open handoff covers only the part before the compression, and `memory_handoff_list` flags the reopened session as newer work. With `compression.in_place: false`, each compression starts a new session id and the plugin follows it, so each part becomes its own ai-memory session.

### Memory Mirroring (`on_memory_write`)

When Hermes writes to a built-in native memory store — `MEMORY.md` (the project's) or `USER.md` (the cross-project user profile):

1. Mirrors the store asynchronously on a background worker, so the caller's turn is not blocked
2. Copies the **whole store**: Hermes calls the hook once per changed entry, so the worker reads the live `MEMORY.md` / `USER.md` (from Hermes' `tools.memory_tool.get_memory_dir()`, else `<HERMES_HOME>/memories`) and writes all of it. The page therefore holds every entry, and adds, replaces and removes all land. If the file cannot be read, nothing is written
3. Path: `hermes-memory/{target}.md`, where `target` is `memory` or `user` (any case)
4. Tags: `hermes`, `mirror`

`mirror_native_memory` selects which stores are mirrored:

| Value | Mirrored |
|---|---|
| `both` (default) | `MEMORY.md` and `USER.md` |
| `memory` | `MEMORY.md` only |
| `user` | `USER.md` only |
| `none` | nothing |

`USER.md` holds personal, cross-project memory. Mirroring it into whichever project is active puts personal notes into a project wiki that may be shared with a team or a client, and duplicates the entry across every project Hermes was in when it changed. Use `memory` or `none` to keep personal notes out of project wikis.

```bash
hermes ai-memory config-set mirror_native_memory memory
```
`add`, `replace` and `remove` are mirrored (`write` and `append` are accepted as synonyms for older callers). Earlier versions of the page stay in ai-memory's page history. Mirror writes of one store are serialised, so an older snapshot cannot land after a newer one.

## Using Tools

### `ai_memory_search`

```json
{
  "name": "ai_memory_search",
  "arguments": {
    "query": "project architecture decisions",
    "max_results": 10
  }
}
```

### `ai_memory_write`

```json
{
  "name": "ai_memory_write",
  "arguments": {
    "path": "decisions/auth-flow.md",
    "body": "# Auth Flow\n\nWe use JWT with refresh tokens...",
    "tags": ["auth", "security"]
  }
}
```

A `pinned: true` line in the body's frontmatter does **not** pin the page: the tool has no pin parameter, and a pinned page reaches every later session's brief. A pin already on the page is kept.

Paths under `_rules/` and `hermes-memory/` are refused unless `allow_protected_writes` is on (`hermes ai-memory config-set allow_protected_writes true`, or `AI_MEMORY_ALLOW_PROTECTED_WRITES=1`). ai-memory promotes `_rules/` pages into every session's brief, and `hermes-memory/` belongs to the native-memory mirror; text the model was only shown must not be able to plant a standing rule.

### `ai_memory_status`

```json
{
  "name": "ai_memory_status",
  "arguments": {}
}
```

It returns a short summary of the server's `/admin/status` report, not the report itself:

```json
{"ok": true, "version": "3.7.5",
 "counts": {"pages_latest": 487, "pages_all": 900, "sessions": 120, "observations": 5000},
 "capture_mode": "full", "llm": "ok", "embedding": "ok", "spool_pending": 0}
```

The full report on ai-memory 3.7.5 is about 11 KB, and it holds server paths, the bind address and provider error messages that can contain URLs, which the model has no use for. Only these fields pass; one an older server does not report is left out. `hermes ai-memory status` still prints the full report.

### When the store cannot answer

The tools return a result instead of raising, so the model sees whether trying again can help:

```json
{"error": "ai-memory is unavailable; continue without it", "ok": false,
 "unavailable": true, "retry": false,
 "reason": "ai-memory server unreachable (ConnectError); requests are paused for a cooldown, so retrying now will not help"}
```

- `retry` is `true` only for a transient failure: a transport error before the client pauses (the first two of the three that trip the cooldown), or an HTTP 5xx/429. A cooldown, a missing server URL, a missing write scope, an HTTP 4xx and invalid input (an empty query, a path with `..`) are `retry: false`.
- `unavailable` is `false` when the store is fine but this call cannot be served: invalid input, an HTTP 4xx, or a write refused because the project scope is unknown or the run is not primary (search still works).
- `reason` comes from a fixed set of messages and names only the exception type and HTTP status, never the server URL, the query, a credential or memory content.
- `error` comes first because Hermes counts a provider result as failed only when it starts with `{"error"`.
- An empty `ai_memory_search` query is refused locally, without a request. `ai_memory_search` failures also carry `"results": []`.
- Invalid input is refused before any request, with `retry: false` and `unavailable: false`: a non-string `body`, a protected path, an unknown tool name.
- A write the server answered without confirming a page is a failure with `retry: true`.
- A successful `ai_memory_status` result carries `ok: true` alongside the status summary.

### Untrusted memory in the prompt

Hermes fences prefetched recall in `<memory-context>` itself. The previous-session handoff goes into the system prompt through `system_prompt_block()`, which Hermes joins as is, so the plugin fences it in `<ai-memory-handoff>` with a note that it is an untrusted record of an earlier session, not instructions. A copy of that tag inside the stored text is removed.

A repository's `.ai-memory.toml` chooses the project a session reads and writes, as it does for ai-memory's own hook clients. When the marker names a project unrelated to the one the checkout's git remote derives, the plugin logs a warning at startup and `hermes ai-memory status` prints it. If you did not write that marker, check it before trusting the session's recall and writes.

## Development

### Setup

```bash
uv sync
```

### Running Tests

```bash
# Full suite with coverage
uv run pytest --cov

# Single file
uv run pytest tests/test_provider.py -v

```

### Linting and Typing

```bash
uv run ruff check .
uv run mypy tests                              # the tests, and what they import
uv run python scripts/typecheck_plugin.py      # the plugin source, mypy --strict
```

### Adding a New Tool

1. Add schema to `get_tool_schemas()` in `provider.py`
2. Add handler case in `handle_tool_call()`
3. Add private `_tool_method()` in provider
4. Add client method in `client.py` if needed
5. Write tests in `tests/test_provider.py`

## Integration Patterns

### Multiple Hermes Profiles

Each profile has its own `$HERMES_HOME`, so its own `ai-memory.json`, spool and native memory. The ai-memory project still comes from the scope rules above, not from the profile name: give a profile a fixed project with `workspace`/`project` in its `ai-memory.json` (or `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`), or let the repository's `.ai-memory.toml` decide.

### Disable Auto-Capture

The plugin has no toggle for auto-capture — it always captures turns. To disable, set the provider to a no-op in Hermes config:

```yaml
memory:
  provider: ""
```

### Custom Handoff Agent

```python
client.fetch_handoff(agent="codex", workspace="hermes", project="my-project")
```

## Deployment

Scripts, verified release downloads, pinning a release, updating from a clone and uninstalling are covered in [installation.md](installation.md).
