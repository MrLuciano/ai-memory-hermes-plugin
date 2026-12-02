from __future__ import annotations

import argparse
import json
import shutil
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
    """Create a zip archive that mimics the GitHub source tarball layout."""
    import zipfile

    prefix = "ai-memory-hermes-plugin-main/plugins/memory/ai-memory"
    with zipfile.ZipFile(dest, "w") as zf:
        for file in plugin_dir.rglob("*"):
            if file.is_file():
                arc_name = f"{prefix}/{file.relative_to(plugin_dir)}"
                zf.write(file, arc_name)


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
        shutil.copy(str(tarball), dest)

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
        shutil.copy(str(tarball), dest)

    with patch("cli.urllib.request.urlretrieve", side_effect=fake_urlretrieve):
        args = argparse.Namespace(hermes_home=str(hermes_home))
        cmd_update(args)

    config_file = hermes_home / "ai-memory.json"
    assert config_file.exists()
    config = json.loads(config_file.read_text())
    assert config["server_url"] == "http://127.0.0.1:49374"
    assert config["search_scope"] == "global"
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
        shutil.copy(str(tarball), dest)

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
