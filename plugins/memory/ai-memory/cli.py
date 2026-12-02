from __future__ import annotations

import argparse
import datetime
import hashlib
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

# See __init__.py: relative import when loaded as a package, absolute sibling
# names when loaded standalone. This module is named `cli`, which is exactly
# the name Hermes' own top-level `cli` module uses, so it must never land on
# sys.path as a bare `cli` import.
try:
    from .client import AiMemoryClient
    from .config import _secret_keys, load_config, resolve_scope, save_config
except ImportError:  # pragma: no cover - exercised by the standalone path
    from client import AiMemoryClient  # type: ignore[no-redef]
    from config import (  # type: ignore[no-redef]
        _secret_keys,
        load_config,
        resolve_scope,
        save_config,
    )

PLUGIN_DIR = Path(__file__).resolve().parent
# Updates come from a GitHub release, verified against its SHA256SUMS, not
# from the main branch. The release workflow publishes both assets.
REPO_RELEASES = "https://github.com/MrLuciano/ai-memory-hermes-plugin/releases"
RELEASE_ZIP = "ai-memory-hermes-plugin.zip"


def _hermes_home(args: argparse.Namespace) -> str:
    """Hermes home for this invocation.

    The host's argparse tree does not set ``hermes_home`` on the namespace (the
    bundled plugins call ``get_hermes_home()`` instead), so the subcommands used
    to fail with an AttributeError; a namespace that does carry one — a caller
    or a test passing it explicitly — still wins.
    """
    explicit = getattr(args, "hermes_home", "")
    if explicit:
        return str(explicit)
    try:
        from hermes_constants import get_hermes_home

        return str(get_hermes_home())
    except ImportError:
        return os.environ.get("HERMES_HOME", os.path.expanduser("~/.hermes"))


def register_cli(parser: argparse.ArgumentParser) -> None:
    """Build the ``hermes ai-memory`` argparse tree.

    Hermes passes THIS plugin's own ``ArgumentParser`` - not a
    ``_SubParsersAction`` - so the subcommands live under a subparser group
    created here:

        hermes_cli/main.py::_attach_plugin_cli_command
            plugin_parser = subparsers.add_parser(cmd_info["name"], ...)
            cmd_info["setup_fn"](plugin_parser)

    Upstream documents the same shape in
    ``website/docs/developer-guide/memory-provider-plugin.md``. Each
    subcommand sets its own ``func``, which Hermes dispatches as
    ``args.func(args)``.
    """
    subparsers = parser.add_subparsers(dest="ai_memory_command")

    p = subparsers.add_parser("status", help="Show ai-memory server connection status")
    p.set_defaults(func=cmd_status)

    p = subparsers.add_parser("config", help="Show ai-memory plugin configuration")
    p.set_defaults(func=cmd_config)

    p = subparsers.add_parser("config-set", help="Set a config value (secrets are env-only)")
    p.add_argument("key", help="Config key to set")
    p.add_argument("value", help="Value to set")
    p.set_defaults(func=cmd_config_set)

    p = subparsers.add_parser("link", help="Link plugin into Hermes plugin directory")
    p.set_defaults(func=cmd_link)

    p = subparsers.add_parser(
        "update", help="Update the ai-memory plugin from a verified GitHub release"
    )
    p.add_argument(
        "--ref",
        default=None,
        help="Release tag to install (default: AI_MEMORY_PLUGIN_REF, else the latest)",
    )
    p.add_argument(
        "--insecure-skip-verify",
        action="store_true",
        help="Allow a REPO_TARBALL_URL override without REPO_SHA256",
    )
    p.set_defaults(func=cmd_update)


def cmd_status(args: argparse.Namespace) -> None:
    config = load_config(_hermes_home(args))
    client = AiMemoryClient(config)
    try:
        result = client.status()
        # /admin/status nests the lifetime counters under `counts`.
        counts = result.get("counts", {})
        print("ai-memory server: reachable")
        print(f"  Version:      {result.get('version', '?')}")
        print(f"  Pages:        {counts.get('pages_latest', '?')}")
        print(f"  Sessions:     {counts.get('sessions', '?')}")
        print(f"  Observations: {counts.get('observations', '?')}")
    except Exception as e:
        print(f"ai-memory server: unreachable ({e})")
    _print_marker_mismatch(os.getcwd())


