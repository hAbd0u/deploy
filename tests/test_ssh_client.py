"""Tests for SSH client configuration, options, and error handling."""

from pathlib import Path
from unittest.mock import MagicMock, patch
import subprocess
import pytest

from deploy.config import AuthenticationConfig, ServerConfig
from deploy.ssh_client import SSHClient, SSHConnectionError, is_transient_ssh_error, run_with_ssh_retry


def test_ssh_options_strict_host_key(tmp_path):
    key = tmp_path / "id_ed25519"
    key.write_text("dummy-private-key", encoding="utf-8")

    server = ServerConfig(
        host="vps.example.com",
        port=2202,
        username="deploy",
        strict_host_key_checking=True,
        authentication=AuthenticationConfig(
            method="ssh-key",
            private_key=str(key),
        ),
    )
    client = SSHClient(server)
    opts = client.get_ssh_options()

    assert "-p" in opts
    assert "2202" in opts
    assert "-o" in opts
    assert "StrictHostKeyChecking=yes" in opts
    assert "-i" in opts
    assert str(key.resolve()) in opts


def test_ssh_missing_private_key():
    server = ServerConfig(
        host="vps.example.com",
        username="deploy",
        authentication=AuthenticationConfig(
            method="ssh-key",
            private_key="/non/existent/key",
        ),
    )
    client = SSHClient(server)
    with pytest.raises(SSHConnectionError, match="Configured SSH private key not found"):
        client.get_ssh_options()


def test_test_connection_success():
    server = ServerConfig(host="vps.example.com", username="deploy")
    client = SSHClient(server)

    with patch.object(client, "run_command", return_value=(0, "Linux 6.1.0-generic SSH_TEST_OK\n", "")):
        ok, msg = client.test_connection()
        assert ok is True
        assert "verified successfully" in msg
        assert "Linux" in msg


def test_test_connection_failure():
    server = ServerConfig(host="vps.example.com", username="deploy")
    client = SSHClient(server)

    with patch.object(client, "run_command", return_value=(255, "", "Host key verification failed.")):
        ok, msg = client.test_connection()
        assert ok is False
        assert "Host key verification failed" in msg


def test_is_transient_ssh_error():
    assert is_transient_ssh_error(255, "ssh: connect to host 1.2.3.4 port 22: Connection timed out") is True
    assert is_transient_ssh_error(255, b"Connection reset by peer") is True
    assert is_transient_ssh_error(255, "") is True
    assert is_transient_ssh_error(255, "Host key verification failed.") is False
    assert is_transient_ssh_error(255, "Permission denied (publickey).") is False


def test_run_with_ssh_retry_recovers_from_timeout(monkeypatch):
    calls = []
    sleeps = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if len(calls) < 3:
            return subprocess.CompletedProcess(cmd, 255, "", "ssh: connect to host 1.2.3.4 port 22: Connection timed out")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr("deploy.ssh_client.time.sleep", lambda s: sleeps.append(s))

    proc = run_with_ssh_retry(["ssh", "host"], max_retries=2, retry_delay=1.5)
    assert proc.returncode == 0
    assert len(calls) == 3
    assert sleeps == [1.5, 3.0]


def test_run_with_ssh_retry_does_not_retry_auth_failure(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 255, "", "Permission denied (publickey).")

    monkeypatch.setattr(subprocess, "run", fake_run)
    proc = run_with_ssh_retry(["ssh", "host"], max_retries=2, retry_delay=0.1)
    assert proc.returncode == 255
    assert len(calls) == 1


def test_ssh_options_with_active_tunnel(tmp_path):
    key = tmp_path / "id_ed25519"
    key.write_text("dummy-private-key", encoding="utf-8")

    server = ServerConfig(
        host="vps.example.com",
        port=9922,
        username="rocky",
        authentication=AuthenticationConfig(method="ssh-key", private_key=str(key)),
    )
    client = SSHClient(server)
    client._tunnel_port = 45678

    assert client.effective_host == "127.0.0.1"
    assert client.effective_port == 45678
    assert client.target == "rocky@127.0.0.1"

    opts = client.get_ssh_options()
    assert "45678" in opts
    assert "HostKeyAlias=vps.example.com" in opts

    tunnel_opts = client.get_ssh_options(for_tunnel=True)
    assert "9922" in tunnel_opts
    assert "HostKeyAlias=vps.example.com" not in tunnel_opts


def test_start_and_close_tunnel(tmp_path, monkeypatch):
    key = tmp_path / "id_ed25519"
    key.write_text("dummy-private-key", encoding="utf-8")

    server = ServerConfig(
        host="vps.example.com",
        port=9922,
        username="rocky",
        use_tunnel=True,
        authentication=AuthenticationConfig(method="ssh-key", private_key=str(key)),
    )
    client = SSHClient(server)

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None

    class FakeSocket:
        def bind(self, addr):
            pass

        def getsockname(self):
            return ("127.0.0.1", 51234)

        def settimeout(self, t):
            pass

        def connect_ex(self, addr):
            return 0

        def close(self):
            pass

    monkeypatch.setattr("deploy.ssh_client.socket.socket", lambda *a, **kw: FakeSocket())
    monkeypatch.setattr("deploy.ssh_client.subprocess.Popen", lambda *a, **kw: mock_proc)

    with client:
        assert client._tunnel_port == 51234
        assert client.effective_host == "127.0.0.1"
        assert client.effective_port == 51234

    assert client._tunnel_port is None
    assert mock_proc.terminate.called

