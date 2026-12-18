# ai-memory Hermes Memory Provider

Connects Hermes Agent to an [ai-memory](https://github.com/akitaonrails/ai-memory) server for long-term wiki memory: recall before each turn, turn and session capture, a mirror of Hermes' native memory, and search/write tools for the model.

Verified against ai-memory **3.7.5** and Hermes Agent **1.0.7** (and 0.23.6). Full documentation: <https://github.com/MrLuciano/ai-memory-hermes-plugin>.

## Quick Start

This folder goes in `$HERMES_HOME/plugins/ai-memory` (`HERMES_HOME` defaults to `~/.hermes`, or `%LOCALAPPDATA%\hermes` on Windows). The [installation guide](https://github.com/MrLuciano/ai-memory-hermes-plugin/blob/main/docs/installation.md) covers the scripts, which download a verified release; by hand:

```bash
mkdir -p "$HERMES_HOME/plugins/ai-memory"
cp -r * "$HERMES_HOME/plugins/ai-memory/"
hermes memory setup               # activate it (sets memory.provider)
hermes ai-memory status           # server version and counts
```

Hermes loads a memory provider from `memory.provider` alone. `hermes plugins enable ai-memory` is only needed to clear a `plugins.disabled` entry. `httpx` must be importable by Hermes; Hermes reports it when missing but does not install it.

## Tools

- `ai_memory_search` — search the wiki
- `ai_memory_write` — write or update one page
- `ai_memory_status` — server health and counts

A tool never raises: a failure is a result with `error`, `ok: false`, `unavailable`, `retry` and a `reason` that names no URL, query, credential or memory content. `ai_memory_write` ignores a `pinned: true` line in the body and refuses `_rules/` and `hermes-memory/` paths unless `allow_protected_writes` is on.

## Commands

`hermes ai-memory …` exists while ai-memory is the active provider:

| Command | Does |
|---|---|
| `status` | server reachability, version and counts; warns when the directory's marker names an unrelated project |
| `config` | effective settings, and where each secret comes from |
| `config-set KEY VALUE` | saves a setting to `ai-memory.json`; a secret is refused and never echoed |
| `link` | symlinks `$HERMES_HOME/plugins/ai-memory` to this folder |
| `update [--ref TAG]` | downloads a release, checks its `SHA256SUMS`, backs up and replaces this folder |

## Settings

`$HERMES_HOME/ai-memory.json` holds `server_url`, `search_scope`, `mirror_native_memory`, `allow_protected_writes` and optional `workspace` / `project`. Environment variables win over the file:

| Variable | Default | Effect |
|---|---|---|
| `AI_MEMORY_SERVER_URL` | `http://127.0.0.1:49374` | server address |
| `AI_MEMORY_AUTH_TOKEN` / `AI_MEMORY_API_KEY` | — | Bearer token; **environment only**, never written to the file |
| `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT` | — | pin the scope, outranking the marker |
| `AI_MEMORY_CWD` | — | session directory, outranking Hermes' |
| `AI_MEMORY_SEARCH_SCOPE` | `global` (`project` for new installs) | how far recall reaches |
| `AI_MEMORY_MIRROR_NATIVE_MEMORY` | `both` | `both`, `memory`, `user` or `none` |
| `AI_MEMORY_ALLOW_PROTECTED_WRITES` | off | let the write tool write `_rules/` and `hermes-memory/` |

A token over plain `http://` to a host that is not loopback travels unencrypted; the plugin logs a warning.

## Search and directory scope

`search_scope` is `global` (every project on the server) or `project` (the resolved workspace/project only). New installs get `project`; an existing file without the key keeps `global`. When the scope cannot be resolved, project mode falls back to the global search so recall never goes dark.

At initialization the plugin takes the session directory from `AI_MEMORY_CWD`, Hermes' `cwd` kwarg, or `agent.runtime_cwd.resolve_agent_cwd()`. It must be absolute and existing. The plugin never calls `os.getcwd()` itself, but `resolve_agent_cwd()` falls back to the directory Hermes was launched from. The nearest `.ai-memory.toml` settings marker at or above it decides the scope, as it does for ai-memory's other clients; a capture-only marker is transparent, so in a monorepo `apps/billing/src` uses `apps/billing/.ai-memory.toml` before the root one.

Scope precedence is **explicit > marker > derived**:

- **Explicit:** `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`, `workspace` / `project` in `ai-memory.json`, or initialization kwargs.
- **Marker:** `workspace` and `project` from the marker. A settings marker that pins no workspace resolves ai-memory's `default` workspace.
- **Derived:** with no project explicit or pinned, the project comes from the git remote (`upstream`, else `origin`) as the hostless path, lowercased, `/` written as `-`; or `basename(cwd)` without a remote.

Writes, capture, mirroring and handoff consumption need both a workspace and a project, from a marker or an explicit pin; a derived project writes only with an explicit, marker or `default` workspace. Otherwise the session recalls but never writes. Cron and subagent runs never write.

When a marker names a project unrelated to the one the git remote derives, the plugin logs a warning at startup and `hermes ai-memory status` shows it: a cloned repository's marker chooses where the session reads and writes.

Changing folders inside a session does not change its scope; start a new session in the target folder.

**Migration (0.2.0).** Repositories that previously resolved no project now write to the derived one, so pages written earlier under `hermes` / `hermes-default` are no longer found by project-scoped recall; they are still in ai-memory. Pin the old scope explicitly to keep using it. Legacy-generated `hermes` / `hermes-default` pairs no longer pin project-mode sessions; `scope_origin=explicit` keeps an intentional pair.

## Lifecycle

| Hermes calls | The plugin |
|---|---|
| `initialize` | resolves the scope; fetches the previous session's handoff once |
| `system_prompt_block` | adds the handoff, fenced in `<ai-memory-handoff>` and marked as an untrusted record, not instructions |
| `queue_prefetch` / `prefetch` | searches in the background after a turn; the next turn reads the cached result |
| `sync_turn` | sends the turn as a `user-prompt-submit` hook |
| `on_pre_compress` | sends `pre-compact`, so the session is checkpointed before compaction |
| `on_session_end` | sends `session-end` with the session id only |
| `on_memory_write` | mirrors the native store (below) |
| `shutdown` | joins its background workers, under a 15 s cap, and closes its HTTP clients |

A hook the server did not take is kept in `$HERMES_HOME/.ai-memory-hook-spool` (private: `0700` / `0600`, no token) and replayed after the next successful hook, each event with its own `ingest_key`. Events expire after 7 days or 5 refusals.

## Native memory mirroring

After each change Hermes makes to its native `MEMORY.md` (the project's) or `USER.md` (the cross-project user profile), the plugin reads the live file and writes the whole store to `hermes-memory/memory.md` or `hermes-memory/user.md`. If the file cannot be read, nothing is written. `mirror_native_memory` selects the stores:

| Value | Mirrored |
|---|---|
| `both` (default) | `MEMORY.md` and `USER.md` |
| `memory` | `MEMORY.md` only |
| `user` | `USER.md` only |
| `none` | nothing |

`USER.md` holds personal, cross-project memory. Mirroring it puts personal notes into whichever project wiki is active, which may be shared with a team or a client. Use `memory` or `none` to keep them out:

```bash
hermes ai-memory config-set mirror_native_memory memory
```

## Requirements

- Python 3.10+ and `httpx` 0.28+
- Hermes Agent 0.23.x–1.0.x
- an ai-memory 3.x server, local or on the LAN

Troubleshooting: <https://github.com/MrLuciano/ai-memory-hermes-plugin/blob/main/docs/common-problems.md>.
