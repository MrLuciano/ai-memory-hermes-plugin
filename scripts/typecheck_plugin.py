"""Type-check the plugin's own source with mypy --strict.

``plugins/memory/ai-memory`` is not an importable package name (it has a
dash), so mypy cannot be pointed at it directly, and ``mypy tests`` only
checks what the tests reach. This copies the plugin's modules into a
temporary package with a valid name and checks that package, with the
project's mypy settings.

Usage: uv run python scripts/typecheck_plugin.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "memory" / "ai-memory"
PACKAGE = "ai_memory_plugin"


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        package = Path(tmp) / PACKAGE
        package.mkdir()
        for source in sorted(PLUGIN.glob("*.py")):
            shutil.copy2(source, package / source.name)
        command = [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            str(ROOT / "pyproject.toml"),
            "--strict",
            # The modules import each other relatively as a package, and as
            # top-level siblings when the tests load them; each spelling
            # carries ``type: ignore`` comments only the other one needs.
            "--no-warn-unused-ignores",
            # ``MemoryProvider`` is Hermes' class, absent when checking here.
            "--allow-subclassing-any",
            "--cache-dir",
            str(Path(tmp) / ".mypy_cache"),
            "-p",
            PACKAGE,
        ]
        result = subprocess.run(command, cwd=tmp, check=False)
        return result.returncode


if __name__ == "__main__":
    sys.exit(main())
