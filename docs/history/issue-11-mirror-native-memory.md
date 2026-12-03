# Issue #11 — Add a config key to turn off MEMORY.md / USER.md mirroring

> **Historical record** of how issue #11 was diagnosed and fixed, kept as written. Code and upstream references are as of that fix. For current behaviour see the [README](../../README.md), the [usage guide](../guide.md) and the [reference](../reference.md).

**Status:** fixed in `v0.2.3` (`0e49a19`, merged as PR #18).

## The defect

`on_memory_write` mirrored every native memory write into the wiki, and nothing turned it off.

`USER.md` is the sensitive one: it holds personal, cross-project memory, so mirroring it into whichever project is active

- puts personal notes into a project wiki that may be shared with a team or a client, and
- duplicates the same entry across every project Hermes was in when it changed.

## The fix

`mirror_native_memory` selects which stores are mirrored, using the shape proposed in the issue:

| Value | Mirrored |
|---|---|
| `both` (default) | `MEMORY.md` and `USER.md` — the previous behaviour |
| `memory` | `MEMORY.md` only |
| `user` | `USER.md` only |
| `none` | nothing |

```bash
hermes ai-memory config-set mirror_native_memory memory
```

Also read from `AI_MEMORY_MIRROR_NATIVE_MEMORY`, shown by `hermes ai-memory config`, and an invalid value is rejected before saving.

The default stays `both`, so no current install changes behaviour silently.

## Target names

The plugin receives Hermes' store names unchanged — the memory tool's `target` is validated as exactly `"memory"` or `"user"`:

```python
# tools/memory_tool.py — _memory_target_error
if not isinstance(target, str) or target not in {"memory", "user"}:
    ... "Invalid memory target '{target}'. Use 'memory' or 'user'."
```

and `agent/memory_manager.py` passes `tool_args["target"]` straight through. The mirrored pages are `hermes-memory/memory.md` and `hermes-memory/user.md`.

An **unrecognised target is not mirrored**: it is not a store the plugin knows how to place, and guessing would put the content somewhere arbitrary.

## Verification

```
mirror_native_memory='both':   wrote hermes-memory/memory.md  '# project note'
                                wrote hermes-memory/user.md    '# PERSONAL note'
mirror_native_memory='memory': wrote hermes-memory/memory.md  '# project note'
mirror_native_memory='user':   wrote hermes-memory/user.md    '# PERSONAL note'
mirror_native_memory='none':   wrote nothing
```

## Tests

Seven new tests cover the four modes, the unknown target, the validation and the config roundtrip. Confirmed they **fail on the previous code**.

Two existing tests used the placeholder target `"notes/foo"`, which is not a store Hermes announces; they now use `"memory"`.

## Interaction with #10

With a workspace-only marker the project is derived from the git remote, so `USER.md` content would land in whatever project that repository resolves to. A repository whose wiki may be shared with a client is exactly the case where `mirror_native_memory=memory` (or `none`) is the right setting.
