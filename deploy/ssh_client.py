"""SSH connection management, remote command execution, and host-key validation."""

import os
import shlex
import subprocess
from typing import Dict, List, Optional, Tuple
from deploy.config import ServerConfig
from deploy.utils import sanitize_secrets


class SSHConnectionError(Exception):
    """Raised when an SSH operation fails."""
    pass


class SSHClient:
    """Manages SSH connections and remote execution via OpenSSH."""

    def __init__(self, server_config: ServerConfig):
        self.config = server_config
        self._secrets: List[str] = []

        password = self.config.authentication.get_password()
        if password:
            self._secrets.append(password)
        passphrase = self.config.authentication.get_passphrase()
        if passphrase:
            self._secrets.append(passphrase)

    def get_ssh_options(self) -> List[str]:
        """Construct standard secure OpenSSH CLI arguments."""
        opts = [
            "-p", str(self.config.port),
            "-o", f"ConnectTimeout={self.config.connect_timeout}",
            "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=3",
        ]

        if self.config.strict_host_key_checking:
            opts.extend(["-o", "StrictHostKeyChecking=yes"])
        else:
            opts.extend(["-o", "StrictHostKeyChecking=ask"])

        if self.config.known_hosts_file:
            opts.extend(["-o", f"UserKnownHostsFile={self.config.known_hosts_file}"])

        auth = self.config.authentication
        if auth.method == "ssh-key":
            key_path = auth.get_private_key_path()
            if key_path:
                if not key_path.is_file():
                    raise SSHConnectionError(f"Configured SSH private key not found at: {key_path}")
                opts.extend(["-i", str(key_path), "-o", "IdentitiesOnly=yes"])
        elif auth.method == "agent":
            # Let SSH agent handle authentication
            opts.extend(["-o", "IdentitiesOnly=no"])

        return opts

    def get_rsync_ssh_option(self) -> str:
        """Construct the -e argument value for rsync."""
        opts = self.get_ssh_options()
        escaped_opts = " ".join(shlex.quote(opt) for opt in opts)
        return f"ssh {escaped_opts}"

    def run_command(
        self,
        command: str,
        timeout: Optional[int] = None,
        env_vars: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, str, str]:
        """
        Execute a command on the remote server over SSH.
        Returns (exit_code, stdout, stderr).
        """
        effective_timeout = timeout or self.config.connect_timeout + 60
        target = f"{self.config.username}@{self.config.host}"
        cmd = ["ssh"] + self.get_ssh_options() + [target, command]

        run_env = os.environ.copy()
        if env_vars:
            run_env.update(env_vars)

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                env=run_env,
                check=False,
            )
            stdout = sanitize_secrets(result.stdout, self._secrets)
            stderr = sanitize_secrets(result.stderr, self._secrets)
            return result.returncode, stdout, stderr
        except subprocess.TimeoutExpired as exc:
            raise SSHConnectionError(
                f"SSH command timed out after {effective_timeout}s: {sanitize_secrets(command, self._secrets)}"
            ) from exc
        except FileNotFoundError as exc:
            raise SSHConnectionError(
                "OpenSSH client ('ssh') is not found in PATH. Please ensure OpenSSH is installed."
            ) from exc

    def test_connection(self) -> Tuple[bool, str]:
        """
        Validate SSH connectivity, authentication, and host keys before attempting deployments.
        Returns (success, message).
        """
        test_cmd = "uname -srm && echo SSH_TEST_OK"
        try:
            code, stdout, stderr = self.run_command(test_cmd, timeout=self.config.connect_timeout)
            if code == 0 and "SSH_TEST_OK" in stdout:
                remote_info = stdout.replace("SSH_TEST_OK", "").strip()
                return True, f"SSH connection verified successfully. Remote Host: {remote_info}"
            else:
                err_summary = stderr.strip() or stdout.strip() or f"Process exited with code {code}"
                return False, f"SSH connection test failed: {err_summary}"
        except SSHConnectionError as exc:
            return False, f"SSH connection error: {exc}"

    def ensure_remote_directory(self, remote_path: str) -> None:
        """Ensure the remote directory hierarchy exists, creating parents with mkdir -p."""
        clean_path = remote_path.rstrip("/").replace("'", "\\'")
        cmd = f"mkdir -p '{clean_path}'"
        code, stdout, stderr = self.run_command(cmd)
        if code != 0:
            raise SSHConnectionError(
                f"Failed to create remote directory '{remote_path}'. Code {code}: {stderr.strip()}"
            )

    def check_remote_path_exists(self, remote_path: str) -> bool:
        """Check if a remote file or directory exists."""
        clean_path = remote_path.rstrip("/").replace("'", "\\'")
        code, _, _ = self.run_command(f"test -e '{clean_path}'")
        return code == 0

    def get_remote_file_hash(self, remote_file_path: str) -> Optional[str]:
        """Calculate SHA-256 hash of a file on the remote server."""
        clean_path = remote_file_path.replace("'", "\\'")
        cmd = f"sha256sum '{clean_path}' 2>/dev/null || shasum -a 256 '{clean_path}' 2>/dev/null"
        code, stdout, _ = self.run_command(cmd)
        if code == 0 and stdout.strip():
            # Output format: "<hash>  <filename>"
            parts = stdout.strip().split()
            if parts:
                return parts[0].strip()
        return None

