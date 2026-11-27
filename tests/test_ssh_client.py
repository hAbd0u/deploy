"""Tests for SSH client configuration, options, and error handling."""

from pathlib import Path
from unittest.mock import MagicMock, patch
import subprocess
import pytest

from deploy.config import AuthenticationConfig, ServerConfig
from deploy.ssh_client import SSHClient, SSHConnectionError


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

