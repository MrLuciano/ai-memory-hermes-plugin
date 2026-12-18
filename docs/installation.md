# Installation

This guide installs the ai-memory memory provider into Hermes Agent, activates it, and shows how to update or remove it. For what each setting does afterwards, see the [usage guide](guide.md); for problems, see [common problems](common-problems.md).

- [Prerequisites](#prerequisites)
- [Install on Linux or macOS](#install-on-linux-or-macos)
- [Install on Windows](#install-on-windows)
- [Install by hand](#install-by-hand)
- [Activate the provider](#activate-the-provider)
- [First run](#first-run)
- [Verified downloads](#verified-downloads)
- [Update](#update)
- [Uninstall](#uninstall)
- [Upgrading from an older version](#upgrading-from-an-older-version)

## Prerequisites

| Need | Version | Notes |
|---|---|---|
| Hermes Agent | 0.23.x–1.0.x (verified against v0.23.6 and v1.0.7) | with plugin support; see [compatibility](compatibility.md) |
| ai-memory server | 3.x (verified against v3.7.5) | `ai-memory serve`, by default on `http://127.0.0.1:49374` |
| Python | 3.10+ | the interpreter Hermes runs in |
| `httpx` | 0.28+ | must be importable by Hermes; Hermes reports a missing one but does not install it |
| Linux/macOS scripts | `bash`, `curl`, `tar`, and `sha256sum` or `shasum` | |
| Windows scripts | PowerShell 5.1+ with .NET | default on Windows 10/11 and Windows Server 2016+ |

Start the server first:

```bash
# Install ai-memory: https://github.com/akitaonrails/ai-memory
ai-memory serve
```

The plugin goes in `$HERMES_HOME/plugins/ai-memory`. `HERMES_HOME` defaults to `~/.hermes`, or `%LOCALAPPDATA%\hermes` on Windows, where Hermes keeps it since 0.22. Hermes does not find it at `$HERMES_HOME/plugins/memory/ai-memory`; the scripts warn when they see that path.

**Profiles.** Each Hermes profile has its own home, `<default home>/profiles/<name>` (`hermes profile list` shows them), with its own plugins and `memory.provider`. The scripts install into one home: `HERMES_HOME` if it is set, else the default. To install into a named profile, set `HERMES_HOME` to that profile's folder first.

**Windows, plugin 0.3.2 and earlier.** The Windows scripts used to default to `%USERPROFILE%\.hermes`, which Hermes does not read unless `HERMES_HOME` points there. The current scripts install into `%LOCALAPPDATA%\hermes` and warn when an old copy is left in `%USERPROFILE%\.hermes`. `update.ps1` and `uninstall.ps1` act on that old copy when it is the only one. Remove it with `$env:HERMES_HOME = "$env:USERPROFILE\.hermes"; .\scripts\uninstall.ps1`, then install again without `HERMES_HOME`.

## Install on Linux or macOS

### From the latest release (one-liner)

```bash
bash <(curl -sL https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.sh)
```

The script downloads the latest GitHub release, checks it against the release's `SHA256SUMS` ([verified downloads](#verified-downloads)), copies the plugin into `$HERMES_HOME/plugins/ai-memory` and writes `$HERMES_HOME/ai-memory.json` if it does not exist yet:

```json
{
  "server_url": "http://127.0.0.1:49374",
  "search_scope": "project"
}
```

Common variations:

```bash
URL=https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.sh

# Another server
AI_MEMORY_SERVER_URL=http://10.0.0.42:49374 bash <(curl -sL "$URL")

# A specific release
bash <(curl -sL "$URL") --ref=vX.Y.Z

# Preview only
bash <(curl -sL "$URL") --dry-run

# No prompts (CI)
FORCE=true bash <(curl -sL "$URL")
```

### From a clone (for development)

```bash
git clone https://github.com/MrLuciano/ai-memory-hermes-plugin.git
cd ai-memory-hermes-plugin
bash scripts/install.sh
```

Run from a clone, the script **symlinks** `$HERMES_HOME/plugins/ai-memory` to `plugins/memory/ai-memory`, so edits in the clone take effect on the next Hermes start. This is also the way to run `main` rather than a release.

## Install on Windows

### From the latest release (one-liner)

```powershell
powershell -c "iex ((Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.ps1').Content)"
```

As on Linux, it downloads and verifies the latest release and copies it into `$HERMES_HOME\plugins\ai-memory`. To use another server or release, set the environment variables first:

```powershell
$env:AI_MEMORY_SERVER_URL = 'http://10.0.0.42:49374'
$env:AI_MEMORY_PLUGIN_REF = 'vX.Y.Z'
iex ((Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/install.ps1').Content)
```

### From a clone

```powershell
git clone https://github.com/MrLuciano/ai-memory-hermes-plugin.git
cd ai-memory-hermes-plugin
.\scripts\install.ps1                         # creates an NTFS junction to the clone
.\scripts\install.ps1 -ServerUrl http://10.0.0.42:49374 -DryRun
```

`-ServerUrl` wins over `AI_MEMORY_SERVER_URL`. The script files are saved as UTF-8 with a BOM, which Windows PowerShell 5.1 needs; keep it if you edit them.

### Script options

| Option | Bash | PowerShell | Env var |
|---|---|---|---|
| Preview without changes | `--dry-run` | `-DryRun` | `DRY_RUN=true` (PowerShell only) |
| Skip prompts | `--yes`, `-y` | `-Yes` | `FORCE=true` |
| Release tag | `--ref=TAG` | `-Ref TAG` | `AI_MEMORY_PLUGIN_REF` |
| Server URL for a new config | — | `-ServerUrl URL` | `AI_MEMORY_SERVER_URL` |
| Custom archive | — | — | `REPO_TARBALL_URL` + `REPO_SHA256` |
| Allow a custom archive without a checksum | `--insecure-skip-verify` | `-InsecureSkipVerify` | — |
| Help | `--help` | — | — |

Before changing anything, every script checks the Hermes CLI, whether Hermes is running (restart it afterwards), whether the server answers `/admin/status`, the current plugin state, write access to `$HERMES_HOME/plugins/`, the config file, and the wrong nested path. Run without a terminal (piped), a script warns and continues; `FORCE=true` or `--yes` silences that.

## Install by hand

```bash
# httpx in the environment Hermes runs in
uv pip install --system httpx          # or: pip install 'httpx>=0.28'

mkdir -p "$HERMES_HOME/plugins/ai-memory"
cp -r plugins/memory/ai-memory/* "$HERMES_HOME/plugins/ai-memory/"
```

A hand install writes no config: the defaults apply (`server_url` `http://127.0.0.1:49374`, `search_scope` `global` until a config file says otherwise). Create `$HERMES_HOME/ai-memory.json` with `"search_scope": "project"`, or run `hermes memory setup`.

## Activate the provider

```bash
hermes memory setup               # makes it the memory provider (memory.provider: ai-memory)
hermes plugins enable ai-memory   # optional: clears a plugins.disabled entry
```

Activation is `memory.provider: ai-memory` in `config.yaml`, which `hermes memory setup` writes. Hermes loads a memory provider from `memory.provider` alone; only an entry in `plugins.disabled` stops it. `hermes plugins enable ai-memory` adds it to the allow-list and clears that entry, so it is optional unless the plugin was disabled (Hermes v0.23.6 to v1.0.7). `plugins.enabled` does not choose the provider, and the general plugin loader skips `exclusive` plugins. The `hermes ai-memory …` commands exist only while ai-memory is the active provider. The wizard also asks for each config field; Hermes stores the tokens in its own `.env`, never in `ai-memory.json`. Leave workspace and project blank to route by directory.

Restart Hermes (or start a new session) after installing or updating.

## First run

1. **Server and token.** `server_url` comes from `ai-memory.json` or `AI_MEMORY_SERVER_URL`. A token, if your server needs one, comes only from the environment:

   ```bash
   export AI_MEMORY_AUTH_TOKEN=your-token    # or AI_MEMORY_API_KEY
   ```

   Over plain `http://` to a host that is not loopback the token travels unencrypted, and the plugin logs a warning.

2. **Scope.** Memory is written to a workspace and project. Pin them per repository with an `.ai-memory.toml` at its root, the same marker ai-memory's other clients read:

   ```toml
   workspace = "acme"
   # project = "acme-api"   # optional: derived from the git remote when omitted
   ```

   Without a marker or an explicit `AI_MEMORY_WORKSPACE` / `AI_MEMORY_PROJECT`, the session can recall but never writes. The rules are in the [usage guide](guide.md#project-isolation).

3. **Verify.**

   ```bash
   hermes memory status        # Hermes: is ai-memory the active provider?
   hermes ai-memory status     # the plugin: server version and counts
   hermes ai-memory config     # effective settings and where secrets come from
   ```

## Verified downloads

The scripts and `hermes ai-memory update` download a GitHub **release**, never a branch. Each published release carries `ai-memory-hermes-plugin.tar.gz`, `ai-memory-hermes-plugin.zip` and `SHA256SUMS`, attached by the repository's `release-assets` workflow from the tagged source. The archive is checked against `SHA256SUMS` before it is unpacked; a missing or mismatched checksum stops the install.

- **Pin a release:** `--ref=TAG`, `-Ref TAG` or `AI_MEMORY_PLUGIN_REF=TAG`.
- **Use your own archive:** `REPO_TARBALL_URL` must be `https://` and comes with `REPO_SHA256=<sha256 of the archive>`. Without the checksum it is refused unless you pass `--insecure-skip-verify` / `-InsecureSkipVerify`.
- **Releases without the files:** a release published before the `release-assets` workflow existed (v0.3.0 and earlier) has no `SHA256SUMS` until a maintainer runs the workflow for it, and the scripts refuse it. Until then, install [from a clone](#from-a-clone-for-development).
- **What the check proves:** the file is the one the release published. It does not protect against a compromised repository account.

## Update

```bash
bash scripts/update.sh                 # latest release; --ref=TAG pins one
bash scripts/update.sh --dry-run
UPDATE_FROM_LOCAL=true bash scripts/update.sh    # copy from this clone instead
bash <(curl -sL https://raw.githubusercontent.com/MrLuciano/ai-memory-hermes-plugin/main/scripts/update.sh)
```

```powershell
.\scripts\update.ps1                   # -Ref TAG pins one
.\scripts\update.ps1 -DryRun
.\scripts\update.ps1 -FromLocal        # or $env:UPDATE_FROM_LOCAL="true"
```

From inside Hermes:

```bash
hermes ai-memory update                # --ref TAG, --insecure-skip-verify
```

Every update backs up the current plugin to `$HERMES_HOME/.ai-memory-backups/ai-memory.bak.<timestamp>` (outside `plugins/`, so Hermes does not load it as a second provider) and keeps `ai-memory.json`. With the scripts' `UPDATE_FROM_LOCAL` / `-FromLocal`, a symlink or junction install stays a link to the clone; without it, the link is replaced by a copy of the downloaded release. `hermes ai-memory update` always downloads for a linked install; update a clone with `git pull` instead.

## Uninstall

```bash
bash scripts/uninstall.sh              # --dry-run, --yes
REMOVE_CONFIG=true bash scripts/uninstall.sh     # also delete ai-memory.json
```

```powershell
.\scripts\uninstall.ps1                # -DryRun, -Yes
.\scripts\uninstall.ps1 -RemoveConfig
```

The scripts remove `$HERMES_HOME/plugins/ai-memory` (a link is removed as a link; the clone it points to is not touched) and run `hermes plugins disable ai-memory` when the CLI is available. Set `memory.provider` to another provider, or remove it, in Hermes' `config.yaml`.

These stay behind and can be deleted by hand:

- `$HERMES_HOME/ai-memory.json` unless `REMOVE_CONFIG` / `-RemoveConfig`
- `$HERMES_HOME/.ai-memory-hook-spool/` — hook events not yet delivered
- `$HERMES_HOME/.ai-memory-backups/` — earlier versions
- the memory itself, which lives on the ai-memory server

## Upgrading from an older version

- **To 0.2.0:** a workspace-only `.ai-memory.toml` now derives its project from the git remote, so pages written before under `hermes` / `hermes-default` are no longer found by project-scoped recall. Pin the old scope to keep it; see [Migration](../README.md#migration-workspace-only-markers).
- **To 0.2.1:** new installs default to `search_scope: project`. An existing config without the key keeps `global`; `hermes ai-memory config-set search_scope project` switches it.
- **To the release after 0.3.0:** installs and updates download a verified release. A release published before the `release-assets` workflow has no `SHA256SUMS`; pin one that has, or see [common problems](common-problems.md#install-or-update-fails-with-checksum-mismatch-or-could-not-download-sha256sums).

The full history is in the [changelog](../CHANGELOG.md).
