"""Synchronization engine orchestrating rsync over SSH, path conversion, and state manifests."""

import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from deploy.config import DeploymentConfig, ProjectConfig
from deploy.env_manager import EnvironmentManager
from deploy.filter import FileFilter
from deploy.manifest import DeploymentManifest, LocalLock
from deploy.ssh_client import SSHClient, SSHConnectionError, run_with_ssh_retry
from deploy.utils import format_bytes, sha256_file, to_posix_path


class SyncError(Exception):
    """Raised when synchronization encounters a fatal error."""
    pass


class SyncEngine:
    """Coordinates incremental file synchronization between local host and remote VPS."""

    def __init__(
        self,
        config: DeploymentConfig,
        ssh_client: SSHClient,
        state_dir: Optional[Path] = None,
    ):
        self.config = config
        self.ssh = ssh_client
        self.state_dir = state_dir
        self.env_mgr = EnvironmentManager(ssh_client)

    def plan_project(self, project: ProjectConfig) -> Dict[str, Any]:
        """
        Generate a dry-run preview of what files would be transferred.
        Returns detailed summary dictionary.
        """
        source_dir = project.source_path
        if not source_dir.is_dir():
            raise SyncError(f"Project source directory does not exist: {source_dir}")

        all_exclusions = project.get_all_exclusions(self.config.global_exclusions)
        file_filter = FileFilter(exclusions=all_exclusions, inclusions=project.inclusions)

        scanned = file_filter.scan_directory(source_dir)
        manifest = DeploymentManifest(project.name, str(source_dir), project.destination, state_dir=self.state_dir)

        new_files = []
        modified_files = []
        unchanged_files = []
        total_transfer_bytes = 0

        for file_path, rel_path, size in scanned:
            known_hash = manifest.get_known_hash(rel_path)
            if not known_hash:
                new_files.append((rel_path, size))
                total_transfer_bytes += size
            else:
                try:
                    current_hash = sha256_file(file_path)
                except OSError:
                    continue

                if current_hash != known_hash:
                    modified_files.append((rel_path, size))
                    total_transfer_bytes += size
                else:
                    unchanged_files.append((rel_path, size))

        # Check production environment file status
        env_status = "Not found"
        env_file = source_dir / (project.production_env or ".env-production")
        if env_file.is_file():
            env_status = f"Ready ({format_bytes(env_file.stat().st_size)})"

        return {
            "project": project.name,
            "source": str(source_dir),
            "destination": project.destination,
            "total_scanned_files": len(scanned),
            "new_files": new_files,
            "modified_files": modified_files,
            "unchanged_files": unchanged_files,
            "bytes_to_transfer": total_transfer_bytes,
            "env_status": env_status,
        }

    def sync_project(
        self,
        project: ProjectConfig,
        progress_callback: Optional[Callable[[str], None]] = None,
        delete_remote: bool = False,
    ) -> Dict[str, Any]:
        """
        Perform incremental file synchronization:
        1. Acquire local lock.
        2. Ensure remote destination directory exists.
        3. Scan and prepare candidate files.
        4. Run rsync with SSH, exclusions, and checksums.
        5. Atomically update .env if production_env exists.
        6. Persist manifest with updated file hashes.
        """
        source_dir = project.source_path
        if not source_dir.is_dir():
            raise SyncError(f"Project source directory does not exist: {source_dir}")

        lock = LocalLock(project.name)
        with lock:
            manifest = DeploymentManifest(project.name, str(source_dir), project.destination, state_dir=self.state_dir)

            all_exclusions = project.get_all_exclusions(self.config.global_exclusions)
            file_filter = FileFilter(exclusions=all_exclusions, inclusions=project.inclusions)
            scanned = file_filter.scan_directory(source_dir)

            candidate_rel_paths = [rel for _, rel, _ in scanned]
            manifest.start_session(candidate_rel_paths)

            if progress_callback:
                progress_callback(f"Ensuring remote directory '{project.destination}' exists...")
            self.ssh.ensure_remote_directory(project.destination)

            # Generate temporary rsync exclusion file
            temp_exclude_file = Path(".deploy/cache") / f"{project.name}.excludes"
            file_filter.write_rsync_exclude_file(temp_exclude_file)

            # Format source and destination for rsync
            posix_source = to_posix_path(source_dir)
            if not posix_source.endswith("/"):
                posix_source += "/"

            remote_user = self.config.server.username
            remote_host = (
                self.ssh.effective_host
                if isinstance(getattr(self.ssh, "effective_host", None), str)
                else self.config.server.host
            )
            remote_dest = project.destination.rstrip("/") + "/"
            target_dest = f"{remote_user}@{remote_host}:{remote_dest}"

            ssh_opt = self.ssh.get_rsync_ssh_option()

            rsync_cmd = [
                "rsync",
                "-avz",
                "--partial",
                "--checksum",
                "-e", ssh_opt,
                f"--exclude-from={to_posix_path(temp_exclude_file)}",
            ]

            if delete_remote:
                rsync_cmd.append("--delete")

            rsync_cmd.extend([posix_source, target_dest])

            if progress_callback:
                progress_callback(f"Executing incremental rsync transfer for '{project.name}'...")

            start_time = time.time()
            try:
                proc = run_with_ssh_retry(
                    rsync_cmd,
                    capture_output=True,
                    text=True,
                    timeout=1800,  # 30 min maximum for huge syncs
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                manifest.finish_session(success=False)
                raise SyncError(f"Rsync timed out during synchronization of {project.name}") from exc
            except FileNotFoundError as exc:
                manifest.finish_session(success=False)
                raise SyncError("rsync executable not found. Please ensure rsync is installed.") from exc

            if proc.returncode != 0:
                manifest.finish_session(success=False)
                raise SyncError(f"Rsync transfer failed with exit code {proc.returncode}:\n{proc.stderr.strip()}")

            duration = time.time() - start_time

            # Synchronize production environment file safely if present
            env_msg = ""
            env_file = source_dir / (project.production_env or ".env-production")
            if env_file.is_file():
                if progress_callback:
                    progress_callback("Securely installing production .env...")
                _, env_msg = self.env_mgr.deploy_env_file(project)

            # Update manifest file states
            for file_path, rel_path, size in scanned:
                try:
                    mtime = file_path.stat().st_mtime
                    f_hash = sha256_file(file_path)
                    manifest.record_file_success(rel_path, size, mtime, f_hash)
                except OSError:
                    manifest.record_file_failure(rel_path)

            manifest.finish_session(success=True)

            return {
                "project": project.name,
                "status": "SUCCESS",
                "duration_seconds": round(duration, 2),
                "synced_files_count": len(scanned),
                "env_result": env_msg,
                "raw_rsync_output": proc.stdout,
            }

    def verify_project(self, project: ProjectConfig) -> Dict[str, Any]:
        """
        Verify synchronization integrity by comparing local hashes with remote hashes.
        """
        manifest = DeploymentManifest(
            project.name,
            str(project.source_path),
            project.destination,
            state_dir=self.state_dir,
        )
        recorded_files = manifest.data.get("files", {})

        mismatched = []
        verified = []
        missing_remote = []

        for rel_path, meta in recorded_files.items():
            expected_hash = meta.get("sha256")
            remote_file_path = f"{project.destination.rstrip('/')}/{rel_path}"
            remote_hash = self.ssh.get_remote_file_hash(remote_file_path)

            if remote_hash is None:
                missing_remote.append(rel_path)
            elif remote_hash == expected_hash:
                verified.append(rel_path)
            else:
                mismatched.append({
                    "file": rel_path,
                    "expected": expected_hash,
                    "remote": remote_hash,
                })

        return {
            "project": project.name,
            "total_checked": len(recorded_files),
            "verified_count": len(verified),
            "mismatched": mismatched,
            "missing_remote": missing_remote,
            "status": "VERIFIED" if not mismatched and not missing_remote else "MISMATCH",
        }
