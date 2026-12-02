# Usage Guide

## Installation

### 1. Start ai-memory server

```bash
# Install ai-memory (see https://github.com/akitaonrails/ai-memory)
ai-memory serve

# Default: http://127.0.0.1:49374
```

### 2. Install the plugin

```bash
# Copy into your Hermes profile
cp -r plugins/memory/ai-memory/* "$HERMES_HOME/plugins/ai-memory/"

# Or symlink for development, from the root of a local clone
bash scripts/install.sh            # symlinks when run from a clone
# or by hand:
ln -s "$PWD/plugins/memory/ai-memory" "$HERMES_HOME/plugins/ai-memory"
```

**Quick one-liner (Linux/macOS):**

```bash
bash <(curl -sL https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.sh)
```

**Using uv pip (pre-installs httpx):**

```bash
uv pip install --system -e /path/to/ai-memory-hermes-plugin
cp -r plugins/memory/ai-memory/* "$HERMES_HOME/plugins/ai-memory/"
```

### 3. Load the plugin

```bash
hermes plugins enable ai-memory
```

This registers the plugin with Hermes; it does **not** activate a memory provider. `plugins.enabled` is unrelated to memory-provider activation, and Hermes skips `exclusive` plugins in the general enabled-check.

### 4. Activate the memory provider

```bash
hermes memory setup
```

The wizard sets `memory.provider: ai-memory` and prompts for each config field: server URL, the optional API key and auth token, `search_scope`, `mirror_native_memory`, `allow_protected_writes` and workspace/project. Hermes saves the tokens to its own `.env`, never to `ai-memory.json`. Leave the scope prompts blank to use directory routing.

### 5. Verify

