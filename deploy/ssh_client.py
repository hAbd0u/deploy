"""SSH connection management, remote command execution, and host-key validation."""

import atexit
import os
from pathlib import Path
import shlex
import shutil
import socket
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple, Union
from deploy.config import ServerConfig
from deploy.utils import sanitize_secrets, to_posix_path

_TRANSIENT_SSH_MARKERS = (
    "connection timed out",
    "operation timed out",
    "connection reset by peer",
    "connection refused",
    "broken pipe",
    "kex_exchange_identification",
    "connection closed by remote host",
    "network is unreachable",
)


def is_transient_ssh_error(returncode: int, stderr: Union[str, bytes]) -> bool:
    """Return True if an SSH or rsync failure is likely transient and safe to retry."""
    if isinstance(stderr, bytes):
        err_text = stderr.decode("utf-8", errors="ignore").lower()
    else:
        err_text = (stderr or "").lower()

    if any(marker in err_text for marker in _TRANSIENT_SSH_MARKERS):
        return True
    if returncode == 255 and not err_text.strip():
        return True
    return False


def run_with_ssh_retry(
    cmd: List[str],
    *,
    max_retries: int = 2,
    retry_delay: float = 2.0,
    **subprocess_kwargs: Any,
) -> subprocess.CompletedProcess:
    """Execute an SSH or rsync subprocess with backoff retries on transient network errors."""
    for attempt in range(max_retries + 1):
        try:
            proc = subprocess.run(cmd, **subprocess_kwargs)
        except subprocess.TimeoutExpired:
            if attempt < max_retries:
                time.sleep(retry_delay * (attempt + 1))
                continue
            raise

        if proc.returncode == 0 or not is_transient_ssh_error(proc.returncode, proc.stderr):
            return proc

        if attempt < max_retries:
            time.sleep(retry_delay * (attempt + 1))

    return proc


class SSHConnectionError(Exception):
    """Raised when an SSH operation fails."""
    pass


class SSHClient:
    """Manages SSH connections and remote execution via OpenSSH."""

    def __init__(self, server_config: ServerConfig):
        self.config = server_config
        self._secrets: List[str] = []
        self._tunnel_proc: Optional[subprocess.Popen] = None
        self._tunnel_port: Optional[int] = None

        password = self.config.authentication.get_password()
        if password:
            self._secrets.append(password)
        passphrase = self.config.authentication.get_passphrase()
        if passphrase:
            self._secrets.append(passphrase)

    def __enter__(self) -> "SSHClient":
        if self.config.use_tunnel:
            self.start_tunnel()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close_tunnel()

    @property
    def effective_host(self) -> str:
        """Target hostname (127.0.0.1 when an active SSH tunnel is open)."""
        return "127.0.0.1" if self._tunnel_port is not None else self.config.host

    @property
    def effective_port(self) -> int:
        """Target port (local forwarded port when an active SSH tunnel is open)."""
        return self._tunnel_port if self._tunnel_port is not None else self.config.port

    @property
    def target(self) -> str:
        """User@host target string for SSH/rsync commands."""
        return f"{self.config.username}@{self.effective_host}"

    def get_ssh_executable(self, for_rsync: bool = False) -> str:
        """
        Resolve the OpenSSH executable.
        On Windows, prefer Git's ssh.exe alongside rsync.exe when available to
        avoid MSYS2/Windows-OpenSSH ACL mismatches.
        """
        if os.name == "nt":
            rsync_path = shutil.which("rsync")
            if rsync_path:
                candidate = Path(rsync_path).with_name("ssh.exe")
                if candidate.is_file():
                    return to_posix_path(candidate) if for_rsync else str(candidate)
        return "ssh"

    def start_tunnel(self) -> None:
        """
        Open a single persistent SSH local port-forward tunnel so all subsequent
        SSH and rsync calls reuse one external TCP connection.
        """
        if not self.config.use_tunnel or self._tunnel_proc is not None:
            return
        if self.config.authentication.method == "password":
            return

        ssh_exe = self.get_ssh_executable()
        base_opts = self.get_ssh_options(for_tunnel=True)
        remote_target = f"{self.config.username}@{self.config.host}"

        max_retries = 2
        retry_delay = 2.0
        last_err = ""

        for attempt in range(max_retries + 1):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            local_port = sock.getsockname()[1]
            sock.close()

            cmd = [
                ssh_exe,
                "-N",
                "-o", "BatchMode=yes",
                "-o", "ExitOnForwardFailure=yes",
                *base_opts,
                "-L", f"127.0.0.1:{local_port}:127.0.0.1:{self.config.port}",
                remote_target,
            ]

            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
            except FileNotFoundError as exc:
                raise SSHConnectionError(
                    "OpenSSH client ('ssh') is not found in PATH. Please ensure OpenSSH is installed."
                ) from exc

            deadline = time.monotonic() + self.config.connect_timeout + 5
            ready = False
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    stderr_bytes = proc.stderr.read() if proc.stderr else b""
                    last_err = sanitize_secrets(stderr_bytes.decode("utf-8", errors="ignore"), self._secrets).strip()
                    break
                probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                probe.settimeout(0.5)
                try:
                    if probe.connect_ex(("127.0.0.1", local_port)) == 0:
                        ready = True
                        break
                finally:
                    probe.close()
                time.sleep(0.15)

            if ready:
                self._tunnel_proc = proc
                self._tunnel_port = local_port
                atexit.register(self.close_tunnel)
                return

            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                last_err = last_err or f"SSH tunnel timed out after {self.config.connect_timeout}s"

            if attempt < max_retries and is_transient_ssh_error(proc.returncode or 255, last_err):
                time.sleep(retry_delay * (attempt + 1))
                continue

            raise SSHConnectionError(f"Failed to establish SSH tunnel: {last_err}")

    def close_tunnel(self) -> None:
        """Close the active SSH tunnel subprocess if running."""
        proc = self._tunnel_proc
        self._tunnel_proc = None
        self._tunnel_port = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def get_ssh_options(self, for_tunnel: bool = False) -> List[str]:
        """Construct standard secure OpenSSH CLI arguments."""
        port = self.config.port if for_tunnel else self.effective_port
        opts = [
            "-p", str(port),
            "-o", f"ConnectTimeout={self.config.connect_timeout}",
            "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=3",
        ]

        if not for_tunnel and self._tunnel_port is not None:
            opts.extend(["-o", f"HostKeyAlias={self.config.host}"])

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
        ssh_exe = self.get_ssh_executable(for_rsync=True)
        opts = self.get_ssh_options()
        escaped_opts = " ".join(shlex.quote(opt) for opt in opts)
        return f"{shlex.quote(ssh_exe)} {escaped_opts}"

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
        cmd = [self.get_ssh_executable()] + self.get_ssh_options() + [self.target, command]

        run_env = os.environ.copy()
        if env_vars:
            run_env.update(env_vars)

        try:
            result = run_with_ssh_retry(
                cmd,
                stdin=subprocess.DEVNULL,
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

