from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


def _subcommand_group(parser: argparse.ArgumentParser) -> dict[str, object]:
    """The subparser group register_cli created on the parser."""
    for action in parser._actions:
        choices = getattr(action, "choices", None)
        if choices:
            return dict(choices)
    raise AssertionError("register_cli created no subcommand group")


def test_register_cli_creates_subcommands() -> None:
    """The tree must build on the object Hermes actually passes.

    Hermes passes the plugin's own ArgumentParser
    (hermes_cli/main.py::_attach_plugin_cli_command), NOT a
    _SubParsersAction. The previous test passed a _SubParsersAction - the
    shape the plugin assumed rather than the one it receives - so it
    validated the assumption against itself and the CLI was never reachable.
    """
    from cli import register_cli

    parser = argparse.ArgumentParser(prog="hermes ai-memory")
    register_cli(parser)
    choices = _subcommand_group(parser)
    assert "status" in choices
    assert "config" in choices
    assert "config-set" in choices
    assert "link" in choices


def test_register_cli_matches_the_hermes_call_shape() -> None:
    """Reproduce Hermes' call exactly: an ArgumentParser, then dispatch."""
    from cli import register_cli

    parser = argparse.ArgumentParser(prog="hermes ai-memory")
    # This raised AttributeError: 'ArgumentParser' object has no attribute
    # 'add_parser' before the fix.
    register_cli(parser)

    # Hermes dispatches as args.func(args) (hermes_cli/main.py).
    args = parser.parse_args(["status"])
    assert callable(args.func)
    assert args.ai_memory_command == "status"


