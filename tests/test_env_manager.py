"""Tests for secure production environment file deployment."""

from pathlib import Path
from unittest.mock import MagicMock
import pytest

from deploy.config import ProjectConfig, ServerConfig
from deploy.env_manager import EnvironmentManager, EnvManagerError
from deploy.ssh_client import SSHClient


def test_validate_local_env_missing(tmp_path):
    project = ProjectConfig(
        name="test",
        source=str(tmp_path),
        destination="/opt/test",
        production_env=".env-production",
    )
    ssh = MagicMock(spec=SSHClient)
    mgr = EnvironmentManager(ssh)

    with pytest.raises(EnvManagerError, match="not found in project source"):
        mgr.validate_local_env(project)


def test_validate_local_env_empty(tmp_path):
    env_file = tmp_path / ".env-production"
    env_file.write_text("", encoding="utf-8")

    project = ProjectConfig(
        name="test",
        source=str(tmp_path),
        destination="/opt/test",
        production_env=".env-production",
    )
    ssh = MagicMock(spec=SSHClient)
    mgr = EnvironmentManager(ssh)

    with pytest.raises(EnvManagerError, match="is empty"):
        mgr.validate_local_env(project)


def test_deploy_env_file_success(tmp_path, monkeypatch):
    env_file = tmp_path / ".env-production"
    env_file.write_text("DATABASE_URL=postgres://prod\nSECRET_KEY=secure123\n", encoding="utf-8")

    project = ProjectConfig(
        name="test",
        source=str(tmp_path),
        destination="/opt/test",
        production_env=".env-production",
        backup_env=True,
    )

    ssh = MagicMock(spec=SSHClient)
    ssh.config = ServerConfig(host="vps", username="deploy")
    ssh.get_ssh_options.return_value = ["-p", "22"]
    ssh.check_remote_path_exists.return_value = True
    ssh.run_command.return_value = (0, "", "")

    # Mock subprocess.run for stdin streaming
    mock_subproc = MagicMock()
    mock_subproc.returncode = 0
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: mock_subproc)

    mgr = EnvironmentManager(ssh)
    success, msg = mgr.deploy_env_file(project)

    assert success is True
    assert "Installed remote .env" in msg
    assert "0600" in msg
    assert ssh.ensure_remote_directory.called
    assert ssh.check_remote_path_exists.called


def test_deploy_env_file_multiple_targets(tmp_path, monkeypatch):
    env_file = tmp_path / ".env-production"
    env_file.write_text("PORT=3000\n", encoding="utf-8")

    project = ProjectConfig(
        name="web-app",
        source=str(tmp_path),
        destination="/data/apps/web-app",
        production_env=".env-production",
        env_targets=[".env", "frontend/.env"],
        backup_env=True,
    )

    ssh = MagicMock(spec=SSHClient)
    ssh.config = ServerConfig(host="vps", username="rocky")
    ssh.effective_host = "127.0.0.1"
    ssh.get_ssh_executable.return_value = "ssh"
    ssh.get_ssh_options.return_value = ["-p", "12345"]
    ssh.check_remote_path_exists.return_value = False
    ssh.run_command.return_value = (0, "", "")

    mock_subproc = MagicMock()
    mock_subproc.returncode = 0
    monkeypatch.setattr("deploy.env_manager.run_with_ssh_retry", lambda *args, **kwargs: mock_subproc)

    mgr = EnvironmentManager(ssh)
    success, msg = mgr.deploy_env_file(project)

    assert success is True
    assert ".env, frontend/.env" in msg
    ssh.ensure_remote_directory.assert_any_call("/data/apps/web-app")
    ssh.ensure_remote_directory.assert_any_call("/data/apps/web-app/frontend")

