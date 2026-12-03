# Documentation

## Using the plugin

| Document | For |
|---|---|
| [installation.md](installation.md) | Installing, activating, updating and removing the plugin, on Linux, macOS and Windows |
| [guide.md](guide.md) | How it behaves: scope, the lifecycle, mirroring, the tools, prompt safety, development |
| [reference.md](reference.md) | Every config key, environment variable, method, CLI command and script option |
| [common-problems.md](common-problems.md) | Symptoms, causes and fixes |
| [directory-scope-windows.md](directory-scope-windows.md) | Diagnosing which directory and scope a session resolved, on Windows in particular |
| [compatibility.md](compatibility.md) | What the plugin relies on in ai-memory and Hermes Agent, and how it was kept in line |

The [README](../README.md) is the overview, and the [changelog](../CHANGELOG.md) the version history.

## History

Records kept as they were written. They explain past decisions; they do not describe the current code.

| Document | Record of |
|---|---|
| [history/HERMES_MEMORY_PLUGIN_AI-MEMORY.md](history/HERMES_MEMORY_PLUGIN_AI-MEMORY.md) | The research and design before the plugin existed |
| [superpowers/specs/2026-07-02-hermes-ai-memory-plugin-design.md](superpowers/specs/2026-07-02-hermes-ai-memory-plugin-design.md) | The original design spec |
| [history/REVIEW.md](history/REVIEW.md) | The code review of v0.1.0 |
| [history/issue-7-session-directory-fallback.md](history/issue-7-session-directory-fallback.md) | #7: sessions without a working directory got no scope |
| [history/issue-8-no-sys-path-shadowing.md](history/issue-8-no-sys-path-shadowing.md) | #8: bare sibling imports shadowed Hermes' own modules |
| [history/issue-10-project-scoped-recall.md](history/issue-10-project-scoped-recall.md) | #10: recall defaulted to every project on the server |
| [history/issue-11-mirror-native-memory.md](history/issue-11-mirror-native-memory.md) | #11: a setting to stop mirroring `MEMORY.md` / `USER.md` |