def _print_marker_mismatch(cwd: str) -> None:
    """Flag a ``.ai-memory.toml`` naming a project unrelated to the remote."""
    scope = resolve_scope(cwd)
    if not scope.get("marker_mismatch"):
        return
    print("")
    print(f"  WARNING:     .ai-memory.toml names project {scope.get('project')!r},")
    print(f"               but this checkout's remote derives {scope.get('remote_project')!r}.")
    print("               If you did not write that marker, check it before trusting")
    print("               recall and writes in this directory.")


def cmd_config(args: argparse.Namespace) -> None:
    config = load_config(_hermes_home(args))
    secrets = _secret_keys()
    print("ai-memory configuration:")
    print(f"  server_url: {config.server_url}")
    for key, env_var in secrets.items():
        value = getattr(config, key, "")
        if os.environ.get(env_var):
            status = f"(set via env: {env_var})"
        elif value:
            status = "(set — migrate to env var)"
        else:
            status = "(not set)"
        print(f"  {key}: {status}")
    print(f"  workspace:  {config.workspace}")
    print(f"  project:    {config.project}")
    print(f"  search_scope: {config.search_scope}")
    print(f"  mirror_native_memory: {config.mirror_native_memory}")
    if config.search_scope == "global":
        print("")
        print("  NOTE: search_scope is 'global', so recall searches EVERY project on")
        print("  the server — including any other client's or team's material.")
        print("  Set 'project' to restrict recall to this project:")
        print("    hermes ai-memory config-set search_scope project")


def cmd_config_set(args: argparse.Namespace) -> None:
    secrets = _secret_keys()
    key = args.key
    value = args.value

    if key in secrets:
        env_var = secrets[key]
        # The value is not echoed: terminal scrollback and CI logs keep it.
        del value
        print(f"NOT WRITTEN TO DISK: {key} is a secret — use an environment variable:")
        print(f"  export {env_var}='<your {key}>'")
        print("Add it to your shell profile or systemd environment for persistence.")
        return

    hermes_home = _hermes_home(args)
    skipped = save_config({key: value}, hermes_home)
    if skipped:
        for s in skipped:
            print(f"  skipped: {s} (use env var)")
    print(f"  saved: {key} -> {Path(hermes_home) / 'ai-memory.json'}")


def cmd_link(args: argparse.Namespace) -> None:
    target_dir = Path(_hermes_home(args)) / "plugins" / "ai-memory"
    target_dir.parent.mkdir(parents=True, exist_ok=True)

    if target_dir.exists():
        if os.path.islink(str(target_dir)):
            print(f"Already linked: {target_dir} -> {PLUGIN_DIR}")
        else:
            print(f"Target exists but is not a symlink: {target_dir}")
        return

    try:
        os.symlink(str(PLUGIN_DIR), str(target_dir), target_is_directory=True)
        print(f"Linked: {target_dir} -> {PLUGIN_DIR}")
    except FileExistsError:
        print(f"Already linked: {target_dir}")
    except OSError as e:
        print(f"Failed to link: {e}")


