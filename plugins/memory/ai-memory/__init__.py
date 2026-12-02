from __future__ import annotations

import os

# Import siblings relatively when Hermes loads this plugin as a package
# (it registers the package shell and the siblings as module_name.<stem>,
# so `from .config import ...` resolves). Relative imports keep the plugin's
# modules out of the top-level namespace: a bare `cli` on sys.path would
# otherwise shadow Hermes' own top-level `cli` module, whose lazy imports
# (`from cli import save_config_value`) then fail.
#
# When the plugin is loaded STANDALONE - a bare checkout, the test suite, or a
# direct `python -c "import provider"` - there is no package, so relative
# imports raise ImportError. Fall back to the absolute sibling names then.
# That fallback does NOT touch sys.path, so it cannot shadow anything.
try:
    from .config import load_config
    from .provider import AiMemoryProvider
except ImportError:  # pragma: no cover - exercised by the standalone path
    from config import load_config  # type: ignore[no-redef]
    from provider import AiMemoryProvider  # type: ignore[no-redef]

__all__ = ["register"]


def _hermes_home() -> str:
    """Hermes home for ``register``, resolved the way Hermes resolves it.

    ``get_hermes_home()`` applies the context-local override, then
    ``HERMES_HOME``, then the platform default
    (hermes_constants.py:188-195), so the plugin agrees with the host. Fall
    back to the env/default pair when Hermes is not importable: the plugin
    must still load standalone (tests, CLI, a bare checkout).
    """
    try:
        from hermes_constants import get_hermes_home

        return str(get_hermes_home())
    except ImportError:
        return os.environ.get("HERMES_HOME", os.path.expanduser("~/.hermes"))


def register(ctx: object) -> None:
    hermes_home = _hermes_home()
    # Share config validation/env precedence with initialize() and the CLI.
    config = load_config(hermes_home)

    provider = AiMemoryProvider(config=config)
    ctx.register_memory_provider(provider)  # type: ignore[union-attr]
