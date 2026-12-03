# Issue #7 — Hermes CLI and `hermes -z` sessions get no project scope

> **Historical record** of how issue #7 was diagnosed and fixed, kept as written. Code and upstream references are as of that fix. For current behaviour see the [README](../../README.md), the [usage guide](../guide.md) and the [reference](../reference.md).

**Status:** fixed in `v0.2.0` (`e11b86f`, merged as PR #15).

## The defect

`AiMemoryProvider.initialize()` resolved the scope from `kwargs["cwd"]` alone. Hermes only passes `cwd` to a memory provider when the agent has a session cwd:

```python
# agent/agent_init.py — _memory_provider_init_kwargs
if agent.session_cwd:
    kwargs["cwd"] = agent.session_cwd
```

`agent.session_cwd` comes from the `AIAgent(cwd=...)` argument and from the TUI/desktop gateway. The classic interactive CLI and the one-shot `hermes -z` build `AIAgent` **without** `cwd=`, so the provider never got one.

With no cwd the marker walk returned `{}`, the config defaults applied, and `scope_diagnostics()` reported:

```
workspace='hermes' project='hermes-default' scope_known=False writes_allowed=False
```

Every write path then no-opped: turn sync, session end, memory mirroring, the write tool, and the handoff fetch. Recall still ran, but unscoped — so the failure was **silent**. Memory simply never accumulated.

## The fix

The session directory is now resolved as:

```
AI_MEMORY_CWD  >  Hermes `cwd` kwarg  >  agent.runtime_cwd.resolve_agent_cwd()
```

That is the fallback the issue suggested, reached through Hermes' own helper rather than a private copy of the rule. `agent/runtime_cwd.py` resolves as session override → `TERMINAL_CWD` → `os.getcwd()`, with each candidate validated as a real directory — so the CLI and `hermes -z` paths get a directory without the plugin reimplementing Hermes' precedence.

Two deliberate differences from the issue's suggestion:

- **No `os.getcwd()` fallback in the plugin itself.** It comes from Hermes' helper, not from us. The plugin still requires an absolute, existing directory and never infers one on its own — `os.getcwd()` in a daemon or service process can be `/`, and silently resolving a scope from that would be worse than resolving none.
- **`AI_MEMORY_CWD` is an explicit operator override** that wins over both, and fails closed if invalid rather than falling through to a different directory.

`scope_diagnostics()` reports which path was used (`cwd_source`: `environment` / `kwargs` / `runtime` / empty).

## The `hermes -z` hook-set interaction

`ai-memory install-hooks --agent hermes` advises keeping only `pre_tool_call` and `post_tool_call`, which is correct for TUI and desktop sessions where Hermes passes a cwd — but those sessions then capture every prompt twice, since the plugin also mirrors the hook set.

With the cwd fallback in place this is now consistent: the plugin covers prompt capture and session-end on the CLI paths too, so keeping the reduced hook set no longer loses turns. The double-capture concern for TUI/desktop is unchanged and still worth deciding separately — but it is a duplicate-capture question, not a data-loss one.

## One part of the suggestion not done

The scope line is still `log.info`, not `warning`, for the unknown-scope case. What exists is a `log.warning` for the adjacent case that matters to users — a session that resolves a **derived** project (`v0.2.1`) — because that is the case where memories have moved and the operator may want to pin the scope back.

## Verification

```
D) no cwd kwarg + agent.runtime_cwd -> REAL dir
   ws='movvia' proj='acme-movvia' ws_src='marker' proj_src='derived' cwd_src='runtime'
   WRITES ENABLED: True
```

Regression tests: `tests/test_directory_scope.py` (runtime-cwd resolution, `AI_MEMORY_CWD` precedence, unresolvable read-only) and `tests/test_cwd_diagnostics.py`.