def cmd_update(args: argparse.Namespace) -> None:
    hermes_home = Path(_hermes_home(args))
    plugin_dir = hermes_home / "plugins" / "ai-memory"
    config_file = hermes_home / "ai-memory.json"
    backup_root = hermes_home / ".ai-memory-backups"
    wrong_plugin_dir = hermes_home / "plugins" / "memory" / "ai-memory"

    print("==> ai-memory Hermes plugin updater")
    print("")

    if not plugin_dir.exists():
        print(f"ERROR: plugin not installed at {plugin_dir}")
        print("Run the install script first.")
        return

    if plugin_dir.is_dir() and not (plugin_dir / "__init__.py").exists():
        print(f"WARNING:     {plugin_dir} exists but is empty; continuing update.")

    if wrong_plugin_dir.exists():
        print("")
        print(f"  WARNING:     found {wrong_plugin_dir}")
        print(f"               User-installed memory providers belong in {plugin_dir},")
        print("               not in plugins/memory/. Remove the nested path.")

    update_from_local = os.environ.get("UPDATE_FROM_LOCAL", "false").lower() == "true"

    # Resolve source. The CLI update defaults to GitHub; UPDATE_FROM_LOCAL=true
    # is only safe for non-symlink installs (otherwise PLUGIN_DIR points to the
    # local repo itself and we would copy it onto itself).
    tmp_dir: Path | None = None
    try:
        if update_from_local and not _is_symlink_or_junction(plugin_dir):
            plugin_src = PLUGIN_DIR
            print(f"  Source:      {plugin_src} (local repo)")
        else:
            if update_from_local and _is_symlink_or_junction(plugin_dir):
                print(
                    "  NOTE:        UPDATE_FROM_LOCAL=true ignored for "
                    "symlink/junction install; using GitHub"
                )
            tmp_dir = Path(tempfile.mkdtemp())
            downloaded = _download_plugin_source(
                tmp_dir,
                ref=getattr(args, "ref", None)
                or os.environ.get("AI_MEMORY_PLUGIN_REF", "")
                or "latest",
                insecure=bool(getattr(args, "insecure_skip_verify", False)),
            )
            if downloaded is None:
                return
            plugin_src = downloaded
        backup_dir = _install_update(plugin_src, plugin_dir, config_file, backup_root)
    finally:
        # The download is removed on every path out, a failed one included.
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            print("  Cleanup:     removed temporary download")

    # List backups
    print("")
    print("  Backups:")
    if backup_root.exists():
        backups = sorted(backup_root.glob("ai-memory.bak.*"))
        for backup in backups:
            print(f"    - {backup}")

    # Verify update
    if not (plugin_dir / "__init__.py").exists():
        print("")
        print(f"ERROR: update verification failed — {plugin_dir}/__init__.py is missing.")
        print(f"             Restore from backup: {backup_dir}")
        return

    print("")
    print("==> Done. Restart Hermes for the update to take effect.")


def _release_url(ref: str, name: str) -> str:
    """URL of release asset *name*: the latest release, or tag *ref*."""
    if ref == "latest":
        return f"{REPO_RELEASES}/latest/download/{name}"
    return f"{REPO_RELEASES}/download/{ref}/{name}"


