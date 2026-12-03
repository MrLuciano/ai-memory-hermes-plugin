# Issue #10 — `search_scope` defaults to "global"

> **Historical record** of how issue #10 was diagnosed and fixed, kept as written. Code and upstream references are as of that fix. For current behaviour see the [README](../../README.md), the [usage guide](../guide.md) and the [reference](../reference.md).

**Status:** fixed in `v0.2.2` (`49bead7`, merged as PR #17).

## The defect

`search_scope` defaulted to `global`, so prefetch and the recall paths pulled pages from **every** project on the server into the current Hermes turn.

On a server shared across several projects, including client work, that is a confidentiality problem rather than only noise: unrelated client material showed up in Hermes' context before it was noticed.

## The fix

**New installs get `"search_scope": "project"`**, written by all four installers and offered as the setup wizard's default.

**An existing config file without the key keeps `global`** — so no current install changes behaviour silently. The dataclass default stays `global` for exactly this reason; only the installers and the wizard write the key explicitly.

`hermes ai-memory config` prints a notice when the effective mode is `global`:

```
  search_scope: global

  NOTE: search_scope is 'global', so recall searches EVERY project on
  the server — including any other client's or team's material.
  Set 'project' to restrict recall to this project:
    hermes ai-memory config-set search_scope project
```

## One addition option 1 needed to be safe

Option 1 as written would have shipped a **broken default**.

Project-scoped recall needs a resolved scope. With `search_scope: "project"` and no `.ai-memory.toml` marker and no explicit pin, the scope cannot be resolved — and the old behaviour there was to return an error:

```
fresh install, search_scope='global',  NO marker: scope_known=False  search ok=True
fresh install, search_scope='project', NO marker: scope_known=False  search ok=False
```

So a fresh install with no marker would have got **no recall at all** — worse than the confidentiality risk it fixes. The operator asked for narrower recall, not for none.

**A project scope that cannot be resolved now falls back to the global search** instead of erroring. The fallback is reported, never silent:

- `scope_diagnostics()["search_scope_fallback"]` — `true` when it is in effect
- it is a read-only fallback: an unknown scope still authorizes **no writes**

## Verification

```
FRESH INSTALL (search_scope=project)
  with marker:  scope_known=True  fallback=False  search sent workspace='w' project='p'
  no marker:    scope_known=False fallback=True   search sent workspace=None project=None
EXISTING INSTALL (no search_scope key -> stays global)
  with marker:  scope_known=True  fallback=False  search sent workspace=None project=None
```

## Tests

Three new tests cover the new behaviour. Four existing tests encoded the old contract and were updated **with the reason**:

- the `search_scope` roundtrip and setup-schema defaults
- the installer templates
- the project-search fallback (renamed to `test_project_search_falls_back_to_global_when_scope_is_unknown`)
- the invalid-cwd diagnostics — which asserted *zero* network calls; it now asserts that only **unscoped reads** reach the server and that no write does

Confirmed the new tests **fail on the previous code**.

## A related point

The `global` mode reaches every project on the server, but so does the **write** side in one specific case: `USER.md` content is mirrored into whichever project is active. That is issue #11, and it is why the two interact — with a derived project, personal notes can land in a project wiki that may be shared.
