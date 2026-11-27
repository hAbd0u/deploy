"""Secure management and atomic deployment of production environment files (.env)."""

from datetime import datetime, timezone
from pathlib import Path
import uuid
from typing import Optional, Tuple
from deploy.config import ProjectConfig
from deploy.ssh_client import SSHClient, SSHConnectionError, run_with_ssh_retry


class EnvManagerError(Exception):
    """Raised when environment file synchronization fails."""
    pass


class EnvironmentManager:
    """Handles secure transfer and permissions for project .env files."""

    def __init__(self, ssh_client: SSHClient):
        self.ssh = ssh_client

    def validate_local_env(self, project: ProjectConfig) -> Path:
        """Verify that the configured local production env file exists and is readable."""
        env_filename = project.production_env or ".env-production"
        env_file = project.source_path / env_filename

        if not env_file.is_file():
            raise EnvManagerError(
                f"Production environment file '{env_filename}' not found in project source: {project.source_path}\n"
                f"Please create '{env_file}' before deploying."
            )

        if env_file.stat().st_size == 0:
            raise EnvManagerError(
                f"Production environment file is empty: {env_file}"
            )

        return env_file

    def deploy_env_file(self, project: ProjectConfig) -> Tuple[bool, str]:
        """
        Securely upload local production env file to remote .env:
        1. Validates local file.
        2. Backs up existing remote .env (if backup_env is enabled).
        3. Uploads content safely via SSH stdin to a remote temporary file.
        4. Applies chmod 0600 to the remote temporary file.
        5. Atomically renames temporary file to remote .env.
        """
        local_env = self.validate_local_env(project)
        remote_dest = project.destination.rstrip("/")
        remote_target_env = f"{remote_dest}/.env"

        # Read local env content
        try:
            content = local_env.read_bytes()
        except OSError as exc:
            raise EnvManagerError(f"Failed to read local env file '{local_env}': {exc}") from exc

        # 1. Ensure remote destination directory exists
        self.ssh.ensure_remote_directory(remote_dest)

        # 2. Check and backup existing remote .env
        backup_created = None
        if project.backup_env and self.ssh.check_remote_path_exists(remote_target_env):
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_path = f"{remote_dest}/.env.bak.{timestamp}"
            code, _, err = self.ssh.run_command(f"cp -p '{remote_target_env}' '{backup_path}' && chmod 0600 '{backup_path}'")
            if code == 0:
                backup_created = backup_path

        # 3. Stream content to a remote temporary file
        temp_suffix = uuid.uuid4().hex[:8]
        remote_temp = f"{remote_dest}/.env.tmp.{temp_suffix}"

        # Write directly to remote temp file over SSH stdin
        opts = self.ssh.get_ssh_options()
        ssh_exe = (
            self.ssh.get_ssh_executable()
            if callable(getattr(self.ssh, "get_ssh_executable", None))
            and isinstance(self.ssh.get_ssh_executable(), str)
            else "ssh"
        )
        effective_host = self.ssh.effective_host if isinstance(getattr(self.ssh, "effective_host", None), str) else self.ssh.config.host
        target = f"{self.ssh.config.username}@{effective_host}"
        # Remote command writes stdin to temp file
        remote_write_cmd = f"cat > '{remote_temp}'"

        full_cmd = [ssh_exe] + opts + [target, remote_write_cmd]

        try:
            proc = run_with_ssh_retry(
                full_cmd,
                input=content,
                capture_output=True,
                timeout=self.ssh.config.connect_timeout + 30,
                check=False,
            )
            if proc.returncode != 0:
                raise EnvManagerError(
                    f"Failed to stream .env to remote server: {proc.stderr.decode('utf-8', errors='ignore')}"
                )
        except Exception as exc:
            # Clean up temp file if partially written
            self.ssh.run_command(f"rm -f '{remote_temp}'")
            raise EnvManagerError(f"Error during .env upload: {exc}") from exc

        # 4. Set restrictive permissions (0600) and atomically mv into place
        install_cmd = f"chmod 0600 '{remote_temp}' && mv -f '{remote_temp}' '{remote_target_env}'"
        code, stdout, stderr = self.ssh.run_command(install_cmd)
        if code != 0:
            self.ssh.run_command(f"rm -f '{remote_temp}'")
            raise EnvManagerError(f"Failed to atomically install remote .env: {stderr.strip()}")

        msg = f"Installed remote .env ({len(content)} bytes, mode 0600)."
        if backup_created:
            msg += f" Backup created at: {backup_created}"
        return True, msg

