"""Tests for manifest state tracking, interruption recording, and locking."""

import time
from pathlib import Path
import pytest

from deploy.manifest import DeploymentManifest, LocalLock, LockError


def test_manifest_lifecycle(tmp_path):
    manifest = DeploymentManifest(
        project_name="app1",
        source=str(tmp_path / "src"),
        destination="/opt/app1",
        state_dir=tmp_path / "state",
    )

    # Initial state
    assert manifest.data["last_status"] == "NONE"

    # Start session
    manifest.start_session(["file1.txt", "file2.txt"])
    assert manifest.data["last_status"] == "IN_PROGRESS"
    assert manifest.get_pending_or_failed() == ["file1.txt", "file2.txt"]

    # Record single file success
    manifest.record_file_success("file1.txt", 100, 123456.0, "hash123")
    assert manifest.get_pending_or_failed() == ["file2.txt"]
    assert manifest.get_known_hash("file1.txt") == "hash123"

    # Record file failure
    manifest.record_file_failure("file2.txt")
    assert "file2.txt" in manifest.get_pending_or_failed()

    # Finish with failure
    manifest.finish_session(success=False)
    assert manifest.data["last_status"] == "FAILED"

    # Reload from disk
    reloaded = DeploymentManifest(
        project_name="app1",
        source=str(tmp_path / "src"),
        destination="/opt/app1",
        state_dir=tmp_path / "state",
    )
    assert reloaded.data["last_status"] == "FAILED"
    assert reloaded.get_known_hash("file1.txt") == "hash123"


def test_local_lock(tmp_path):
    lock_dir = tmp_path / "locks"
    lock1 = LocalLock("project_a", lock_dir=lock_dir)
    lock2 = LocalLock("project_a", lock_dir=lock_dir)

    lock1.acquire()

    # Attempting to acquire lock2 should fail with LockError
    with pytest.raises(LockError):
        lock2.acquire(timeout_seconds=1)

    # Releasing lock1 allows lock2
    lock1.release()
    lock2.acquire()
    lock2.release()

