# Reference

## Configuration

### `AiMemoryConfig`

Dataclass in `config.py`. Fields:

| Field | Type | Default | Description |
|---|---|---|---|
| `server_url` | `str` | `http://127.0.0.1:49374` | ai-memory HTTP API endpoint |
| `api_key` | `str` | `""` | API key (Bearer token) |
| `auth_token` | `str` | `""` | Auth token alias |
| `workspace` | `str` | `"hermes"` | ai-memory workspace name |
| `project` | `str` | `"hermes-default"` | ai-memory project name |
| `mirror_native_memory` | `str` | `"both"` | native stores mirrored into the wiki: `both`, `memory`, `user` or `none` |
| `allow_protected_writes` | `bool` | `False` | let `ai_memory_write` write under `_rules/` and `hermes-memory/` |
| `search_scope` | `str` | `"global"` | `global` (every project on the server) or `project` (isolated recall); other values are rejected. New installs write `"project"`; an existing file without the key keeps `global`. |

Precedence: **env vars > file config > defaults**

### Config File Location

`$HERMES_HOME/ai-memory.json`

The file (and `.ai-memory.toml`) is read as UTF-8 with an optional BOM, as PowerShell 5.1 writes.

### Environment Variables

| Variable | Default | Effect |
|---|---|---|
| `AI_MEMORY_SERVER_URL` | `http://127.0.0.1:49374` | server address |
| `AI_MEMORY_API_KEY` | `""` | Bearer token (env-only, never persisted) |
| `AI_MEMORY_AUTH_TOKEN` | `""` | Bearer token alias (env-only, never persisted) |
| `AI_MEMORY_WORKSPACE` | `""` | explicit workspace, outranking marker and derivation |
| `AI_MEMORY_PROJECT` | `""` | explicit project, outranking marker and derivation |
| `AI_MEMORY_CWD` | `""` | session directory, outranking the Hermes `cwd` kwarg and `resolve_agent_cwd()` |
| `AI_MEMORY_SEARCH_SCOPE` | `global` | `global` or `project` |
| `AI_MEMORY_MIRROR_NATIVE_MEMORY` | `both` | which native stores are mirrored: `both`, `memory`, `user` or `none` |
| `AI_MEMORY_ALLOW_PROTECTED_WRITES` | off | `1`/`true`/`yes`/`on` lets `ai_memory_write` write under `_rules/` and `hermes-memory/` |

A token sent over plain `http://` to a host that is not loopback travels unencrypted; the client logs a warning when that is configured.

### Scope Resolution

`initialize()` resolves the session directory first, then each scope field.

**Session directory** (absolute and existing):

1. `AI_MEMORY_CWD`
2. the `cwd` kwarg from Hermes (only supplied when `agent.session_cwd` is set)
3. `agent.runtime_cwd.resolve_agent_cwd()` — guarded import, absent when Hermes is not importable

A path must be absolute and existing. An invalid `AI_MEMORY_CWD` fails closed rather than falling through to the kwarg or `resolve_agent_cwd()`, and the plugin never calls `os.getcwd()` itself. `resolve_agent_cwd()` returns Hermes' configured working directory (the session override, else `TERMINAL_CWD`), else the directory Hermes was launched from.

**Scope** — `config.resolve_scope(cwd, *, explicit_workspace="", explicit_project="")` applies **explicit > marker > derived** per field and returns `workspace`, `project`, `workspace_source`, `project_source` (each `explicit`, `marker`, `derived`, `default` for the workspace only, or empty) and `source` (the project's source when a project resolved, else the workspace's). It returns `{}` for an unusable directory.

