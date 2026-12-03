# Issue #8 — Bare-name sibling imports shadow Hermes's own modules

> **Historical record** of how issue #8 was diagnosed and fixed, kept as written. Code and upstream references are as of that fix. For current behaviour see the [README](../../README.md), the [usage guide](../guide.md) and the [reference](../reference.md).

**Status:** fixed in `v0.2.2` (`63413fc`, merged as PR #16).

## The defect

Every plugin module inserted its directory at `sys.path[0]` and imported its siblings by bare name:

```python
sys.path.insert(0, _PLUGIN_DIR)
from config import AiMemoryConfig
```

In-process, that path entry stays first for the life of the Hermes process, so a bare `cli` import resolved to the plugin's `cli.py` instead of Hermes' own top-level `cli` module. Hermes imports its own lazily in several places — `gateway/slash_commands.py`, `gateway/run_busy.py`, `tui_gateway/prompt_attachments.py`, `tui_gateway/slash_worker.py` — and those imports then failed with `ImportError`.

`config`, `client` and `provider` are equally generic names and could collide the same way.

## The fix

Sibling imports are **relative** when Hermes loads the plugin as a package, with an absolute fallback for standalone use:

```python
try:
    from .config import AiMemoryConfig, marker_briefing
except ImportError:  # standalone: a bare checkout, or a direct import
    from config import AiMemoryConfig, marker_briefing
```

The fallback does **not** touch `sys.path` — that was the other half of the problem. Removing the insert without adding relative imports would have broken the plugin outright.

This relies on upstream's loader, verified against current `main`:

- `plugins/plugin_loader.py` — *"Order matters: parents first (relative imports need them), then siblings as `module_name.<stem>` (so `from ._x import Y` resolves), then the module."*
- `plugins/memory/__init__.py` — a user provider loads as `_hermes_user_memory.<name>`, and `cli.py` loads as `<name>.cli` via `spec_from_file_location`, with the parent packages registered first so relative imports resolve.

So the file name `cli` is fine — it is only the bare import that collided.

## Verification

With the plugin loaded the way Hermes loads it:

```
plugin dir on sys.path: False
`import cli` resolves to: <hermes>/cli.py
Hermes' save_config_value still reachable: True
```

Also confirmed in a subprocess with a clean `sys.path` that importing the plugin adds **nothing** to the path.

## Regression tests

Two, in `tests/test_entry.py`:

- a source-level assertion that no plugin module touches `sys.path`
- a check that a package-style load leaves a host module named `cli` reachable

The source-level one carries the signal: the test suite itself puts the plugin directory on `sys.path` in `conftest.py`, so a runtime assertion cannot tell who added it. The test was confirmed to **fail on the previous code** — a first attempt at a runtime-only assertion passed on both and was therefore vacuous.

## A correction to our own docs

`tests/conftest.py` said the plugin is loaded *"as a standalone module (not a package) by Hermes"*, with the `sys.path` insert described as matching *"the production loading model exactly"*. That was wrong — upstream loads it as a package. The insert was only ever needed for the standalone fallback, which is exactly why the relative import has to come first.

`docs/common-problems.md` (the `ImportError` entry) was updated to match, and `tests/conftest.py`'s comment was corrected.
