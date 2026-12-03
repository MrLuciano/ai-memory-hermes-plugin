# ai-memory-hermes-plugin

## ai-memory Hermes Memory Provider Plugin
Connects [Hermes Agent](https://hermes-agent.nousresearch.com) to [ai-memory](https://github.com/akitaonrails/ai-memory) as a first-class memory provider.

## Quick Start

```bash
# Install plugin
mkdir -p "$HERMES_HOME/plugins/ai-memory"
cp -r plugins/memory/ai-memory/* "$HERMES_HOME/plugins/ai-memory/"

# Enable
hermes plugins enable ai-memory
hermes memory setup

# Verify
hermes memory status
```

## Development

```bash
uv sync
uv run ruff check .
uv run mypy tests
uv run python scripts/typecheck_plugin.py
uv run pytest --cov
```

## Cleanup
After a development session, execute a cleanup on local generated temporary files. Also do that after pushing to git.
Watch all used temp files, worktrees, etc. in the code space and related scripts in order to do a proper cleanup.


## Project Structure

```
plugins/memory/ai-memory/
├── __init__.py   # Plugin entry point
├── plugin.yaml   # Hermes metadata
├── provider.py   # AiMemoryProvider implementation
├── client.py     # AiMemoryClient HTTP wrapper
├── spool.py      # On-disk spool for undelivered events
├── config.py     # Config schema + persistence
├── cli.py        # `hermes ai-memory` subcommands
└── README.md     # Plugin setup instructions
```

## Docs
Keep documentation updated whenever we have code changed by fixing bugs or adding features.
- [README.md](README.md) — overview, features, quick start, credits
- [docs/README.md](docs/README.md) — index of all docs
- [docs/installation.md](docs/installation.md) — install, activate, update, uninstall
- [docs/guide.md](docs/guide.md) — detailed usage, lifecycle, tool guide
- [docs/reference.md](docs/reference.md) — full API reference (config, client, provider, CLI)
- [docs/common-problems.md](docs/common-problems.md) — troubleshooting
- [docs/compatibility.md](docs/compatibility.md) — ai-memory and Hermes contracts; update it when upstream changes
- [docs/history/](docs/history/) — historical records, kept as written
- [plugins/memory/ai-memory/README.md](plugins/memory/ai-memory/README.md) — ships inside the plugin folder; absolute links only
- [CHANGELOG.md](CHANGELOG.md) — version history

## Project info
- **Version:** 0.3.1
- **Branch:** main
- **Remote:** https://github.com/MrLuciano/ai-memory-hermes-plugin.git