1. **Explicit** — `ai_memory_workspace` / `project` kwargs, `workspace` / `project` in `ai-memory.json`, or `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`. A non-default programmatic `AiMemoryConfig.project` is treated as explicit for derivation, but never outranks a marker.
2. **Marker** — the nearest `.ai-memory.toml` settings boundary at or above the session directory.
3. **Derived** — when no project is explicit or pinned by the marker, the project comes from the checkout's git remote (`upstream` first, then `origin`), normalized to the hostless repository path, lowercased, with `/` written as `-` (`git@github.com:acme/movvia.git` → `acme-movvia`; project names never contain `/`). Without a valid remote, `basename(cwd)` is used.

**Marker walk rules:**

- The walk boundary is `$HOME` when the directory is inside it. Outside `$HOME` it stops at the nearest checkout root: a directory containing a `.git` entry, file or directory, including worktrees/submodules. As in ai-memory's own clients, any `.git` that exists counts, even a leftover one git refuses, so every agent resolves the same project in the same directory. A directory outside `$HOME` in no checkout checks only itself.
- The boundary is the first marker that declares **more than `[capture]`**, matching upstream's `declares_more_than_capture`. A `[briefing]`-only or otherwise settings-bearing marker is a boundary, so an outer marker's project does not leak through.
- A capture-only marker is transparent. A routes-only marker is also transparent: routes are not settings.
- Markers are read as UTF-8 with an optional BOM; a leading BOM does not hide `workspace`/`project`.

**Authorization.** Writes, mirroring, turn/session hooks and handoff consumption require a non-empty workspace and project, plus one of:

