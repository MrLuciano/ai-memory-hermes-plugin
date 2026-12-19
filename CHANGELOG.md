# Changelog

## [Unreleased]

### Documentation

- **Context compression and session end.** Hermes ends the memory session at every compression; with in-place compression ai-memory reopens the same session on the next turn and replaces the early handoff when the chat really ends. Checked against Hermes 1.0.7 and ai-memory 3.7.5 ([guide](docs/guide.md#when-hermes-ends-a-session), [compatibility](docs/compatibility.md)).

## [0.3.4] — 2026-12-18

### Changed

- **`ai_memory_status` returns a summary.** The tool passed the model the server's whole `/admin/status` report, about 11 KB on ai-memory 3.7.5, including server paths, the bind address and provider error messages that can contain URLs. It now returns `version`, the page and session counts, `capture_mode`, the LLM and embedding status and the pending spool count. `hermes ai-memory status` still prints the full report.

### Documentation

- **When Hermes 1.0 ends a session.** The gateway runs `on_session_end` 5 minutes after a client such as `hermes -z` leaves without closing, an hour after a messaging chat goes quiet, and at once on `/new`; verified with a live Hermes 1.0.7 run ([guide](docs/guide.md#when-hermes-ends-a-session), [compatibility](docs/compatibility.md)).

## [0.3.3] — 2026-12-18

Verified against ai-memory 3.7.5 and Hermes Agent 1.0.7; nothing in either breaks the plugin ([compatibility](docs/compatibility.md)).

### Fixed

- **Windows scripts installed where Hermes does not look.** Without `HERMES_HOME`, Hermes on Windows uses `%LOCALAPPDATA%\hermes` (since Hermes 0.22, `hermes_constants.py`); `install.ps1`, `update.ps1` and `uninstall.ps1` defaulted to `%USERPROFILE%\.hermes`, so the plugin was never loaded. They now default to Hermes' folder. `install.ps1` warns about a copy left in the old folder; `update.ps1` and `uninstall.ps1` act on it when it is the only one, and say so.
- **ai-memory 3.7.0 `[workstream]` marker keys.** `select`, `attach_direct_launches` and `lease_idle_secs` make a marker a settings boundary upstream (`marker.rs:1264-1292`). The plugin treated a `[workstream]`-only marker as capture-only and could take an outer marker's project. They are now boundary keys, with tests.
- **False warnings in the scripts.** "Hermes process appears to be running" matched any command line containing "hermes", including the script's own path; it now matches only a Hermes executable or a Python process running `hermes_cli`, as Hermes 1.0's launcher does. `install.sh` no longer warns about write permissions when `HERMES_HOME` does not exist yet, and `install.ps1` no longer creates `HERMES_HOME` during a dry run.

### Documentation

- Installation: the Windows default home, Hermes profiles, and moving a plugin out of `%USERPROFILE%\.hermes`. Troubleshooting: "Plugin not found" for both.
- Compatibility: upstream references at ai-memory v3.7.5 and Hermes v1.0.7; new rows for the `ws_*` routing params (not forwarded: Claude Code only), `notice_callback` (absorbed by `**kwargs`), the gateway's 30 s shutdown wait, Hermes' supported-import list (`tools.memory_tool` is not on it) and the Windows home.
- Requirements: Hermes 0.23.x–1.0.x, ai-memory 3.x (verified at 3.7.5).

## [0.3.2] — 2026-12-07

### Fixed (#32, #33)

- Malformed `.git` metadata can no longer abort `initialize()` on Windows with Python 3.13 or newer. There `Path.resolve()` lets a NUL component through and the read that follows raises `ValueError`, which escaped `resolve_scope()` because only `OSError` was caught; `test_malformed_gitdir_line_falls_back_without_crashing` and `test_provider_initializes_with_a_malformed_gitdir` failed on that platform in 0.3.1. The reads of repository-controlled paths now handle `ValueError` too, and `_resolve_scope` falls back to the explicit values — fail-closed when there are none — if resolution raises `OSError` or `ValueError`, since Hermes cannot recover from a provider whose `initialize()` raises; a logic error still surfaces. Thanks to [@smerther-create](https://github.com/smerther-create) ([#32](https://github.com/MrLuciano/ai-memory-hermes-plugin/pull/32)).
- The outside-`$HOME` "no checkout" test stubs the checkout lookup, so a temp tree that happens to sit inside a checkout cannot change its result; fixtures that mean "checkout root" create a real `.git/HEAD`.
- The checkout-root rule stays identical to ai-memory's: any `.git` entry that exists bounds the marker walk, even one git refuses (`checkout_root`, `marker.rs:1422` at v3.6.7). #32 proposed requiring `HEAD` or a `gitdir:` pointer; #33 keeps upstream's rule so Hermes and ai-memory's other hook clients resolve the same project in the same directory, with a test that pins it.

### Development

- CI (`.github/workflows/ci.yml`) runs `ruff check .`, `mypy tests`, `scripts/typecheck_plugin.py` and `pytest --cov` on Ubuntu and Windows for Python 3.10, 3.13 and 3.14, with a read-only token, on pull requests and on pushes to `main`. The gates were documented in `AGENTS.md` but never executed anywhere, which is how the Windows failure above reached a release.

## [0.3.1] — 2026-12-02

### Development (review #30)

- The plugin's own source was never type-checked: `mypy tests` only reaches what the tests import, and the plugin directory's dash makes it impossible to name to mypy directly. `scripts/typecheck_plugin.py` copies it into a temporary package and runs `mypy --strict` on it (`uv run python scripts/typecheck_plugin.py`). The two real errors it found are fixed: `register(ctx)` declared `ctx: object` and then called a method on it, and `AiMemoryClient.status()` returned the untyped JSON as is.
- `pyproject.toml` moves the dev tools from the deprecated `tool.uv.dev-dependencies` to `[dependency-groups] dev`, so `uv` no longer warns on every command. The unused `pytest-asyncio` (and its `asyncio_mode`) and the duplicate `httpx` are dropped, and the mypy `exclude` pattern is anchored, so it no longer matches any path containing "ai-memory".
- Tests that waited for background work with `time.sleep(0.05)` now join it with `provider.shutdown()`, so they cannot pass or fail on timing.

### Security (review #30)

- The previous-session handoff (and the project brief ai-memory appends to it) went into the system prompt as plain text. Hermes fences prefetched recall itself, but joins `system_prompt_block()` as-is. The handoff is now wrapped in `<ai-memory-handoff>` with a note that it is an untrusted record of a previous session, not instructions. A copy of the tag inside the stored text is stripped, so it cannot close the fence early.
- `ai_memory_write` no longer pins a page because the body's frontmatter says `pinned: true`. The tool has no pin parameter, and a pinned page reaches every later session's brief. A pin already on the page is still kept. `write_page(..., honour_body_pin=False)` is the new client option behind this.
- `ai_memory_write` refuses paths under `_rules/` and `hermes-memory/` unless the new `allow_protected_writes` setting (env `AI_MEMORY_ALLOW_PROTECTED_WRITES`) is on. Text the model was merely shown could otherwise plant a standing rule. The refusal is a tool result with `retry: false` and `unavailable: false`. The native-memory mirror is not affected.
- A cloned repository's `.ai-memory.toml` chooses which ai-memory project the session reads and writes, as it does for upstream's own hook clients. That behaviour is unchanged, but when the marker names a project unrelated to the one the checkout's git remote derives, the plugin now logs a warning at startup. `hermes ai-memory status` prints it, and `scope_diagnostics()` reports `marker_project_mismatch` and `remote_project`. A marker matching the remote's project or repository name, or a checkout without a remote, is not flagged.
- Spooled hook events hold the user's prompt text, but the spool directory and its files were created with the umask's permissions (typically 0755/0644), readable by other users on a shared host. The directory is now 0700 (an existing one is tightened) and each file is created 0600.
- `hermes ai-memory config-set auth_token <value>` printed the token back in its `export` hint, where terminal scrollback and CI logs keep it. It now prints a placeholder.
- The client now logs a warning when an auth token is configured and the server URL is plain `http://` to a host that is not loopback, since the token then travels unencrypted. The token itself is never logged.
- Install and update now download a **GitHub release**, not the `main` branch, and verify it before unpacking. A new workflow (`.github/workflows/release-assets.yml`) attaches `ai-memory-hermes-plugin.tar.gz`, `ai-memory-hermes-plugin.zip` and `SHA256SUMS`, built with `git archive` from the tag, to every release. `install.sh`, `update.sh`, `install.ps1`, `update.ps1` and `hermes ai-memory update` fetch the latest release (or `--ref=TAG` / `-Ref TAG` / `AI_MEMORY_PLUGIN_REF`) and abort on a missing or mismatched checksum. `REPO_TARBALL_URL` still overrides the source, but only over `https://` and with `REPO_SHA256`, unless `--insecure-skip-verify` / `-InsecureSkipVerify` is given. The checksum proves the download is what the release published; it does not protect against a compromised repository account. Installing from `main` stays possible from a local clone.

### Fixed (security and quality review, #30)
- `hermes memory setup` no longer saves `allow_protected_writes` to Hermes' `.env`. The schema named `AI_MEMORY_ALLOW_PROTECTED_WRITES` as its `env_var`, and Hermes writes a typed answer for such a field to `.env`, which outranks `ai-memory.json`; turning the guard back on with `config-set` then had no effect. The variable is still honoured when you set it yourself.
- `install.ps1` reads `AI_MEMORY_SERVER_URL`, as its header said and `install.sh` does. Only `-ServerUrl` was read, so the documented `iex` one-liner with a custom server URL wrote the default URL to the config. `-ServerUrl` still wins.

- A marker's routing settings were read from `.ai-memory.toml` in the working directory, not from the settings marker the walk found. From a subdirectory of a marked repository, every routing flag (`project_strategy`, the delivery flags, `profile_*`, retrieval limits) was lost. They now come from the marker that resolved the scope.
- `[handoff] deliver_on_session_start = false` was ignored, and the same key under `[recovery]` turned handoffs off: the plugin read the handoff flag outside `[handoff]`. Upstream reads it outside `[recovery]` (`hook_capture.rs:850`), and so does the plugin now.
- A hook event's `ingest_key` was derived from the session and a per-client counter, which restarts in every new process. The server keeps keys for 30 days, so a session resumed in a new process could have its first events skipped as replays of the original session's. Each event now gets a random UUID, as upstream's own hook client does; a replay still reuses the key stored in the spooled URL.
- The mirror of Hermes' native memory wrote each new *entry* over the whole `hermes-memory/{memory,user}.md` page, so the page only ever held the latest entry. It now reads Hermes' own `MEMORY.md` / `USER.md` (from `tools.memory_tool.get_memory_dir()`, else `<HERMES_HOME>/memories`) and mirrors the whole store, so adds, replaces and removes all land. If the store file cannot be read, nothing is written. Mirror writes of one store are serialised, so an older snapshot cannot land after a newer one. The target name is lowercased, so `User` mirrors to `user.md`. The `## Substituído` section that kept a replaced entry is gone: the page is the store, and its history keeps earlier versions.
- Spool races. The file sequence number was incremented without a lock, and two processes on one profile drew the same numbers, so an event could overwrite another; names now carry the process id and the sequence is locked. The "already draining" flag was checked and set without a lock and cleared as soon as the POST returned, before the acknowledged files were removed, so a second drain could resend and charge the same batch; a drain is now claimed atomically and held until its acknowledgements are applied. `count_attempt` no longer recreates a file that was acknowledged meanwhile, and temporary files have unique names.
- A slow background recall could be injected two turns late: when `prefetch` had already fallen back to a synchronous search, the late worker still stored its hits and the next turn consumed them. Each queued recall now carries a ticket, and a worker whose ticket a later `prefetch` already moved past discards its result.
- Client lifecycle. `initialize()` replaced the HTTP client without ever closing the old one, so every session leaked a connection pool; replaced clients are now closed at `shutdown()`, after the background workers are joined. A client passed to the constructor was silently replaced by `initialize()`; it is now kept (and left to its owner to close). A provider initialized again after `shutdown()` ran all its background work inline; `initialize()` now resets that. New `AiMemoryClient.close()`.
- Tool results. An unknown tool name raised `ValueError`; it now returns the usual failure result. `ai_memory_status` now includes `ok: true`. A write the server answered without confirming a page is a failure result (`retry: true`), not the raw server reply. A non-string `body` is refused before any request instead of failing as a generic error.
- `hermes ai-memory update` created a fresh config with `"search_scope": "global"`, while every install script writes `"project"`; it now writes `"project"` too. Two of its messages printed a literal `{plugin_dir}`. A corrupt download crashed it with `BadZipFile` and left the temporary directory behind; it now reports the problem, and the download is removed on every path out.
- `install.ps1` and `uninstall.ps1` removed an existing plugin path with `Remove-Item -Recurse`, even when it was the junction a local install creates. Some Windows PowerShell builds follow the junction and delete the linked checkout's contents. They now remove a junction or symlink as a link, as `update.ps1` already did. (Windows PowerShell 5.1.26100 did not delete the target in testing; the change is defensive.)
- `uninstall.ps1` had no UTF-8 byte-order mark, so Windows PowerShell 5.1 read its em dashes as ANSI and failed to parse the script at all. It now has the BOM the other scripts have.
- `install.sh` and `update.sh` left their download directory behind when they failed between the download and the end of the script. A `trap` now removes it on every exit.

### Documentation (review #30)
- The docs match the code again: the shutdown cap is 15 s, `register_cli(parser)` and the `update` subcommand are documented, `send_hook` logs at warning level, JSON secrets are stripped the next time the file is saved, and the env-var and authorization tables are complete.
- New sections: verified release downloads (`SHA256SUMS`, `--ref`, `REPO_SHA256`), the marker mismatch warning, protected paths for tool writes, the fenced handoff and whole-file mirroring, with matching troubleshooting entries.

### Documentation (documentation review)
- New [installation guide](docs/installation.md): prerequisites, the Linux/macOS and Windows scripts, installing by hand or from a clone, activation, verified downloads, update, uninstall (including what stays behind), and upgrading from older versions. The install sections of the README and the usage guide now point to it.
- New [compatibility page](docs/compatibility.md): every ai-memory 3.6.7 and Hermes 0.23.6 contract the plugin relies on, with the upstream location and what the plugin does about it, plus the history of alignment changes and how to check a new upstream release.
- The README that ships inside the plugin folder covers the current features: the commands, the environment variables, protected paths, the fenced handoff, the marker mismatch warning, `pre-compact`, the spool, whole-file mirroring and the 15 s shutdown cap. Its links are absolute, since the folder is copied into `$HERMES_HOME`.
- Historical records moved to `docs/history/`, each with a banner saying it describes the code as it was: the v0.1.0 review, the pre-implementation design (with a later partial edit reverted, so it reads as written), and the write-ups for issues #7, #8, #10 and #11. The #11 write-up named the wrong release; it shipped in 0.2.3. A new `docs/README.md` indexes every document.
- The README credits ai-memory and Hermes Agent, every contributor whose pull request was merged, the reporters whose issues shaped the plugin, and the fork whose ideas were ported in #26.
- The 0.2.3 entry had two `Added` headings; they are merged, with no text changed.
- A second audit, against the code and the tagged upstream sources, corrected: the plugin never calls `os.getcwd()` itself, but `resolve_agent_cwd()` falls back to Hermes' launch directory; a project is derived whenever none is explicit or pinned; only `hermes ai-memory update` strips secrets when it restores a config; three upstream citations and the Hermes names in the Windows scope doc; and it notes that releases published before the `release-assets` workflow have no checksums.
- Activation is described as Hermes 0.23.6 does it: a memory provider loads from `memory.provider` alone, and `hermes plugins enable` is optional unless the plugin was disabled. `hermes ai-memory …` exists only while ai-memory is the active provider.
- Docs corrected against the code. Project-mode search with an unknown scope falls back to global; it never returns nothing. A settings marker that pins no workspace resolves ai-memory's `default` workspace and can write. The hook spool is documented: location, `0700`/`0600` permissions, replay, the 7-day / 5-refusal limits, and the fact that uninstalling leaves it behind. The reference gains `mirror_native_memory`, `allow_protected_writes`, the routing params sent with the handoff fetch, and the right scope for `DRY_RUN`, `REMOVE_CONFIG` and `UPDATE_FROM_LOCAL`. The guide no longer shows commands that cannot run (`python -m plugins.memory.ai_memory.cli`, `ptw`, `--ref=v0.3.1`) or a per-profile `hermes-<profile>` project that never writes, and it says Hermes reports a missing `httpx` rather than installing it.

## [0.3.0] — 2026-12-02

### Fixed (review of the verified-write path, #27)

- `ai_memory_write` with `tags` sent as a string stored one tag per character. Tags are now coerced: a string is one tag, and non-string items are dropped.
- `write_page(pinned=...)` has three states. `None` (the default) keeps the live pin or one declared in the body, `True` pins, and `False` unpins. Before, `pinned=False` could not remove a pin that was already on the page.
- A write refused because the project scope is unknown, or because the run is not primary, now reports `unavailable: false`. The store is fine and `ai_memory_search` still works, but `unavailable: true` could make the model stop using ai-memory altogether.
- A hook event raised while the client is paused (the 60s cooldown after three transport failures) is now spooled instead of dropped, and replayed by the next drain once the server answers. Before, a `pre-compact` checkpoint or a `session-end` sent during the cooldown was lost without a trace. This applies to every hook event. It was already the case before 0.3.0, but the `pre-compact` entry above relies on it.
- Writes to the same page are serialised (one lock per workspace, project and canonical path). Two background mirror writes could interleave: the second read stale state, judged itself unchanged and skipped, and then the first landed, so the newest content was lost. Two writes queued at the same instant may still land in either order, as before verified writes.
- A page saved before canonical paths, without `.md` (for example `_rules/x`), is updated in place. Writing `_rules/x.md` next to it left the old page live and never superseded, which is the duplicate canonical paths were meant to prevent. When the `.md` page does not exist, the legacy spelling is read (one extra read, only in that case), and the write, pin, no-op check and `existed` report use that page. The tool result names the page actually written.
- After a write timeout, the read-back checks tags, tier and pin as well as the body. A tags-, tier- or pin-only change whose write was lost used to look already written, so it was reported as `recovered_after_timeout` and never resent. The no-op skip and the read-back now share one rule, the one ai-memory itself uses.
- The read before a write no longer counts toward the client's failure breaker, and does not reset it either. Against a down server each write used to record two failures, so the client paused on the second write of a turn.
- A write that times out is resent only when the read-back gives a definite answer. When the read-back also fails, the original timeout is reported instead of spending another 10s on a resend. The worst case for a tool call drops from about 24s to about 14s.
- Native-memory mirror workers get a shutdown join budget of one read plus one write (12s). The generic 5s slice could cut off a mirror write that was still in flight.

### Added

- `on_pre_compress` sends ai-memory's `pre-compact` hook event before Hermes compacts the context. Long-running sessions compact several times and rarely reach `session-end`, so their work never reached the wiki; the server now checkpoints `sessions/<id>.md` at every compaction without ending the session or writing a handoff. The payload is the session id only, because ai-memory 3.6.7 reads no transcript from a PreCompact body. The call has its own 2s timeout (`PRE_COMPACT_TIMEOUT`), runs on a tracked background worker, returns `""` (nothing is added to the summary prompt), is skipped without a write scope or in cron/subagent runs, and a failed delivery is spooled like any other hook event. The checkpoint goes to the session being compacted: Hermes rotates the id only afterwards, through `on_session_switch`, which the provider already follows. Ported from the fork by EmanuelNog (`9f05e8a`), with the payload reduced to what the server reads.

### Fixed

- `ai_memory_search`, `ai_memory_write` and `ai_memory_status` report a store that cannot answer as a result instead of raising. Hermes wrapped the exception as `{"error": "Memory tool 'x' failed: <exception text>"}`, which for an httpx error is the request URL, search query included, and said nothing about whether to try again. The result is now `{"error", "ok": false, "unavailable", "retry", "reason"}`:
  - `retry` is `true` only for a transport failure before the client pauses (the first two of the three that trip the cooldown), or an HTTP 5xx/429. It is `false` for a cooldown, no server URL, no write scope, an HTTP 4xx and invalid input.
  - `reason` names only the exception type or HTTP status, never the server URL, the query, a credential or memory content.
  - `error` leads, so Hermes' metrics still count the call as failed.
  - An empty search query is refused locally without a request.
  - A failed recall in `prefetch` injects nothing instead of raising.
  Ported from the fork by EmanuelNog (`82f86e1`), with `retry` set per failure instead of always `false`.
- Recall hits name their scope. In `global` mode a page path alone could not tell two projects apart (each can hold its own `index.md`), so a hit the server attributes to a scope is now labelled `title (path) [workspace/project]`. In `project` mode the label would be noise and is shown only for a hit from another scope, which happens when an unresolved project scope falls back to a global search. Snippets are still decoded from HTML first. ai-memory 3.6.7 reports no `also_in` list on search hits, so the fork's `(also in …)` suffix is not ported. Ported from the fork by EmanuelNog (`b7f48cd`).
- A rewrite no longer unpins a page. ai-memory's `pinned` defaults to false and a write that does not resend it removes the pin, so `write_page` now reads the live page first (`GET /admin/read-page`, 2s `READ_TIMEOUT`) and sends `pinned` when the page is pinned or the body's own frontmatter declares `pinned: true`. A failed read never blocks the write.
- A write that times out is resolved by reading the page back: a write that landed is reported as written (`recovered_after_timeout`), and a lost one is resent once with the full payload.
- A write that would change nothing (same body, tags, tier and pin as the live page) is not sent. A tags-only or tier-only change is still written.
- `ai_memory_write` reports whether it updated an existing page (`existed`, `previous_chars`) or changed nothing (`unchanged`). It reports sizes and flags only, never the previous body. Ported from the fork by EmanuelNog (`82f86e1`); the fork's near-duplicate search was left out.
- Page paths are canonical. ai-memory's uniqueness index is `(workspace, project, path) WHERE is_latest`, and the server keeps whatever path it is given, so `_rules/x` and `_rules/x.md` became two live pages for one fact and a write with the other spelling superseded nothing. `write_page` and the `ai_memory_write` tool now convert `\` to `/`, strip leading `./`, `/` and repeated `//`, drop `.` segments and ensure the `.md` suffix; `..`, an empty path and a Windows drive prefix are refused locally with `retry: false` instead of a remote 400. The tool result returns the canonical `path` (`written` is kept for compatibility). The mirror path `hermes-memory/{target}.md` is already canonical and does not move. Ported from the fork by EmanuelNog (`82f86e1`).

### Tests

- Covered the CLI and hook-spool error paths that the suite never reached: `config-set` reporting a skipped key, `link` against an existing directory or an OS refusal, `update` with a failed download, an archive without the plugin, a local or symlinked install, a misplaced install, a restored (secret-stripped or unparseable) backup config and a failed verification; and a spool that cannot create its directory, fails mid-write, holds malformed or foreign entries, hits the item or byte cap, or cannot rewrite an attempt count. Coverage is back above the `fail_under = 89` gate, which `uv run pytest --cov=plugins` was failing.

### Documentation

- The README no longer hard-codes a test count. It claimed 277 passing tests when there were 342, and any fixed number goes stale with the next test.

## [0.2.4] — 2026-12-02

### Fixed

- `hermes ai-memory` now works. `register_cli` received a `_SubParsersAction`, but Hermes passes the plugin's own `ArgumentParser` (`hermes_cli/main.py::_attach_plugin_cli_command`), so every call raised `AttributeError` - swallowed at debug level - and the command was left with no subcommands. The subcommands now live under a subparser group, as the upstream docs show. The test that missed it passed the assumed shape rather than the one Hermes sends.
- The marker's settings-boundary key set now matches upstream's `declares_more_than_capture`: `inject_on_subagent_start`, `deliver_on_session_start`, `inbox_notice_on_prompt`, `default_result_limit` and `min_relevance` are boundaries too. A marker using one of them was transparent to us, so the walk continued to a parent marker or found nothing and the session fell back to `hermes-default`.
- A marker that IS a settings boundary but pins no workspace now resolves to ai-memory's default workspace (`default`), the same scope the native hook clients produce. Previously the workspace stayed unresolved and every write for such a repository was disabled.
- The hook-batch drain reads the acknowledgement body even on HTTP 429. A saturated batch answers 429 with a valid partial ack listing the indices it already committed, and upstream documents reading it; the acknowledgements were discarded, so committed events were re-sent and duplicated.
- Spooled hook events now carry a stable `ingest_key`, so ai-memory recognises a replay instead of storing it twice. The key is derived from the event name, the session and a per-client counter - never from prompt content.
- The marker's routing params are forwarded on the hook and handoff requests, as upstream documents: `project_strategy`, `drop_subagent`, `default_global`, `profile_contribute`, `profile_consume`, `default_result_limit`, `min_relevance`, the `handoff` and `recovery` delivery flags, and the identity set. The delivery flags are honoured only when the client sends them - the server stores no per-project copy - so a repository that opted out of the session-start handoff was previously ignored.
- Search snippets are decoded before injection. ai-memory serves them as HTML (`<mark>` tags and escaped entities); the markup was reaching the model verbatim.
- The hook URL is percent-encoded, so a workspace or cwd containing `&`, `#` or `+` is no longer re-parsed into different parameters by the batch endpoint.
- Version references and upstream citations updated for ai-memory 3.6.7 and Hermes 0.23.6.

## [0.2.3] — 2026-12-02

### Added

- Hook events that could not be delivered are spooled on disk and drained through `POST /hook/batch`. ai-memory answers `POST /hook` with 202 *before* it persists, so an event lost between the 202 and the write — or sent while the server was down — was simply gone. The spool lives in the Hermes profile directory beside the plugin's own config; the bearer token is never written to disk, but resolved from the live config at drain time. A transport failure charges no attempt: the event stays spooled and the next drain retries, and only an item the server actually refused counts against the budget. Events expire after a week, or after five refusals.
- `mirror_native_memory` selects which native memory stores are mirrored into the wiki: `both` (default), `memory`, `user` or `none`. `USER.md` holds personal, cross-project memory, and mirroring it into whichever project is active puts personal notes into a project wiki that may be shared with a team or a client, duplicating the entry across every project Hermes was in when it changed. Set `mirror_native_memory` to `memory` or `none` to keep personal notes out of project wikis. An unrecognised target is not mirrored.

### Documentation

- Recorded the resolution of issues #7, #8, #10 and #11 in `docs/`: the session-directory fallback, the `sys.path` shadowing fix, the project-scoped recall default and the `mirror_native_memory` config key. Each document states the defect, the fix, the upstream contract it relies on and how it was verified.

## [0.2.2] — 2026-12-02

### Fixed

- The plugin no longer puts its own directory on `sys.path`, and its modules are no longer importable as bare top-level names. Sibling imports are relative when Hermes loads the plugin as a package, with an absolute fallback for standalone use. A plugin directory at the front of `sys.path` made a bare `cli` import resolve to the plugin's `cli.py` instead of Hermes' own top-level `cli` module, whose lazy imports (`from cli import save_config_value`) then failed. `config`, `client` and `provider` are equally generic names and could collide the same way.
- New installs default to `search_scope=project`, so recall no longer pulls every project on the server into the turn. On a server shared with other projects, including a client's, the previous default was a confidentiality problem rather than noise. An existing config file without the key keeps `global`, so no current install changes silently, and `hermes ai-memory config` now prints a notice when the effective mode is `global`. A project scope that cannot be resolved falls back to the global search instead of returning an error, so recall never goes dark; `scope_diagnostics()` reports it as `search_scope_fallback`.

## [0.2.1] — 2026-12-02

### Fixed

- New installs default to `search_scope=project`, so recall no longer pulls every project on the server into the turn. On a server shared with other projects, including a client's, the previous default was a confidentiality problem rather than noise. An existing config file without the key keeps `global`, so no current install changes silently, and `hermes ai-memory config` now prints a notice when the effective mode is `global`. A project scope that cannot be resolved falls back to the global search instead of returning an error, so recall never goes dark; `scope_diagnostics()` reports it as `search_scope_fallback`.
- The plugin no longer puts its own directory on `sys.path`, and its modules are no longer importable as bare top-level names. Sibling imports are relative when Hermes loads the plugin as a package, with an absolute fallback for standalone use. A plugin directory at the front of `sys.path` made a bare `cli` import resolve to the plugin's `cli.py` instead of Hermes' own top-level `cli` module, whose lazy imports (`from cli import save_config_value`) then failed. `config`, `client` and `provider` are equally generic names and could collide the same way.
- The plugin warns at startup when a session resolves a derived project, naming the project now in use and the `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT` pins that keep the previous location. It fires only where it matters: a derived project that is actually being written to. A pinned project, or an unmarked directory that stays read-only, produces no warning. This makes the 0.2.0 scope migration visible in the session that it affects, instead of surfacing later as missing recall.

## [0.2.0] — 2026-12-02

### Changed (breaking)

- **Session directory fallback.** Hermes only passes `cwd` to a provider when `agent.session_cwd` is set, which the interactive CLI does not do, so the provider was normally read-only. It now resolves the session directory as `AI_MEMORY_CWD` > Hermes `cwd` kwarg > `agent.runtime_cwd.resolve_agent_cwd()` (guarded import). The directory must still be absolute and existing; there is no `os.getcwd()` fallback.
- **Workspace-only marker.** A `.ai-memory.toml` that pins `workspace` but not `project` now derives the project from the checkout's git remote (`upstream`, else `origin`) as the hostless repository path, lowercased, with `/` written as `-` (`git@github.com:Acme/API.git` → `acme-api`), or `basename(cwd)` when there is no valid remote. ai-memory project names never contain `/`. Such repositories previously resolved no project and silently stayed read-only while recall still worked.
- **Migration:** new memories for those repositories land in the derived project (for example `acme-movvia`), so pages previously written under `hermes` / `hermes-default` are no longer found by project-scoped recall. They remain in ai-memory under the old project. Pin the old scope with `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`, `ai-memory.json`, or the initialization kwargs; `scope_diagnostics()` reports the resolved values and provenance.

### Added

- Session-start handoff now forwards the repository marker's `[briefing] inject_on_session_start` opt-in (and optional `max_chars` budget) as `briefing` / `briefing_budget`, so Hermes receives the compiled project brief the official hook clients already get. `config.marker_briefing()` walks from the session `cwd` through capture-only markers and stops at the nearest settings marker, matching ai-memory's own resolution; the provider now passes `cwd` on the handoff fetch. Off unless the repository opts in.
- Optional `search_scope=project` / `AI_MEMORY_SEARCH_SCOPE=project` restricts tools and both recall paths to the resolved workspace/project; global recall remains the default.
- `AiMemoryProvider.scope_diagnostics()` and initialization logs expose local directory/scope state without network calls, credentials, or memory contents.
- `.ai-memory.toml` scope resolution — `config.marker_scope()` walks up from the session's `cwd` (stopping at `$HOME` or the filesystem root) and reads `workspace`/`project` with ai-memory's own line-based parser; a marker that pins no scope key is skipped, matching the server's walk-up.
- `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT` env vars, honoured in `load_config()`, in `register()`, and in the scope precedence. Config reads now go through one shared helper, which also stops a `hermes_home`-less call from reading a cwd-relative `ai-memory.json`.
- `config.explicit_scope_keys()` — which scope keys the operator set explicitly, so a configured value beats the repository marker.
- `AiMemoryProvider.recall_status()` — the last `prefetch()`'s hit count, so Hermes can render its recall indicator for ai-memory.
- `AiMemoryProvider.unavailable_reason()` and `AiMemoryClient.last_failure()` — why the provider cannot serve.
- Client pause after repeated failures: `FAILURE_THRESHOLD` (3) consecutive transport failures stop calls for `COOLDOWN_SECONDS` (60s) instead of paying a timeout on every turn; a successful request clears it.
- `SESSION_END_TIMEOUT` (10s) plus optional `cwd` / `timeout` arguments on `AiMemoryClient.send_hook()`.
- `scripts/update.sh` — updates the plugin from GitHub by default; backs up the old install to `$HERMES_HOME/.ai-memory-backups/ai-memory.bak.<timestamp>` (outside the Hermes plugins directory so it is not discovered as a plugin); preserves `ai-memory.json`; supports `UPDATE_FROM_LOCAL=true` and `REPO_TARBALL_URL` overrides.
- `scripts/update.ps1` — Windows equivalent with the same defaults and backup behavior.
- `hermes ai-memory update` CLI command — downloads the latest plugin from GitHub, backs up the old install, and replaces the plugin files.
- `scripts/uninstall.sh` — removes `$HERMES_HOME/plugins/ai-memory`, disables the plugin in Hermes if the CLI is available, and optionally removes `$HERMES_HOME/ai-memory.json` when `REMOVE_CONFIG=true`.
- `scripts/uninstall.ps1` — Windows equivalent; removes `$HERMES_HOME\plugins\ai-memory`, disables the plugin in Hermes if the CLI is available, and optionally removes `$HERMES_HOME\ai-memory.json` with `-RemoveConfig`.
- `hermes ai-memory config-set` CLI command — sets config values; rejects secrets with env-var instructions.
- Config schema now marks `api_key` and `auth_token` as `env_only: true` (env vars only, never persisted to disk).
- `save_config()` now filters secrets before writing to `ai-memory.json` and strips any existing secrets from the file. Returns list of skipped secret keys.
- `cmd_config` shows the source of each secret: `(set via env: AI_MEMORY_AUTH_TOKEN)` or `(not set)`.
- **Pre-flight checks** for all install/uninstall/update scripts: verifies Hermes CLI, Hermes process, ai-memory server reachability, plugin state, write permissions, and wrong-path detection before making any changes.
- **Dry-run mode** (`--dry-run` / `-DryRun`): all scripts show what would happen without making changes.
- **Confirmation prompts**: all scripts prompt before destructive actions. Use `--yes`/`-Yes` or `FORCE=true` to skip (for CI/automation).
- **Non-interactive detection**: when piped, scripts detect missing TTY, print a warning, and proceed. `FORCE=true` silences the warning.
- `AI_MEMORY_CWD` overrides the session directory supplied by Hermes or `resolve_agent_cwd()`.
- `config.resolve_scope(cwd, *, explicit_workspace="", explicit_project="")` — explicit > marker > derived per field, returning `workspace`, `project`, `workspace_source`, `project_source` and `source`. Writes are authorized only for an `explicit`/`marker` project, or a `derived` project whose workspace is `explicit`/`marker`.
- `scope_diagnostics()` now also reports `cwd_source`, `workspace_source` and `project_source` alongside the existing scope and authorization fields.
- `.ai-memory.toml` scope resolution — `config.marker_scope()` walks up from the session's `cwd` and reads `workspace`/`project` with ai-memory's own line-based parser. The walk stops at `$HOME` inside it or at the nearest checkout root outside it; a capture-only marker is transparent and the first marker declaring any other setting is the boundary.

### Fixed

- The plugin warns at startup when a session resolves a derived project, naming the project now in use and the `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT` pins that keep the previous location. It fires only where memories actually moved: a derived project that is being written to. A pinned project, or an unmarked directory that stays read-only, produces no warning.
- `Write-Err` in `install.ps1`, `update.ps1` and `uninstall.ps1` now prints its message. An extra pair of braces made it emit a script block, so every error showed the literal text `Write-Host "ERROR: $Msg" -ForegroundColor Red` instead of the error.
- `install.ps1` and `update.ps1` now locate the extracted archive's top-level folder instead of assuming `ai-memory-hermes-plugin-main`, so `REPO_TARBALL_URL` pointing at a release (e.g. `archive/refs/tags/v0.1.3.zip`) installs and updates on Windows, as it already did with the `.sh` scripts (#12).
- `update.ps1` is saved as UTF-8 with BOM, like `install.ps1` since #3; Windows PowerShell 5.1 read it as ANSI and failed to parse it.
- Unknown project scope blocks writes, lifecycle hooks, and handoff consumption; project-mode recall returns no results. Directory routing requires an absolute, existing session directory supplied by Hermes, and does not fall back to the process cwd.
- Background operations capture their client and scope, and obsolete recall workers cannot populate the cache after reinitialization or a session switch.
- New setup/install/update defaults omit fixed workspace/project overrides. In project mode, narrowly matched legacy-generated defaults allow directory routing, while `scope_origin=explicit` preserves an intentional fixed pair.
- Configuration loading is shared by registration, initialization, and the CLI, and accepts UTF-8 BOM files generated by Windows PowerShell.
- `AiMemoryProvider.queue_prefetch()` now accepts the `session_id` keyword Hermes passes (`MemoryManager.queue_prefetch_all`), so the background recall actually runs and the next turn's `prefetch()` is a cache read. Results are cached per `(session_id, query)` and consumed once.
- `AiMemoryProvider.on_memory_write()` now mirrors `add` and `replace` — the actions Hermes announces (its `_MIRRORED_MEMORY_ACTIONS`). The old `write`/`append` gate matched nothing, so no built-in `MEMORY.md` / `USER.md` write was ever mirrored; `write`/`append` stay accepted as synonyms for older callers. A `replace` keeps the superseded entry under `## Substituído`, and `remove` is skipped.
- The tool schemas now use the `parameters` key Hermes normalizes (`MemoryProvider.get_tool_schemas`) instead of `input_schema`, which reached the model as a function with no argument list.
- `initialize()` no longer lets Hermes's `agent_workspace` literal (`"hermes"`) clobber the scope: the checkout's `.ai-memory.toml` is adopted, so Hermes writes the same ai-memory project the other agents in that repository use. An explicit `workspace`/`project` (kwargs, `ai-memory.json`, or `AI_MEMORY_*` env vars) still wins, and a caller reporting no `cwd` keeps the configured scope.
- `initialize()` honours `agent_context`: a cron/subagent run neither writes nor consumes the single-use handoff.
- `on_session_end()` posts the session id instead of the whole transcript (ai-memory reads no body field on `SessionEnd`) and gets `SESSION_END_TIMEOUT` (10s) instead of the 0.5s turn-hook budget, so a slow close no longer loses the session record and its auto handoff.
- Hooks now carry `cwd`, letting the server resolve the session's scope and publish the active project.
- `hermes ai-memory status|config|config-set|link|update` no longer raise `AttributeError`: the host's argparse tree never sets `hermes_home`, so the subcommands resolve it themselves (explicit namespace value, else `get_hermes_home()`, else `HERMES_HOME`/`~/.hermes`). `status` also reads the counters from `counts`, where `/admin/status` nests them, instead of printing `?`.
- `plugin.yaml` declares `python_dependencies` instead of the unknown `pip_dependencies`/`entry_point` keys, and drops the `hooks:` list of ABC method names that no event bus delivers.
- Install/update scripts and `hermes ai-memory update` now detect an empty `$HERMES_HOME/plugins/ai-memory/` directory and re-install instead of treating it as already installed.
- Install/update scripts and CLI command now verify that `__init__.py` exists after install/update and fail loudly if it is missing.
- Install/update scripts now warn if the plugin is found at the wrong nested path `$HERMES_HOME/plugins/memory/ai-memory/`.
- Update backups are now stored in `$HERMES_HOME/.ai-memory-backups/` instead of `$HERMES_HOME/plugins/`, preventing Hermes from discovering backup directories as additional `ai-memory` memory-provider plugins.
- `scripts/install.sh` one-liner (`bash <(curl -sL ...)`) now works when the script is streamed via process substitution. It falls back to downloading the plugin from GitHub and copying it into `$HERMES_HOME/plugins/ai-memory`.
- `scripts/install.ps1` one-liner (`iex ((Invoke-WebRequest ...).Content)`) now works when the script runs in memory. It falls back to downloading the plugin from GitHub and copying it into `$HERMES_HOME\plugins\ai-memory`.
- `AiMemoryProvider.is_available()` now returns `True` whenever `server_url` is configured, instead of requiring an auth token. Hermes only activates a memory provider when `is_available()` is `True`; requiring auth made the plugin appear inactive for default local installs.
- Secrets (`api_key`, `auth_token`) are no longer written to `ai-memory.json`. Existing secrets in the config file are stripped on load. Users must set secrets via environment variables.
- `scripts/update.sh` and `hermes ai-memory update` now strip secrets from backed-up config files when restoring.
- `.ai-memory.toml` is read as UTF-8 with an optional BOM; a leading BOM no longer hides a first-line `workspace`/`project`.
- Marker walk rules match upstream: the boundary is the first marker that declares more than `[capture]` (`[briefing]`-only is a boundary, routes-only is transparent), and the walk stops at `$HOME` inside it or at the nearest checkout root outside it, checking only `cwd` when that directory is not in a checkout.
- Background work (turn sync, session end, recall, memory mirroring) now runs through one helper that prefers Hermes' `agent.memory_provider.spawn_context_thread` and falls back to a daemon thread. Threads are tracked and `shutdown()` joins them under a bounded 5s deadline, since Hermes calls `on_session_end` then `shutdown_all()` and its own drain cannot see them.
- `on_memory_write` mirroring is asynchronous and no longer blocks the caller's turn.
- Search timeout is 5s, deliberately under Hermes' ~8s external-prefetch abandonment bound.
- `write_page` requires both `workspace` and `project` and fails locally with a clear error instead of sending an incomplete body for the server to reject.
- Prefetch keeps the newest queued recall per session+scope (plus an exact-query alias), so the next turn's `prefetch` consumes it even though Hermes queues with one turn's text and prefetches with the next.
- `fetch_handoff` treats HTTP 200 with an empty body as no handoff (upstream's real signal, not 404), leaves a `403` as an error, and uses a 2.0s timeout.
- `search` never sends a lone `workspace` or `project`; upstream rejects the pair-less scope with HTTP 400.
- `save_config` still returns the list of skipped secret keys (upstream declares `-> None`); documented as this provider's real return rather than the upstream signature.
- `AiMemoryProvider.queue_prefetch()` now accepts the `session_id` keyword Hermes passes (`MemoryManager.queue_prefetch_all`), so the background recall actually runs and the next turn's `prefetch()` can consume it. Results are cached per exact query and as the newest entry per session+scope.

### Documentation

- Updated `README.md`, `docs/guide.md`, `docs/reference.md`, and `docs/common-problems.md` for the corrected contracts: background prefetch and its per-session cache, the `add`/`replace` mirroring vocabulary, the minimal `session-end` payload, scope resolution through `.ai-memory.toml`, the `hermes ai-memory …` command names and the `counts` shape of `status`, and the client pause.
- Added a "Scope Resolution" section to `docs/reference.md`.
- Updated README, docs/guide.md, docs/reference.md, and docs/common-problems.md to document install/uninstall scripts, fallback behavior, config-removal flags, the `REPO_TARBALL_URL` override variable, env-only secret handling, and pre-flight/dry-run/confirmation features.
- Corrected activation instructions across the READMEs, guide, and troubleshooting: `hermes plugins enable ai-memory` only loads the plugin; `hermes memory setup` (or `memory.provider: ai-memory`) activates it, and `plugins.enabled` is unrelated to memory-provider activation.
- Rewrote `docs/directory-scope-windows.md` for the session-directory fallback and the new `scope_diagnostics()` provenance keys.
- Corrected `docs/reference.md`: search hits expose `rank` (no `score`); `write_page` returns `page_id` with no `ok` field; handoff uses a 2.0s timeout and the empty-200-body no-handoff signal; `search` scope is all-or-nothing; `save_config` is documented with this provider's return value, not upstream's `-> None`.
- Documented the workspace-only marker resolution, its authorization rule table, and the migration path to the derived project.
- Updated the verified upstream contract to ai-memory 3.2.0 (3.x); stale 1.28.1 references in `tests/test_1281_compat.py` and `tests/conftest.py` are corrected without renaming files or tests. Bumped `plugin.yaml` and `pyproject.toml` to `0.2.0`.

## [0.1.0] — 2026-07-03

### Added

- **Phase 1 — Config** (REQ-001–REQ-006):
  - `AiMemoryConfig` dataclass with typed fields
  - Config schema for `hermes memory setup` wizard
  - JSON file persistence (`$HERMES_HOME/ai-memory.json`)
  - Env-var fallback (`AI_MEMORY_SERVER_URL`, `AI_MEMORY_API_KEY`, `AI_MEMORY_AUTH_TOKEN`)
  - Extra-key filtering on config load (future-proof)
  - Roundtrip and corrupt-file handling

- **Phase 2 — Client** (REQ-007–REQ-010):
  - `AiMemoryClient` typed HTTP wrapper using `httpx.Client`
  - `search()` — `GET /admin/search` with workspace/project scoping
  - `write_page()` — `POST /admin/write-page` with tier, pinned, tags
  - `status()` — `GET /admin/status`
  - `send_hook()` — `POST /hook` with event/session/payload
  - `fetch_handoff()` — `GET /handoff` with 404 → None fallback
  - Persistent session (connection pooling) + per-request timeouts
  - Auth header injection via Bearer token

- **Phase 3 — Provider** (REQ-011–REQ-019):
  - `AiMemoryProvider` implementing Hermes `MemoryProvider` ABC
  - `is_available()` — checks credentials (not server URL default)
  - `initialize()` — resolves workspace/project from kwargs, reloads config
  - `prefetch()` — synchronous search before each model turn
  - `queue_prefetch()` — daemon-thread background search
  - `sync_turn()` — daemon-thread turn capture (swallows errors)
  - `on_session_end()` — daemon-thread session finalization
  - `on_memory_write()` — mirrors Hermes built-in memory to ai-memory wiki
  - `handle_tool_call()` — dispatches search/write/status
  - `system_prompt_block()` — model context injection
  - Return-type alignment (`str` not `str | None`)
  - Kwargs absorption on all hook methods
  - `metadata` param on `on_memory_write`

- **Phase 4 — Entry Point** (REQ-020–REQ-022):
  - `register()` using `ctx.register_memory_provider(instance)`
  - Config file loading from `$HERMES_HOME` + env-var overrides
  - `sys.path` insertion for Hermes loader compatibility
  - `plugin.yaml` with hooks declaration (`on_session_end`, `sync_turn`, `on_memory_write`)
  - `pip_dependencies` in plugin metadata (`httpx`)

- **Phase 5 — CLI** (REQ-023–REQ-027):
  - `register_cli(subparsers)` — Hermes CLI integration
  - `cmd_status` — server reachability with page/session counts
  - `cmd_config` — config display (secrets masked)
  - `cmd_link` — symlink plugin into Hermes profile
  - Uses `AiMemoryClient` directly (no provider dependency)

- **Code Review Fixes — Round 1** (2026-07-03):
  - `is_available()` — fixed tautology (was `return True`)
  - Production import loading via `sys.path.insert` in `__init__.py`
  - Unified config precedence: env > file > defaults
  - Thread-safe config capture in daemon thread closures
  - `httpx` declared in `[project] dependencies`
  - `on_memory_write` wrapped in try/except
  - Persistent httpx.Client (connection pooling)
  - CLI uses AiMemoryClient directly instead of provider
  - `plugin.yaml` declares all 3 hooks
  - Bare `except:` → specific exception types
  - `kwargs.pop` → `.get` pattern
  - Test assertions for `send_hook` call chain

- **Code Review Fixes — Round 2** (2026-07-03):
  - Added `__all__ = ["register"]` to `__init__.py`
  - Documented `sys.path.insert` rationale in both `__init__.py` and `conftest.py`
  - `_write()` now defaults `ok` to `False` instead of `True`
  - `on_memory_write` now logs exception via `log.warning` instead of silent pass
  - `search()` handles non-dict API response gracefully
  - `test_queue_prefetch` verifies `prefetch` is actually called
  - Removed no-op `assert True` from hook error test
  - Added test for env-over-file config precedence
  - Added test for non-dict search response

### Technical

- 91 tests across 5 test files
- 94%+ test coverage
- ruff clean (0 errors)
- mypy clean (0 issues, with documented `ai-memory` exclusion)
- Python 3.10+ with `from __future__ import annotations`
- Dependencies: `httpx>=0.28`
- Dev tooling: pytest, pytest-asyncio, pytest-cov, ruff, mypy, pyyaml
