"""Deployment state tracking, manifest management, and locking mechanism."""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from deploy.utils import sha256_file


class ManifestError(Exception):
    """Raised when manifest operations fail."""
    pass


class LockError(Exception):
    """Raised when a deployment lock cannot be acquired."""
    pass


class DeploymentManifest:
    """Represents the persisted synchronization state for a project."""

    def __init__(
        self,
        project_name: str,
        source: str,
        destination: str,
        state_dir: Optional[Path] = None,
    ):
        self.project_name = project_name
        self.source = source
        self.destination = destination
        self.state_dir = (state_dir or Path(".deploy/state")).resolve()
        self.state_file = self.state_dir / f"{project_name}.json"
        self.data: Dict[str, Any] = self._load()

    def _default_state(self) -> Dict[str, Any]:
        return {
            "project": self.project_name,
            "source": self.source,
            "destination": self.destination,
            "last_status": "NONE",
            "last_deployment_time": None,
            "files": {},  # rel_path -> {"size": int, "mtime": float, "sha256": str}
            "pending_files": [],
            "failed_files": [],
        }

    def _load(self) -> Dict[str, Any]:
        if self.state_file.is_file():
            try:
                with self.state_file.open("r", encoding="utf-8") as f:
                    content = json.load(f)
                    if isinstance(content, dict) and "files" in content:
                        return content
            except Exception:
                pass
        return self._default_state()

    def save(self) -> None:
        """Atomically persist manifest to disk."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        temp_file = self.state_file.with_suffix(".tmp")
        with temp_file.open("w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        temp_file.replace(self.state_file)

    def start_session(self, candidate_files: List[str]) -> None:
        """Mark a new deployment session as in-progress."""
        self.data["last_status"] = "IN_PROGRESS"
        self.data["pending_files"] = candidate_files
        self.data["failed_files"] = []
        self.save()

    def record_file_success(self, rel_path: str, size: int, mtime: float, sha256_hash: str) -> None:
        """Record successful transfer of an individual file."""
        self.data["files"][rel_path] = {
            "size": size,
            "mtime": mtime,
            "sha256": sha256_hash,
            "transferred_at": datetime.now(timezone.utc).isoformat(),
        }
        if rel_path in self.data["pending_files"]:
            self.data["pending_files"].remove(rel_path)
        if rel_path in self.data["failed_files"]:
            self.data["failed_files"].remove(rel_path)

    def record_file_failure(self, rel_path: str) -> None:
        """Record failed transfer of a file."""
        if rel_path not in self.data["failed_files"]:
            self.data["failed_files"].append(rel_path)

    def finish_session(self, success: bool) -> None:
        """Finalize deployment session status and timestamp."""
        self.data["last_status"] = "SUCCESS" if success else "FAILED"
        self.data["last_deployment_time"] = datetime.now(timezone.utc).isoformat()
        if success:
            self.data["pending_files"] = []
            self.data["failed_files"] = []
        self.save()

    def get_known_hash(self, rel_path: str) -> Optional[str]:
        """Return the last recorded SHA-256 hash for a file."""
        file_info = self.data["files"].get(rel_path)
        if file_info and isinstance(file_info, dict):
            return file_info.get("sha256")
        return None

    def get_pending_or_failed(self) -> List[str]:
        """Return list of files that were not completed in an interrupted session."""
        pending = set(self.data.get("pending_files", []))
        failed = set(self.data.get("failed_files", []))
        return sorted(list(pending | failed))


class LocalLock:
    """Local process lockfile to prevent concurrent deployments of the same project."""

    def __init__(self, project_name: str, lock_dir: Optional[Path] = None):
        self.lock_dir = (lock_dir or Path(".deploy/locks")).resolve()
        self.lock_file = self.lock_dir / f"{project_name}.lock"
        self._acquired = False

    def acquire(self, timeout_seconds: int = 5) -> None:
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        start_time = time.time()

        while time.time() - start_time < timeout_seconds:
            try:
                # O_CREAT | O_EXCL provides atomic creation on both Windows and POSIX
                fd = os.open(str(self.lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(f"PID: {os.getpid()}\nTime: {time.time()}\n")
                self._acquired = True
                return
            except FileExistsError:
                time.sleep(0.5)

        # Check if the lock is stale (> 30 minutes old)
        try:
            mtime = self.lock_file.stat().st_mtime
            if time.time() - mtime > 1800:
                self.release()
                return self.acquire(timeout_seconds=2)
        except OSError:
            pass

        raise LockError(
            f"Deployment lock is held for project '{self.lock_file.stem}'. "
            f"Another deployment may be in progress. If not, delete: {self.lock_file}"
        )

    def release(self) -> None:
        if self.lock_file.exists():
            try:
                self.lock_file.unlink()
            except OSError:
                pass
        self._acquired = False

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()