| Project provenance | Workspace provenance | Writes |
|---|---|---|
| `explicit` or `marker` | any | yes |
| `derived` | `explicit` or `marker` | yes |
| `derived` | `default` (a settings marker that pins no workspace resolves to ai-memory's `default` workspace) | yes |
| `derived` | empty | no (read-only) |
| empty (dataclass default only) | any | no (read-only) |

A project that is only the dataclass default (`hermes-default`), or a `derived` project with no workspace, does not authorize writes. An unusable directory resolves no scope and stays read-only. A repository needs **either** an `.ai-memory.toml` settings marker (pinning `workspace`, or declaring any other setting, which resolves the `default` workspace) **or** an explicit `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT` pin before the plugin can write; without one it is intentionally read-only.

The documented workspace-only marker (`.ai-memory.toml` requires `workspace`, `project` is optional) therefore authorizes writes via a derived project. Repositories that previously resolved no project now write to the derived one; pages written earlier under `hermes` / `hermes-default` are no longer found by project-scoped recall. See [Migration](../README.md#migration-workspace-only-markers).

`search_scope=global` preserves legacy global search; `search_scope=project` applies the resolved scope to every provider search/prefetch. When the scope cannot be resolved, project mode falls back to the global search rather than returning an error — the operator asked for narrower recall, not for none. `scope_diagnostics()["search_scope_fallback"]` reports when the fallback is in effect.

**No dynamic directory-scope switching:** the memory-provider contract supplies the session directory at `initialize()`, not the updated live agent cwd. A new initialized provider with the target directory is required; `on_session_switch()` updates the session ID and invalidates recall, but does not re-resolve cwd. See the [Hermes contract](https://hermes-agent.nousresearch.com/docs/developer-guide/memory-provider-plugin).

Legacy-generated default pairs are exempt from explicit file precedence only in project mode and only for the narrow format documented in [Legacy scope defaults](../README.md#legacy-scope-defaults-and-explicit-overrides). `scope_origin=explicit` preserves an intentional default pair; saving nonblank scope values records that metadata. Install/update defaults and blank setup answers do not pin projects. Loading never writes migration changes to the profile.

### Config Schema (for `hermes memory setup`)

| Key | Secret | Env Only | Env Var | Default |
|---|---|---|---|---|
| `server_url` | no | no | — | `http://127.0.0.1:49374` |
| `api_key` | yes | yes | `AI_MEMORY_API_KEY` | `""` |
| `auth_token` | yes | yes | `AI_MEMORY_AUTH_TOKEN` | `""` |
| `workspace` | no | no | — | `""` (directory routing) |
| `project` | no | no | — | `""` (directory routing) |
| `search_scope` | no | no | — | `"project"` (new installs) |
| `mirror_native_memory` | no | no | `AI_MEMORY_MIRROR_NATIVE_MEMORY` | `"both"` |
| `allow_protected_writes` | no | no | — | `false` |

`allow_protected_writes` lets the model's `ai_memory_write` write under `_rules/` and `hermes-memory/`. It is off by default: a `_rules/` page reaches every later session's brief, so text the model was only shown must not be able to plant one.

The **Env Var** column is the schema's `env_var`. `hermes memory setup` saves a secret, and a typed answer for a field without choices that names one, to Hermes' `.env`, where it outranks `ai-memory.json`. Every `AI_MEMORY_*` variable in the table above is read whatever this column says. So only secrets and fields with fixed choices name one: a typed `allow_protected_writes` answer saved to `.env` would make a later `config-set` silently not apply.

**Env Only** fields are never written to `ai-memory.json`. They must be set via environment variables.

## `AiMemoryClient`

Typed HTTP wrapper in `client.py`. Accepts `AiMemoryConfig`. Persistent `httpx.Client` with connection pooling.

### Methods

#### `search(query, workspace=None, project=None, limit=3) → list[dict]`

**HTTP:** `GET /admin/search?q=<query>&limit=<n>&workspace=<ws>&project=<proj>`  
**Timeout:** 5s (`SEARCH_TIMEOUT`, under Hermes' ~8s prefetch abandonment bound)  
**Raises:** `httpx.HTTPStatusError` on non-2xx

Scope is all-or-nothing: the pair is sent only when both are non-empty, and a lone `workspace` or `project` is rejected upstream with HTTP 400 (`workspace and project must be provided together`). Passing neither searches globally.

Hits upstream are `PageHit { id, path, title, snippet, rank }`; global hits additionally carry `workspace` and `project`. The relevance field is **`rank`** — there is no `score`.

#### `normalise_page_path(path) → str`

The canonical wiki path: `\` becomes `/`, leading `./` and `/` and repeated `//` are removed, `.` segments are dropped, and `.md` is appended when missing. Raises `ValueError` for `..`, an empty path or a Windows drive prefix. ai-memory keys a page by its literal path, so `x` and `x.md` would otherwise be two live pages.

#### `read_page(path, workspace, project) → dict | None`

**HTTP:** `GET /admin/read-page?workspace=<ws>&project=<proj>&path=<path>`  
**Timeout:** 2s (`READ_TIMEOUT`)  
**Raises:** `httpx.HTTPStatusError` on non-2xx other than 404

Returns `{ path, workspace, project, title, body, frontmatter, served_from?, expired? }`, or `None` for a missing page or an unknown project (both 404). There is no `page_id`.

#### `write_page(path, body, tags=None, tier=None, pinned=None, workspace="", project="", *, honour_body_pin=True) → dict`

**HTTP:** `GET /admin/read-page`, then `POST /admin/write-page`  
**Timeout:** 2s for the read, 10s for the write  
**Raises:** `ValueError` locally when `workspace` or `project` is empty or the path cannot be made canonical; `httpx.HTTPStatusError` on non-2xx; `httpx.TimeoutException` when the write times out twice

Both scope fields are required by the server. The plugin fails locally with a clear error rather than sending an incomplete body the server would reject with 422.

The path is normalised first. The live page is then read. If the `.md` page does not exist but a page saved before canonical paths does (`_rules/x` for `_rules/x.md`), that legacy page is updated in place instead of being left live next to a new one. Then:

- **a pin survives**. ai-memory removes a pin that a write does not resend, so with `pinned=None` (the default) `pinned` is sent when the live page is pinned or the body's own frontmatter declares `pinned: true`. An explicit `pinned=True` or `pinned=False` wins, so `pinned=False` unpins. With `honour_body_pin=False` a `pinned: true` line in the body is ignored and only the live pin (or an explicit `pinned`) decides; `ai_memory_write` uses this, since the tool has no pin parameter;
- **a write that would change nothing is skipped**: same body, tags, tier and pin as the live page. A tags-only or tier-only change is still written;
- **the result says what it replaced**: `existed` and `previous_chars`. `existed` is omitted when the read failed, which never blocks the write.

On a write timeout the page is read back: if the body landed, the result carries `recovered_after_timeout: true`; otherwise the full payload is resent once (harmless if it did land, since ai-memory skips an identical version).

Returns the server's `{ "page_id": "...", "path": "...", "checkpoint"?: ..., "manifest_warning"?: ... }` plus `existed` / `previous_chars`, or `{ "ok": true, "path", "unchanged": true, ... }` when nothing was sent. The server's response has no `ok` field; `page_id` is authoritative.

#### `status() → dict`

**HTTP:** `GET /admin/status`  
**Timeout:** 5s

Returns the server's status report (`{}` if the body is not a JSON object). The lifetime counters are nested under `counts` (`pages_latest`, `pages_all`, `sessions`, `observations`, `evidence_rows`), alongside `version` and `data_dir`.

#### `send_hook(event, session_id, payload=None, workspace=None, project=None, cwd=None, timeout=None) → None`

**HTTP:** `POST /hook?event=<event>&session_id=<sid>&workspace=<ws>&project=<proj>&cwd=<cwd>`  
**Timeout:** `timeout` when given, else `HOOK_TIMEOUT` (0.5s); the provider passes `SESSION_END_TIMEOUT` (10s) for `session-end` and `PRE_COMPACT_TIMEOUT` (2s) for `pre-compact`  
**Errors:** Swallowed (logged as a warning) and the event spooled

Not sent while the client is paused, but spooled (when a spool directory is configured) and replayed by the next drain: after `FAILURE_THRESHOLD` (3) consecutive transport failures it stops calling the server for `COOLDOWN_SECONDS` (60s), and `last_failure()` explains why. A successful request clears that state.

#### `close() → None`

Closes the pooled HTTP connections. The provider closes the clients it created at `shutdown()`.

#### `fetch_handoff(agent="hermes", cwd=None, workspace=None, project=None) → str | None`

**HTTP:** `GET /handoff?agent=<agent>&cwd=<cwd>&workspace=<ws>&project=<proj>`  
**Timeout:** 2.0s (`HANDOFF_TIMEOUT`)  
**Returns:** the markdown handoff, or `None` for a blank body

The server returns **HTTP 200 with an empty body** when there is no handoff, so the empty-body path — not only 404 — is the real no-handoff signal. A `403` means a handoff exists but was refused and is raised like any other non-2xx.

The client also forwards the nearest settings marker's routing params, as upstream's hook clients do: `briefing` / `briefing_budget` when the marker opts into `[briefing] inject_on_session_start`, the `handoff` and `recovery` delivery flags, `project_strategy`, `drop_subagent`, `default_global`, `default_result_limit`, `min_relevance`, `profile_contribute`, `profile_consume`, and the identity set (`identity`, `identity_style`). The delivery flags matter: the server keeps no per-project copy, so a repository that opts out of the session-start handoff is honoured only when the client sends `handoff=0`. `send_hook` forwards the same params except the briefing pair, which belongs to the handoff fetch.

## `AiMemoryProvider`

Implements `MemoryProvider` ABC in `provider.py`.

### Properties

- `name → "ai-memory"`

### Methods

- `is_available() → bool` — checks `server_url` is non-empty
- `unavailable_reason() → str` — the missing `server_url`, or the recorded transport failure; `""` while healthy
- `initialize(session_id, **kwargs)` — resolves the session directory and scope, reloads config, fetches the handoff once (skipped in non-primary contexts)
- `get_config_schema() → list[dict]`
- `save_config(values, hermes_home) → list[str]` — returns list of skipped secret keys. Upstream declares `save_config` as `-> None`; this provider returns the skipped list, which is the documented real behaviour here.
- `get_tool_schemas() → list[dict]` — OpenAI function schemas (the `parameters` key)
- `handle_tool_call(name, args) → str` (returns JSON string). Every failure is a result, not an exception: `{"error", "ok": false, "unavailable", "retry", "reason"}`; see the guide's *When the store cannot answer*. That includes an unknown tool name, a non-string `body`, a protected path (`_rules/`, `hermes-memory/`) without `allow_protected_writes`, and a write the server answered without confirming a page. `ai_memory_status` returns `ok: true` with a summary of the server report: `version`, `counts` (`pages_latest`, `pages_all`, `sessions`, `observations`), `capture_mode`, `llm` and `embedding` (each provider's status) and `spool_pending`; fields the server does not report are left out.
- `system_prompt_block() → str` — a fixed line, plus the previous-session handoff fenced in `<ai-memory-handoff>` with a note that it is an untrusted record, not instructions (Hermes fences prefetch recall itself, but not this block)
- `prefetch(query, *, session_id="") → str` — consumes the newest queued recall for the session+scope (exact-query entry first), else searches; each hit is labelled `title (path): snippet`, with ` [workspace/project]` after the path for a global hit (in `project` mode only when the hit is from another scope)
- `queue_prefetch(query, *, session_id="")` — background worker; captures client/scope and caches the newest result per `(session_id, search_scope, workspace, project)` plus an exact-query alias; initialization/session switches discard stale results, and so does a later `prefetch` that already searched for itself (each queued recall carries a ticket)
- `recall_status() → RecallStatus | None` — hit count of the last `prefetch`, `None` when it injected nothing
- `sync_turn(user, assistant, *, session_id="", **kwargs)` — background worker
- `on_session_end(messages, **kwargs)` — background worker; sends the session id, never the transcript
- `on_memory_write(action, target, content, metadata=None)` — on `add` / `replace` / `remove`, a background worker reads Hermes' live `MEMORY.md` / `USER.md` (`tools.memory_tool.get_memory_dir()`, else `<HERMES_HOME>/memories`) and writes the whole store to `hermes-memory/<store>.md`; `content` is not used for the body, and nothing is written when the file cannot be read. `target` is the native store name (`memory` or `user`, any case); `mirror_native_memory` selects which stores are mirrored (`both` / `memory` / `user` / `none`), and an unrecognised target is not mirrored. Mirror writes of one store are serialised
- `shutdown()` — joins this provider's tracked background workers, longest budget first, under an overall cap of `_MAX_SHUTDOWN_JOIN_TIMEOUT` (15s: the 10s session-end budget plus 5s), then closes the HTTP clients it created
- `scope_diagnostics() → dict` — local, allowlisted snapshot: `cwd_received`, `cwd_source`, `cwd_normalized`, `search_scope`, `workspace`, `project`, `workspace_source`, `project_source`, `remote_project`, `marker_project_mismatch`, `scope_known`, `writes_allowed`, `project_search_allowed`, `search_scope_fallback`. `marker_project_mismatch` is true when the repository's `.ai-memory.toml` names a project unrelated to the one its git remote derives; the provider also logs a warning at `initialize()`

Background workers use Hermes' `agent.memory_provider.spawn_context_thread` when importable (inheriting contextvars for profile isolation and per-turn secret scope) and fall back to a daemon thread. Threads are tracked so `shutdown()` can join them; Hermes' own drain only covers its manager executor.

## CLI (`register_cli`)

Registered via `register_cli(parser)` in `cli.py`. Hermes passes the plugin's own `ArgumentParser` (`hermes ai-memory`), and the subcommands are added under a subparser group on it.

### Subcommands

#### `hermes ai-memory status`

Checks ai-memory server reachability. Prints the server version and the page / session / observation counts read from `counts`. In a directory whose `.ai-memory.toml` names a project unrelated to the checkout's git remote, it also prints a warning.

#### `hermes ai-memory config`

Displays active config values (secrets show their source: env var or not set).

#### `hermes ai-memory config-set <key> <value>`

Sets a config value. Secrets (`api_key`, `auth_token`) are rejected with instructions to use the corresponding environment variable instead; the value itself is not printed back.

#### `hermes ai-memory link`

Creates a symlink `$HERMES_HOME/plugins/ai-memory → <plugin_dir>`.

#### `hermes ai-memory update [--ref TAG] [--insecure-skip-verify]`

Downloads the latest GitHub release (or tag `--ref` / `AI_MEMORY_PLUGIN_REF`) as `ai-memory-hermes-plugin.zip`, checks it against the release's `SHA256SUMS`, backs up the current install to `$HERMES_HOME/.ai-memory-backups/` and copies the new plugin in. The config is kept; a missing one is created with `search_scope: "project"`. `REPO_TARBALL_URL` overrides the source but must be `https://` and needs `REPO_SHA256`, unless `--insecure-skip-verify`. `UPDATE_FROM_LOCAL=true` copies from the local repository instead (not for a symlink install).

## `plugin.yaml`

```yaml
name: ai-memory
version: 0.3.4
description: "ai-memory wiki-backed long-term memory provider"
kind: exclusive
python_dependencies:
  - httpx
```

## `register(ctx)`

Entry point in `__init__.py`:

1. Resolves config: file (`$HERMES_HOME/ai-memory.json`) → env var overrides (env wins; secrets come only from env)
2. Creates `AiMemoryConfig` with merged values (secrets env-only, never persisted)
3. Instantiates `AiMemoryProvider(config=config)`
4. Calls `ctx.register_memory_provider(provider)`

## Install Scripts

| Platform | Script | Requirements | Behavior |
|---|---|---|---|
| Linux/macOS | `scripts/install.sh` | `curl`, `tar`, `sha256sum` or `shasum` | Symlinks plugin from local repo; downloads and verifies the latest release when run via `bash <(curl ...)` |
| Windows | `scripts/install.ps1` | PowerShell 5.1+ with .NET | Creates junction from local repo; downloads and verifies the latest release when run via `iex` |
| Linux/macOS | `scripts/uninstall.sh` | `bash` | Removes plugin directory/symlink; disables plugin in Hermes if CLI exists |
| Windows | `scripts/uninstall.ps1` | PowerShell 5.1+ | Removes plugin directory/junction; disables plugin in Hermes if CLI exists |
| Linux/macOS | `scripts/update.sh` | `curl`, `tar`, `sha256sum` or `shasum` | Downloads and verifies the latest release, backs up old install, preserves config |
| Windows | `scripts/update.ps1` | PowerShell 5.1+ with .NET | Downloads and verifies the latest release, backs up old install, preserves config |

### Verified downloads

The scripts and `hermes ai-memory update` download a GitHub **release**, never the `main` branch. The `release-assets` workflow attaches `ai-memory-hermes-plugin.tar.gz`, `ai-memory-hermes-plugin.zip` and `SHA256SUMS`, built with `git archive` from the tag, to every published release; run it by hand (`workflow_dispatch`, input `tag`) to add them to an existing one. The archive is checked against `SHA256SUMS` before it is unpacked, and a missing or mismatched checksum aborts. That proves the download is the file the release published; it does not protect against a compromised repository account. To install `main`, clone the repository and run the script from it.

On Windows, an existing install that is a junction or symlink is removed as a link, never with `Remove-Item -Recurse`, so the linked checkout is not touched.

All scripts run **pre-flight checks** before making changes:

1. Hermes CLI availability (warn if missing)
2. Hermes process status (warn if running — restart needed)
3. ai-memory server reachability (try `/admin/status` endpoint)
4. Existing plugin state (installed? symlink/copy? empty?)
5. Write permissions to `$HERMES_HOME/plugins/`
6. Config file existence and contents
7. Wrong nested path detection (`plugins/memory/ai-memory/`)

### Script Flags

| Flag | Bash | PowerShell | Env var | Description |
|---|---|---|---|---|
| Dry run | `--dry-run` | `-DryRun` | — | Show what would happen without making changes |
| Skip prompts | `--yes` | `-Yes` | `FORCE=true` | Skip confirmation prompts (for CI/automation) |
| Release tag | `--ref=TAG` | `-Ref TAG` | `AI_MEMORY_PLUGIN_REF` | Install/update to release `TAG` instead of the latest |
| Unverified override | `--insecure-skip-verify` | `-InsecureSkipVerify` | — | Allow `REPO_TARBALL_URL` without `REPO_SHA256` |
| Help | `--help` | — | — | Show usage information |

When piped (non-interactive), scripts detect the missing TTY, print a warning, and proceed. Set `FORCE=true` or pass `--yes`/`-Yes` to silence the warning.

### Environment Variables

| Variable | Used By | Description |
|---|---|---|
| `HERMES_HOME` | all scripts | Hermes profile directory (default: `~/.hermes` / `%LOCALAPPDATA%\hermes`) |
| `AI_MEMORY_SERVER_URL` | install, update | the server the pre-flight check contacts, and the `server_url` written to a new `ai-memory.json` (`install.ps1`: the default for `-ServerUrl`; `update.ps1` writes the default URL instead) |
| `AI_MEMORY_PLUGIN_REF` | install/update | Release tag to download (default: the latest release) |
| `REPO_TARBALL_URL` | install/update | Override the download URL; `https://` only, and needs `REPO_SHA256` |
| `REPO_SHA256` | install/update | Expected sha256 of the `REPO_TARBALL_URL` archive |
| `REMOVE_CONFIG` | uninstall | Set to `true` to delete `$HERMES_HOME/ai-memory.json` (same as `-RemoveConfig`) |
| `UPDATE_FROM_LOCAL` | update | Set to `true` to copy from the local clone instead of downloading (same as `-FromLocal`) |
| `FORCE` | all scripts | Set to `true` to skip confirmation prompts (same as `--yes` / `-Yes`) |
| `DRY_RUN` | PowerShell scripts | Set to `true` to enable dry-run mode (same as `-DryRun`; the bash scripts take only `--dry-run`) |

## Hook spool

`spool.py` keeps hook events the server did not take: a failed `POST /hook`, or one raised while the client is paused. ai-memory answers `/hook` with 202 before it persists, so a failure there may or may not have been stored; the spool lets the batch endpoint decide.

| Property | Value |
|---|---|
| Location | `$HERMES_HOME/.ai-memory-hook-spool/` |
| Permissions | directory `0700`, files `0600`, created exclusively (`O_EXCL`) |
| Contents | the hook URL and body; never the bearer token, which is read from the live config at drain time |
| Replay | after each successful hook, through `POST /hook/batch` (up to 64 events or 512 KiB per batch); the acknowledgements are read even on HTTP 429 |
| Identity | each event carries a random `ingest_key`, kept across replays, so the server skips one it already stored |
| Expiry | 7 days, or 5 refusals by the server; a transport failure charges no attempt |

Uninstalling does not remove the spool directory.

## Quality Gates

| Check | Command | Target |
|---|---|---|
| Lint | `ruff check .` | 0 errors |
| Types (tests) | `mypy tests` | 0 issues |
| Types (plugin) | `python scripts/typecheck_plugin.py` | 0 issues (`mypy --strict` on the plugin source) |
| Tests | `pytest -q` | all pass |
| Coverage | `pytest --cov` | configured `fail_under = 89` |
