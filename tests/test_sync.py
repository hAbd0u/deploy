"""Tests for sync engine orchestration, plan generation, and verification."""

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from deploy.config import DeploymentConfig, ProjectConfig, ServerConfig
from deploy.manifest import DeploymentManifest
from deploy.ssh_client import SSHClient
from deploy.sync_engine import SyncEngine


def test_plan_project(tmp_path, sample_project, sample_config):
    ssh = MagicMock(spec=SSHClient)
    state_dir = tmp_path / "plan_state"
    engine = SyncEngine(sample_config, ssh, state_dir=state_dir)
    project = sample_config.projects[0]

    plan = engine.plan_project(project)

    assert plan["project"] == "my-test-app"
    assert plan["total_scanned_files"] > 0
    assert len(plan["new_files"]) > 0
    assert plan["bytes_to_transfer"] > 0
    assert "Ready" in plan["env_status"]


def test_sync_project_mocked_rsync(sample_project, sample_config, monkeypatch):
    ssh = MagicMock(spec=SSHClient)
    ssh.config = sample_config.server
    ssh.get_rsync_ssh_option.return_value = "ssh -p 2222"
    ssh.ensure_remote_directory.return_value = None
    ssh.check_remote_path_exists.return_value = False
    ssh.run_command.return_value = (0, "", "")

    # Mock subprocess.run for rsync and env transfer
    mock_res = MagicMock()
    mock_res.returncode = 0
    mock_res.stdout = "sent 1,234 bytes  received 100 bytes\n"
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: mock_res)

    engine = SyncEngine(sample_config, ssh)
    project = sample_config.projects[0]

    result = engine.sync_project(project)

    assert result["status"] == "SUCCESS"
    assert result["synced_files_count"] > 0
    assert ssh.ensure_remote_directory.called


def test_verify_project(tmp_path, sample_project, sample_config):
    ssh = MagicMock(spec=SSHClient)
    ssh.config = sample_config.server

    state_dir = tmp_path / "test_state"
    engine = SyncEngine(sample_config, ssh, state_dir=state_dir)
    project = sample_config.projects[0]

    # Pre-populate manifest
    manifest = DeploymentManifest(project.name, str(sample_project), project.destination, state_dir=state_dir)
    manifest.record_file_success("src/app.py", 50, 1000.0, "fakehash123")
    manifest.finish_session(True)

    # Mock remote hash match
    ssh.get_remote_file_hash.return_value = "fakehash123"

    report = engine.verify_project(project)
    assert report["status"] == "VERIFIED"
    assert report["verified_count"] == 1
    assert len(report["mismatched"]) == 0


def test_idempotent_sync_and_plan(tmp_path, sample_project, sample_config, monkeypatch):
    """Verify that repeated deployments do not transfer unchanged files."""
    ssh = MagicMock(spec=SSHClient)
    ssh.config = sample_config.server
    ssh.get_rsync_ssh_option.return_value = "ssh -p 2222"
    ssh.ensure_remote_directory.return_value = None
    ssh.check_remote_path_exists.return_value = False
    ssh.run_command.return_value = (0, "", "")

    mock_res = MagicMock()
    mock_res.returncode = 0
    mock_res.stdout = "sent 100 bytes\n"
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: mock_res)

    state_dir = tmp_path / "idempotent_state"
    engine = SyncEngine(sample_config, ssh, state_dir=state_dir)
    project = sample_config.projects[0]

    # First sync
    res1 = engine.sync_project(project)
    assert res1["status"] == "SUCCESS"

    # Plan after sync: all files should now be unchanged
    plan_after = engine.plan_project(project)
    assert len(plan_after["new_files"]) == 0
    assert len(plan_after["modified_files"]) == 0
    assert len(plan_after["unchanged_files"]) == plan_after["total_scanned_files"]
    assert plan_after["bytes_to_transfer"] == 0


def test_paths_with_spaces_handling():
    """Verify paths containing spaces (like 'my workspace') are correctly converted."""
    from deploy.utils import to_posix_path
    win_path = r"C:\projects\my workspace\platform\web-app"
    posix = to_posix_path(win_path)
    assert posix == "/c/projects/my workspace/platform/web-app"