def _checksum_for(sums: str, name: str) -> str:
    """The sha256 ``SHA256SUMS`` lists for *name* (``sha256sum`` format), or ``""``."""
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0].lower()
    return ""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_plugin_source(
    tmp_dir: Path, *, ref: str = "latest", insecure: bool = False
) -> Path | None:
    """Download, verify and unpack the plugin into *tmp_dir*; ``None`` on failure.

    The archive is a GitHub release asset checked against the release's
    ``SHA256SUMS`` before it is unpacked. ``REPO_TARBALL_URL`` may point
    elsewhere, but only over https and with ``REPO_SHA256`` (or *insecure*).
    The checksum proves the download is what the release published; it
    cannot protect against a compromised repository account.
    """
    override = os.environ.get("REPO_TARBALL_URL", "").strip()
    if override:
        if not override.lower().startswith("https://"):
            print("ERROR: REPO_TARBALL_URL must be an https:// URL.")
            return None
        url = override
        expected = os.environ.get("REPO_SHA256", "").strip().lower()
        if not expected and not insecure:
            print("ERROR: REPO_TARBALL_URL needs REPO_SHA256=<sha256 of the archive>,")
            print("       or --insecure-skip-verify to install it unchecked.")
            return None
    else:
        url = _release_url(ref, RELEASE_ZIP)
        sums_file = tmp_dir / "SHA256SUMS"
        try:
            urllib.request.urlretrieve(_release_url(ref, "SHA256SUMS"), sums_file)
            expected = _checksum_for(
                sums_file.read_text(encoding="utf-8", errors="replace"), RELEASE_ZIP
            )
        except Exception as e:
            print(f"ERROR: failed to download update: could not fetch SHA256SUMS ({e})")
            return None
        if not expected:
            print(f"ERROR: SHA256SUMS lists no checksum for {RELEASE_ZIP}.")
            return None

    archive = tmp_dir / "plugin.zip"
    print(f"  Source:      {url} (downloading...)")
    try:
        urllib.request.urlretrieve(url, archive)
    except Exception as e:
        print(f"ERROR: failed to download update: {e}")
        return None
    if expected:
        actual = _sha256_file(archive)
        if actual != expected:
            print(f"ERROR: checksum mismatch for {url}")
            print(f"       expected {expected}")
            print(f"       got      {actual}")
            return None
        print(f"  Verified:    sha256 {actual}")
    else:
        print("  WARNING:     installing an UNVERIFIED archive (--insecure-skip-verify).")

    extract_dir = tmp_dir / "src"
    try:
        with zipfile.ZipFile(archive, "r") as zf:
            zf.extractall(extract_dir)
    except (zipfile.BadZipFile, OSError) as e:
        print(f"ERROR: the downloaded update is not a valid zip archive: {e}")
        return None
    # The archive holds one top-level folder (``ai-memory-hermes-plugin/`` for
    # a release asset, ``<repo>-<ref>/`` for a GitHub source archive).
    roots = [p for p in extract_dir.iterdir() if p.is_dir()] if extract_dir.is_dir() else []
    root = roots[0] if len(roots) == 1 else extract_dir
    plugin_src = root / "plugins" / "memory" / "ai-memory"
    if not (plugin_src / "__init__.py").exists():
        print(f"ERROR: downloaded plugin source not found at {plugin_src}")
        return None
    return plugin_src


def _install_update(
    plugin_src: Path, plugin_dir: Path, config_file: Path, backup_root: Path
) -> Path:
    """Back up the current install, copy *plugin_src* over it, keep the config.

    Returns the backup directory.
    """
    print(f"  Target:      {plugin_dir}")

    # Backup current install outside plugins/ so Hermes does not discover it
    backup_root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    backup_dir = backup_root / f"ai-memory.bak.{timestamp}"
    shutil.copytree(plugin_dir, backup_dir)
    print(f"  Backup:      {backup_dir}")

    # Remove old install
    if _is_symlink_or_junction(plugin_dir):
        plugin_dir.unlink()
    else:
        shutil.rmtree(plugin_dir)

    # Install updated files
    shutil.copytree(plugin_src, plugin_dir)
    print("  Updated:     copy (from downloaded source)")

    # Preserve config — strip any secrets from old backup
    backup_config = backup_dir / "ai-memory.json"
    if backup_config.exists() and not config_file.exists():
        try:
            import json as _json

            old_cfg = _json.loads(backup_config.read_text())
            for secret_key in _secret_keys():
                old_cfg.pop(secret_key, None)
            config_file.parent.mkdir(parents=True, exist_ok=True)
            config_file.write_text(_json.dumps(old_cfg, indent=2))
            print("  Config:      restored from backup (secrets stripped)")
        except Exception:
            shutil.copy2(backup_config, config_file)
            print("  Config:      restored from backup")
    elif config_file.exists():
        print(f"  Config:      {config_file} (preserved)")
    else:
        default_config = {
            "server_url": "http://127.0.0.1:49374",
            "search_scope": "project",
        }
        config_body = ",\n".join(f'  "{k}": "{v}"' for k, v in default_config.items())
        config_file.write_text("{\n" + config_body + "\n}\n")
        print(f"  Config:      {config_file} (created)")
    return backup_dir


def _is_symlink_or_junction(path: Path) -> bool:
    """Return True if path is a symlink or Windows junction."""
    if path.is_symlink():
        return True
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        return attrs != -1 and bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except Exception:
        return False