def test_cmd_status_reachable(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    from cli import cmd_status

    mock_client = MagicMock()
    mock_client.status.return_value = {"ok": True, "pages": 10, "sessions": 5}

    with patch("cli.AiMemoryClient", return_value=mock_client):
        args = argparse.Namespace(hermes_home=str(tmp_path))
        cmd_status(args)

    captured = capsys.readouterr()
    assert "reachable" in captured.out or "10 pages" in captured.out or "5 sessions" in captured.out


def test_cmd_status_unreachable(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    from cli import cmd_status

    mock_client = MagicMock()
    mock_client.status.side_effect = ConnectionError("Server refused connection")

    with patch("cli.AiMemoryClient", return_value=mock_client):
        args = argparse.Namespace(hermes_home=str(tmp_path))
        cmd_status(args)

    captured = capsys.readouterr()
    assert "unreachable" in captured.out.lower() or "error" in captured.out.lower()


def test_cmd_config_shows_values(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_config

    monkeypatch.delenv("AI_MEMORY_SERVER_URL", raising=False)
    monkeypatch.delenv("AI_MEMORY_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("AI_MEMORY_API_KEY", raising=False)
    config_dir = tmp_path / ".hermes"
    config_dir.mkdir(parents=True)
    config_file = config_dir / "ai-memory.json"
    config_file.write_text(
        json.dumps({"server_url": "http://custom:49374", "project": "custom-project"})
    )

    args = argparse.Namespace(hermes_home=str(config_dir))
    cmd_config(args)

    captured = capsys.readouterr()
    assert "http://custom:49374" in captured.out
    assert "custom-project" in captured.out
    assert "(not set)" in captured.out


def test_cmd_config_shows_env_source(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_config

    monkeypatch.setenv("AI_MEMORY_AUTH_TOKEN", "env-token-123")
    monkeypatch.delenv("AI_MEMORY_API_KEY", raising=False)
    config_dir = tmp_path / ".hermes"
    config_dir.mkdir(parents=True)
    (config_dir / "ai-memory.json").write_text(json.dumps({"server_url": "http://x:1"}))

    args = argparse.Namespace(hermes_home=str(config_dir))
    cmd_config(args)

    captured = capsys.readouterr()
    assert "set via env: AI_MEMORY_AUTH_TOKEN" in captured.out


def test_cmd_config_set_rejects_secrets(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    from cli import cmd_config_set

    args = argparse.Namespace(hermes_home=str(tmp_path), key="auth_token", value="secret123")
    cmd_config_set(args)

    captured = capsys.readouterr()
    assert "NOT WRITTEN TO DISK" in captured.out
    assert "AI_MEMORY_AUTH_TOKEN" in captured.out
    # The token itself is never echoed: scrollback and CI logs keep it.
    assert "secret123" not in captured.out
    # Ensure nothing was written to disk
    assert not (tmp_path / "ai-memory.json").exists()


def test_cmd_config_set_allows_non_secrets(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from cli import cmd_config_set

    args = argparse.Namespace(hermes_home=str(tmp_path), key="workspace", value="my-ws")
    cmd_config_set(args)

    captured = capsys.readouterr()
    assert "saved" in captured.out
    data = json.loads((tmp_path / "ai-memory.json").read_text())
    assert data["workspace"] == "my-ws"


def test_cmd_config_set_rejects_api_key(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    from cli import cmd_config_set

    args = argparse.Namespace(hermes_home=str(tmp_path), key="api_key", value="key-abc")
    cmd_config_set(args)

    captured = capsys.readouterr()
    assert "NOT WRITTEN TO DISK" in captured.out
    assert "AI_MEMORY_API_KEY" in captured.out


def test_cmd_config_missing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_config

    monkeypatch.delenv("AI_MEMORY_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("AI_MEMORY_API_KEY", raising=False)
    args = argparse.Namespace(hermes_home=str(tmp_path / ".hermes"))
    cmd_config(args)

    captured = capsys.readouterr()
    assert captured.out
    assert "(not set)" in captured.out


def test_cmd_link_creates_symlink(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    from cli import cmd_link

    plugin_dir = tmp_path / "plugins" / "memory" / "ai-memory"
    plugin_dir.mkdir(parents=True)

    hermes_plugins = tmp_path / "hermes" / "plugins"
    hermes_plugins.mkdir(parents=True)

    with (
        patch("cli.PLUGIN_DIR", str(plugin_dir)),
        patch("cli.os.path.islink", return_value=False),
        patch("cli.os.symlink") as mock_symlink,
    ):
        args = argparse.Namespace(hermes_home=str(hermes_plugins.parent))
        cmd_link(args)

    mock_symlink.assert_called_once()
    captured = capsys.readouterr()
    assert "linked" in captured.out.lower()


def test_cmd_link_already_linked(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    from cli import cmd_link

    plugin_dir = tmp_path / "plugins" / "memory" / "ai-memory"
    plugin_dir.mkdir(parents=True)

    hermes_plugins = tmp_path / "hermes" / "plugins"
    hermes_plugins.mkdir(parents=True)

    with (
        patch("cli.PLUGIN_DIR", str(plugin_dir)),
        patch("cli.os.path.islink", return_value=False),
        patch("cli.os.symlink", side_effect=FileExistsError),
    ):
        args = argparse.Namespace(hermes_home=str(hermes_plugins.parent))
        cmd_link(args)

    captured = capsys.readouterr()
    assert "already" in captured.out.lower()


def _build_fake_tarball(dest: Path, plugin_dir: Path) -> None:
    """Create a zip archive with the release asset's layout."""
    import zipfile

    prefix = "ai-memory-hermes-plugin/plugins/memory/ai-memory"
    with zipfile.ZipFile(dest, "w") as zf:
        for file in plugin_dir.rglob("*"):
            if file.is_file():
                arc_name = f"{prefix}/{file.relative_to(plugin_dir)}"
                zf.write(file, arc_name)


def _serve_release(archive: Path, url: str, dest: str) -> None:
    """Answer a release download: SHA256SUMS for the archive, or the archive."""
    import hashlib

    if url.endswith("/SHA256SUMS"):
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        Path(dest).write_text(f"{digest}  ai-memory-hermes-plugin.zip\n")
    else:
        shutil.copy(str(archive), dest)


def test_cmd_update_registers_update_subcommand() -> None:
    from cli import register_cli

    parser = argparse.ArgumentParser(prog="hermes ai-memory")
    register_cli(parser)
    assert "update" in _subcommand_group(parser)


def test_cmd_update_not_installed(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    from cli import cmd_update

    args = argparse.Namespace(hermes_home=str(tmp_path / ".hermes"))
    cmd_update(args)

    captured = capsys.readouterr()
    assert "not installed" in captured.out


def test_cmd_update_from_github_preserves_config(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    plugin_dir = hermes_home / "plugins" / "ai-memory"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "__init__.py").write_text("# old")
    config_file = hermes_home / "ai-memory.json"
    config_file.write_text(json.dumps({"server_url": "http://custom:49374"}))

    # Source files to "download"
    source_plugin = tmp_path / "source" / "ai-memory"
    source_plugin.mkdir(parents=True)
    (source_plugin / "__init__.py").write_text("# new")
    (source_plugin / "provider.py").write_text("# new provider")
    tarball = tmp_path / "repo.zip"
    _build_fake_tarball(tarball, source_plugin)

    def fake_urlretrieve(url: str, dest: str) -> None:
        _serve_release(tarball, url, dest)

    with patch("cli.urllib.request.urlretrieve", side_effect=fake_urlretrieve):
        args = argparse.Namespace(hermes_home=str(hermes_home))
        cmd_update(args)

    captured = capsys.readouterr()
    assert "Done" in captured.out
    assert "Restart Hermes" in captured.out
    assert (plugin_dir / "__init__.py").read_text() == "# new"
    assert json.loads(config_file.read_text())["server_url"] == "http://custom:49374"
    backups = list((hermes_home / ".ai-memory-backups").glob("ai-memory.bak.*"))
    assert len(backups) == 1


def test_cmd_update_creates_default_config(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    plugin_dir = hermes_home / "plugins" / "ai-memory"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "__init__.py").write_text("# old")

    source_plugin = tmp_path / "source" / "ai-memory"
    source_plugin.mkdir(parents=True)
    (source_plugin / "__init__.py").write_text("# new")
    tarball = tmp_path / "repo.zip"
    _build_fake_tarball(tarball, source_plugin)

    def fake_urlretrieve(url: str, dest: str) -> None:
        _serve_release(tarball, url, dest)

    with patch("cli.urllib.request.urlretrieve", side_effect=fake_urlretrieve):
        args = argparse.Namespace(hermes_home=str(hermes_home))
        cmd_update(args)

    config_file = hermes_home / "ai-memory.json"
    assert config_file.exists()
    config = json.loads(config_file.read_text())
    assert config["server_url"] == "http://127.0.0.1:49374"
    # The same default the install scripts write.
    assert config["search_scope"] == "project"
    assert "workspace" not in config
    assert "project" not in config


def test_cmd_update_lists_multiple_backups(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    plugin_dir = hermes_home / "plugins" / "ai-memory"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "__init__.py").write_text("# old")

    # Pre-seed an older backup
    old_backup = hermes_home / ".ai-memory-backups" / "ai-memory.bak.20250101000000"
    old_backup.mkdir(parents=True)

    source_plugin = tmp_path / "source" / "ai-memory"
    source_plugin.mkdir(parents=True)
    (source_plugin / "__init__.py").write_text("# new")
    tarball = tmp_path / "repo.zip"
    _build_fake_tarball(tarball, source_plugin)

    def fake_urlretrieve(url: str, dest: str) -> None:
        _serve_release(tarball, url, dest)

    with patch("cli.urllib.request.urlretrieve", side_effect=fake_urlretrieve):
        args = argparse.Namespace(hermes_home=str(hermes_home))
        cmd_update(args)

    captured = capsys.readouterr()
    assert captured.out.count("ai-memory.bak.") >= 2
    assert old_backup.name in captured.out


def test_cmd_status_without_hermes_home_attribute(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host's parser sets no `hermes_home`, which used to raise AttributeError.

    `hermes ai-memory status` builds a bare namespace, so the subcommand has to
    resolve the home itself — and read the counters where /admin/status nests
    them.
    """
    from cli import cmd_status

    mock_client = MagicMock()
    mock_client.status.return_value = {
        "version": "2.4.1",
        "counts": {"pages_latest": 12, "sessions": 7, "observations": 40},
    }
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))

    with patch("cli.AiMemoryClient", return_value=mock_client):
        cmd_status(argparse.Namespace())

    captured = capsys.readouterr()
    assert "reachable" in captured.out
    assert "12" in captured.out
    assert "7" in captured.out
    assert "2.4.1" in captured.out


def test_cmd_config_without_hermes_home_attribute(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_config

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    cmd_config(argparse.Namespace())
    assert "server_url" in capsys.readouterr().out


# --- Error paths and branches the happy-path tests above do not reach ---


def _installed(hermes_home: Path) -> Path:
    plugin_dir = hermes_home / "plugins" / "ai-memory"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "__init__.py").write_text("# old")
    return plugin_dir


def _serve_tarball(tmp_path: Path, files: dict[str, str]) -> Callable[[str, str], None]:
    """A urlretrieve stand-in that copies a locally built source zip."""
    source_plugin = tmp_path / "source" / "ai-memory"
    source_plugin.mkdir(parents=True)
    for name, text in files.items():
        (source_plugin / name).write_text(text)
    tarball = tmp_path / "repo.zip"
    _build_fake_tarball(tarball, source_plugin)

    def fake_urlretrieve(url: str, dest: str) -> None:
        _serve_release(tarball, url, dest)

    return fake_urlretrieve


def test_cmd_config_set_reports_skipped_keys(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """save_config refuses some keys; the command must say which, not stay silent."""
    from cli import cmd_config_set

    with patch("cli.save_config", return_value=["auth_token"]):
        cmd_config_set(argparse.Namespace(hermes_home=str(tmp_path), key="workspace", value="w"))

    out = capsys.readouterr().out
    assert "skipped: auth_token" in out
    assert "saved: workspace" in out


def test_cmd_config_global_scope_prints_the_privacy_note(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from cli import cmd_config

    (tmp_path / "ai-memory.json").write_text(json.dumps({"search_scope": "global"}))
    cmd_config(argparse.Namespace(hermes_home=str(tmp_path)))
    assert "searches EVERY project" in capsys.readouterr().out


def test_cmd_config_flags_a_secret_stored_on_disk(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A token read from the JSON file (not the env) is reported as needing migration."""
    from cli import cmd_config
    from config import AiMemoryConfig

    with patch("cli.load_config", return_value=AiMemoryConfig(auth_token="on-disk")):
        cmd_config(argparse.Namespace(hermes_home=str(tmp_path)))
    out = capsys.readouterr().out
    assert "migrate to env var" in out
    assert "on-disk" not in out


def test_cmd_link_refuses_a_target_that_is_not_a_symlink(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from cli import cmd_link

    (tmp_path / "plugins" / "ai-memory").mkdir(parents=True)
    cmd_link(argparse.Namespace(hermes_home=str(tmp_path)))
    assert "not a symlink" in capsys.readouterr().out


def test_cmd_link_reports_an_existing_symlink(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from cli import cmd_link

    (tmp_path / "plugins").mkdir()
    with (
        patch.object(Path, "exists", return_value=True),
        patch("cli.os.path.islink", return_value=True),
    ):
        cmd_link(argparse.Namespace(hermes_home=str(tmp_path)))
    assert "Already linked" in capsys.readouterr().out


def test_cmd_link_reports_an_os_error(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """Windows without developer mode refuses symlinks; say so instead of raising."""
    from cli import cmd_link

    with patch("cli.os.symlink", side_effect=OSError("privilege not held")):
        cmd_link(argparse.Namespace(hermes_home=str(tmp_path)))
    assert "Failed to link: privilege not held" in capsys.readouterr().out


def test_cmd_update_reports_a_failed_download(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    plugin_dir = _installed(hermes_home)

    with patch("cli.urllib.request.urlretrieve", side_effect=OSError("offline")):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))

    out = capsys.readouterr().out
    assert "failed to download update" in out
    assert "offline" in out
    # Nothing was touched: the install and its contents are as they were.
    assert (plugin_dir / "__init__.py").read_text() == "# old"
    assert not (hermes_home / ".ai-memory-backups").exists()


def test_cmd_update_refuses_an_archive_without_the_plugin(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    plugin_dir = _installed(hermes_home)
    fetch = _serve_tarball(tmp_path, {"README.md": "no package here"})

    with patch("cli.urllib.request.urlretrieve", side_effect=fetch):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))

    assert "downloaded plugin source not found" in capsys.readouterr().out
    assert (plugin_dir / "__init__.py").read_text() == "# old"


def test_cmd_update_from_local_copies_the_repo_plugin(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UPDATE_FROM_LOCAL=true on a copy install uses the local repo, with no download."""
    from cli import cmd_update

    monkeypatch.setenv("UPDATE_FROM_LOCAL", "true")
    hermes_home = tmp_path / ".hermes"
    plugin_dir = _installed(hermes_home)
    local_src = tmp_path / "repo-plugin"
    local_src.mkdir()
    (local_src / "__init__.py").write_text("# local")

    with (
        patch("cli.PLUGIN_DIR", local_src),
        patch("cli.urllib.request.urlretrieve") as download,
    ):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))

    download.assert_not_called()
    out = capsys.readouterr().out
    assert "(local repo)" in out
    assert (plugin_dir / "__init__.py").read_text() == "# local"


def test_cmd_update_from_local_is_ignored_for_a_symlink_install(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A symlinked install points at the repo itself; copying it onto itself is refused."""
    from cli import cmd_update

    monkeypatch.setenv("UPDATE_FROM_LOCAL", "true")
    hermes_home = tmp_path / ".hermes"
    _installed(hermes_home)
    fetch = _serve_tarball(tmp_path, {"__init__.py": "# new"})

    with (
        # Report a symlink for the two source decisions only; the removal
        # then takes the ordinary directory path on this real directory.
        patch("cli._is_symlink_or_junction", side_effect=[True, True, False]),
        patch("cli.urllib.request.urlretrieve", side_effect=fetch),
    ):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))

    out = capsys.readouterr().out
    assert "UPDATE_FROM_LOCAL=true ignored" in out
    assert "Done" in out


def test_cmd_update_replaces_a_symlinked_install(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The link itself is removed, never the directory it points at."""
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    (hermes_home / "plugins").mkdir(parents=True)
    real = tmp_path / "checkout"
    real.mkdir()
    (real / "__init__.py").write_text("# checkout")
    plugin_dir = hermes_home / "plugins" / "ai-memory"
    try:
        plugin_dir.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not permitted on this filesystem")
    fetch = _serve_tarball(tmp_path, {"__init__.py": "# new"})

    with patch("cli.urllib.request.urlretrieve", side_effect=fetch):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))

    assert (real / "__init__.py").read_text() == "# checkout"
    assert not plugin_dir.is_symlink()
    assert (plugin_dir / "__init__.py").read_text() == "# new"


def test_cmd_update_warns_about_an_empty_and_a_misplaced_install(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    (hermes_home / "plugins" / "ai-memory").mkdir(parents=True)
    (hermes_home / "plugins" / "memory" / "ai-memory").mkdir(parents=True)
    fetch = _serve_tarball(tmp_path, {"__init__.py": "# new"})

    with patch("cli.urllib.request.urlretrieve", side_effect=fetch):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))

    out = capsys.readouterr().out
    assert "exists but is empty" in out
    assert "plugins/memory/ai-memory" in out.replace("\\", "/")


def test_cmd_update_restores_config_from_backup_without_secrets(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An old in-plugin config is carried over, minus anything secret."""
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    plugin_dir = _installed(hermes_home)
    (plugin_dir / "ai-memory.json").write_text(
        json.dumps({"server_url": "http://old:1", "auth_token": "SECRET"})
    )
    fetch = _serve_tarball(tmp_path, {"__init__.py": "# new"})

    with patch("cli.urllib.request.urlretrieve", side_effect=fetch):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))

    restored = json.loads((hermes_home / "ai-memory.json").read_text())
    assert restored == {"server_url": "http://old:1"}
    assert "secrets stripped" in capsys.readouterr().out


def test_cmd_update_copies_an_unparseable_backup_config_verbatim(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    plugin_dir = _installed(hermes_home)
    (plugin_dir / "ai-memory.json").write_text("{not json")
    fetch = _serve_tarball(tmp_path, {"__init__.py": "# new"})

    with patch("cli.urllib.request.urlretrieve", side_effect=fetch):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))

    assert (hermes_home / "ai-memory.json").read_text() == "{not json"
    assert "Config:      restored from backup\n" in capsys.readouterr().out


def test_cmd_update_reports_a_failed_verification(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the copied install has no __init__.py, point the user at the backup."""
    from cli import cmd_update

    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    hermes_home = tmp_path / ".hermes"
    _installed(hermes_home)
    fetch = _serve_tarball(tmp_path, {"__init__.py": "# new"})

    def copy_without_init(src: Path, dst: Path) -> None:
        Path(dst).mkdir(parents=True)

    real_copytree = shutil.copytree
    calls = {"n": 0}

    def copytree(src: Path, dst: Path, *args: object, **kwargs: object) -> object:
        calls["n"] += 1
        if calls["n"] == 2:  # 1 = backup, 2 = install
            copy_without_init(src, dst)
            return dst
        return real_copytree(src, dst)

    with (
        patch("cli.urllib.request.urlretrieve", side_effect=fetch),
        patch("cli.shutil.copytree", side_effect=copytree),
    ):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))

    out = capsys.readouterr().out
    assert "update verification failed" in out
    assert "Restore from backup" in out


def test_hermes_home_prefers_the_host_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside Hermes, get_hermes_home() is the source of truth, not $HERMES_HOME."""
    import types

    from cli import _hermes_home

    module = types.ModuleType("hermes_constants")
    module.get_hermes_home = lambda: tmp_path / "from-host"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "hermes_constants", module)
    assert _hermes_home(argparse.Namespace()) == str(tmp_path / "from-host")


def test_is_symlink_or_junction_is_false_for_a_plain_directory(tmp_path: Path) -> None:
    from cli import _is_symlink_or_junction

    assert _is_symlink_or_junction(tmp_path) is False


def test_is_symlink_or_junction_survives_a_failing_windows_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows the junction probe goes through ctypes; a failure means "no"."""
    import cli

    monkeypatch.setattr(cli.sys, "platform", "win32")
    # ctypes.windll does not exist off Windows, so the probe raises and is caught.
    assert cli._is_symlink_or_junction(tmp_path) is False


# --- Q8 (#30): update messages and cleanup ---


def test_cmd_update_names_the_missing_plugin_dir(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from cli import cmd_update

    cmd_update(argparse.Namespace(hermes_home=str(tmp_path)))
    out = capsys.readouterr().out
    assert str(tmp_path / "plugins" / "ai-memory") in out
    assert "{plugin_dir}" not in out


def test_cmd_update_names_the_plugin_dir_in_the_nested_warning(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from cli import cmd_update

    plugin_dir = tmp_path / "plugins" / "ai-memory"
    plugin_dir.mkdir(parents=True)
    (tmp_path / "plugins" / "memory" / "ai-memory").mkdir(parents=True)
    with patch("cli.urllib.request.urlretrieve", side_effect=OSError("offline")):
        cmd_update(argparse.Namespace(hermes_home=str(tmp_path)))
    out = capsys.readouterr().out
    assert "{plugin_dir}" not in out
    assert f"belong in {plugin_dir}" in out


def test_cmd_update_reports_a_bad_zip_and_cleans_up(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    plugin_dir = tmp_path / "plugins" / "ai-memory"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "__init__.py").write_text("# old")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr("cli.tempfile.mkdtemp", lambda: str(scratch))

    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")

    def fake_urlretrieve(url: str, dest: str) -> None:
        _serve_release(bad, url, dest)

    with patch("cli.urllib.request.urlretrieve", side_effect=fake_urlretrieve):
        cmd_update(argparse.Namespace(hermes_home=str(tmp_path)))
    out = capsys.readouterr().out
    assert "not a valid zip" in out
    assert not scratch.exists()
    assert (plugin_dir / "__init__.py").read_text() == "# old"


# --- S3 (#30): verified release downloads ---


def _release_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, list[str]]:
    monkeypatch.delenv("UPDATE_FROM_LOCAL", raising=False)
    monkeypatch.delenv("REPO_TARBALL_URL", raising=False)
    monkeypatch.delenv("AI_MEMORY_PLUGIN_REF", raising=False)
    hermes_home = tmp_path / ".hermes"
    _installed(hermes_home)
    source = tmp_path / "source" / "ai-memory"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("# new")
    archive = tmp_path / "release.zip"
    _build_fake_tarball(archive, source)
    return hermes_home, archive, []


def test_cmd_update_downloads_the_latest_release_and_verifies_it(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    hermes_home, archive, urls = _release_case(tmp_path, monkeypatch)

    def fetch(url: str, dest: str) -> None:
        urls.append(url)
        _serve_release(archive, url, dest)

    with patch("cli.urllib.request.urlretrieve", side_effect=fetch):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))
    out = capsys.readouterr().out
    assert "Verified:" in out
    assert urls == [
        "https://github.com/MrLuciano/ai-memory-hermes-plugin/releases/latest/download/SHA256SUMS",
        "https://github.com/MrLuciano/ai-memory-hermes-plugin/releases/latest/download/"
        "ai-memory-hermes-plugin.zip",
    ]
    assert (hermes_home / "plugins" / "ai-memory" / "__init__.py").read_text() == "# new"


def test_cmd_update_pins_a_release_tag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    hermes_home, archive, urls = _release_case(tmp_path, monkeypatch)

    def fetch(url: str, dest: str) -> None:
        urls.append(url)
        _serve_release(archive, url, dest)

    with patch("cli.urllib.request.urlretrieve", side_effect=fetch):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home), ref="v0.3.1"))
    assert all("/releases/download/v0.3.1/" in url for url in urls)


def test_cmd_update_refuses_a_checksum_mismatch(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cli import cmd_update

    hermes_home, archive, _ = _release_case(tmp_path, monkeypatch)
    tampered = tmp_path / "tampered.zip"
    tampered.write_bytes(archive.read_bytes() + b"x")

    def fetch(url: str, dest: str) -> None:
        if url.endswith("/SHA256SUMS"):
            _serve_release(archive, url, dest)  # the published checksum
        else:
            shutil.copy(str(tampered), dest)  # a different file arrives

    with patch("cli.urllib.request.urlretrieve", side_effect=fetch):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))
    assert "checksum mismatch" in capsys.readouterr().out
    assert (hermes_home / "plugins" / "ai-memory" / "__init__.py").read_text() == "# old"


@pytest.mark.parametrize("url", ["http://example.com/x.zip", "file:///tmp/x.zip"])
def test_cmd_update_refuses_a_non_https_override(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    url: str,
) -> None:
    from cli import cmd_update

    hermes_home, _, _ = _release_case(tmp_path, monkeypatch)
    monkeypatch.setenv("REPO_TARBALL_URL", url)
    with patch("cli.urllib.request.urlretrieve") as download:
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))
    assert "must be an https:// URL" in capsys.readouterr().out
    download.assert_not_called()


def test_cmd_update_override_needs_a_checksum(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    from cli import cmd_update

    hermes_home, archive, _ = _release_case(tmp_path, monkeypatch)
    monkeypatch.setenv("REPO_TARBALL_URL", "https://mirror.example/plugin.zip")
    with patch("cli.urllib.request.urlretrieve") as download:
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))
    assert "needs REPO_SHA256" in capsys.readouterr().out
    download.assert_not_called()

    monkeypatch.setenv("REPO_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    with patch(
        "cli.urllib.request.urlretrieve",
        side_effect=lambda url, dest: shutil.copy(str(archive), dest),
    ):
        cmd_update(argparse.Namespace(hermes_home=str(hermes_home)))
    assert "Verified:" in capsys.readouterr().out