```bash
hermes ai-memory status
# → ai-memory server: reachable
#   Version:      3.6.7
#   Pages:        42
#   Sessions:     7
#   Observations: 318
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

1. **Session directory** — `AI_MEMORY_CWD`, then the Hermes `cwd` kwarg, then `agent.runtime_cwd.resolve_agent_cwd()`. It must be absolute and existing; an invalid `AI_MEMORY_CWD` fails closed, and there is no `os.getcwd()` fallback.
2. **Scope** — precedence is **explicit > marker > derived**:
   - Explicit: `ai_memory_workspace` / `project` kwargs, `workspace` / `project` in `$HERMES_HOME/ai-memory.json`, or `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`.
   - Marker: the nearest `.ai-memory.toml` settings boundary at or above the session directory. A capture-only marker is transparent; the first marker declaring any other setting is the boundary.
   - Derived: a marker that pins `workspace` but no `project` derives the project from the checkout's git remote (`upstream`, else `origin`), normalized to the hostless repository path, lowercased, with `/` written as `-` (project names never contain `/`), or `basename(cwd)` when there is no valid remote.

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
- A successful `ai_memory_status` result carries `ok: true` alongside the server's report.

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

### Install Scripts

Two ready-to-run install scripts are included in the repository:

- `scripts/install.sh` — Linux/macOS (Bash)
- `scripts/install.ps1` — Windows (PowerShell)

Both scripts:
1. Resolve `$HERMES_HOME` (default: `~/.hermes` or `%USERPROFILE%\.hermes`)
2. Run **pre-flight checks** (Hermes CLI, ai-memory server, plugin state, write permissions)
3. Prompt for **confirmation** before making changes
4. Symlink/junction or copy the plugin directory
5. Write an initial `ai-memory.json` config if none exists

#### Flags

| Flag | Bash | PowerShell | Env var | Description |
|---|---|---|---|---|
| Dry run | `--dry-run` | `-DryRun` | — | Show what would happen without making changes |
| Skip prompts | `--yes` | `-Yes` | `FORCE=true` | Skip confirmation (for CI/automation) |

When piped (non-interactive), scripts detect the missing TTY, print a warning, and proceed. Set `FORCE=true` or pass `--yes`/`-Yes` to silence the warning.

### Linux/macOS One-liner

Requires `curl`, `tar` and `sha256sum` (or `shasum`). When run via `curl`, the script downloads the latest GitHub release, checks it against the release's `SHA256SUMS`, and copies it into `$HERMES_HOME/plugins/ai-memory`. Pin a version with `--ref=v0.3.0` (or `AI_MEMORY_PLUGIN_REF`).

```bash
bash <(curl -sL https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.sh)
```

Override the server URL:

```bash
AI_MEMORY_SERVER_URL=http://10.0.0.42:49374 bash <(curl -sL ...)
```

### Windows One-liner

Requires PowerShell 5.1+ with .NET (default on Windows 10/11 and Windows Server 2016+). When run via `iex`, the script downloads the latest GitHub release, checks it against the release's `SHA256SUMS`, and copies it into `$HERMES_HOME\plugins\ai-memory`. Set `AI_MEMORY_PLUGIN_REF` to pin a version.

```powershell
powershell -c "iex ((Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.ps1').Content)"
```

### Uninstall

Two uninstall scripts are included:

- `scripts/uninstall.sh` — Linux/macOS
- `scripts/uninstall.ps1` — Windows

Both remove `$HERMES_HOME/plugins/ai-memory` (symlink, junction, or copied directory) and run `hermes plugins disable ai-memory` if the Hermes CLI is available. The `ai-memory.json` config file is kept unless you request removal.

Linux/macOS:

```bash
bash scripts/uninstall.sh
# Dry-run (preview only):
bash scripts/uninstall.sh --dry-run
# Skip prompt:
bash scripts/uninstall.sh --yes
# Also remove config:
REMOVE_CONFIG=true bash scripts/uninstall.sh
```

Windows (PowerShell):

```powershell
.\scripts\uninstall.ps1
# Dry-run:
.\scripts\uninstall.ps1 -DryRun
# Skip prompt:
.\scripts\uninstall.ps1 -Yes
# Also remove config:
.\scripts\uninstall.ps1 -RemoveConfig
```

### Update

Two update scripts are included:

- `scripts/update.sh` — Linux/macOS
- `scripts/update.ps1` — Windows

Both default to downloading the latest GitHub **release** (verified against its `SHA256SUMS`; `--ref=TAG` / `-Ref TAG` pins one), back up the existing install to `$HERMES_HOME/.ai-memory-backups/ai-memory.bak.<timestamp>`, replace the plugin files, and preserve `ai-memory.json`. Backups are kept and listed after each run.

Linux/macOS:

```bash
bash scripts/update.sh
# Dry-run (preview only):
bash scripts/update.sh --dry-run
# Skip prompt:
bash scripts/update.sh --yes
```

Override the source archive (https only, with its sha256):

```bash
REPO_TARBALL_URL=https://example.com/ai-memory.tar.gz \
REPO_SHA256=<sha256 of that archive> bash scripts/update.sh
```

Without `REPO_SHA256` the override is refused unless you pass `--insecure-skip-verify`. The checksum proves the download is what the release published; it does not protect against a compromised repository account.

Update from a local clone (preserves a symlink install):

```bash
UPDATE_FROM_LOCAL=true bash scripts/update.sh
```

Windows (PowerShell):

```powershell
.\scripts\update.ps1
# Dry-run:
.\scripts\update.ps1 -DryRun
# Skip prompt:
.\scripts\update.ps1 -Yes
```

```powershell
.\scripts\update.ps1 -FromLocal
# or
$env:UPDATE_FROM_LOCAL="true"; .\scripts\update.ps1
```

The `hermes ai-memory update` command performs the same GitHub-based update from inside Hermes.

### uv pip install (from local clone)

If you have the repository cloned and want to install `httpx` into your Hermes environment:

```bash
# Install the project dependency
uv pip install --system -e /path/to/ai-memory-hermes-plugin

# Copy the plugin files
mkdir -p "$HERMES_HOME/plugins/ai-memory"
cp -r /path/to/ai-memory-hermes-plugin/plugins/memory/ai-memory/* "$HERMES_HOME/plugins/ai-memory/"
```

Hermes does not install `plugin.yaml`'s `python_dependencies` when it loads a plugin: it reports a missing `httpx` and suggests `hermes pm repair`. Installing `httpx` into the environment Hermes runs in avoids that.

### Manual Install

```bash
# From the project root
mkdir -p "$HERMES_HOME/plugins/ai-memory"
cp -r plugins/memory/ai-memory/* "$HERMES_HOME/plugins/ai-memory/"
```
