"""Tests for Click CLI commands using CliRunner."""

from click.testing import CliRunner
import pytest
from unittest.mock import patch, MagicMock

from deploy.cli import cli


@pytest.fixture
def runner():
    return CliRunner()


def test_cli_version(runner):
    result = runner.invoke(cli, ["--version"])
    assert result.exit_code == 0
    assert "modular-deploy" in result.output


def test_cli_list(runner):
    result = runner.invoke(cli, ["list"])
    assert result.exit_code == 0
    assert "Configured Projects" in result.output
    assert "web-app" in result.output
    assert "api-service" in result.output


def test_cli_plan_unknown_project(runner):
    result = runner.invoke(cli, ["plan", "non_existent_project"])
    assert result.exit_code == 1
    assert "not found in configuration" in result.output


def test_cli_status(runner):
    result = runner.invoke(cli, ["status", "web-app"])
    assert result.exit_code == 0
    assert "Deployment Status for 'web-app'" in result.output


def test_cli_check_mocked(runner):
    with patch("deploy.cli.get_engine") as mock_get_engine:
        mock_engine = MagicMock()
        mock_engine.config.server.username = "deploy"
        mock_engine.config.server.host = "1.2.3.4"
        mock_engine.config.server.port = 22
        mock_engine.ssh.test_connection.return_value = (True, "Connection OK")
        mock_engine.config.projects = []
        mock_get_engine.return_value = mock_engine

        result = runner.invoke(cli, ["check"])
        assert result.exit_code == 0
        assert "All pre-flight checks passed successfully" in result.output

