"""Tests for configuration validation and security policies."""

import os
from pathlib import Path
import pytest
from pydantic import ValidationError

from deploy.config import (
    AuthenticationConfig,
    DeploymentConfig,
    ProjectConfig,
    ServerConfig,
    load_config,
)


def test_reject_plaintext_password():
    with pytest.raises(ValidationError, match="Plaintext passwords in configuration are prohibited"):
        AuthenticationConfig.model_validate({"password": "mypassword123"})


def test_reject_plaintext_passphrase():
    with pytest.raises(ValidationError, match="Plaintext passphrases in configuration are prohibited"):
        AuthenticationConfig.model_validate({"passphrase": "mypassphrase123"})


def test_valid_auth_config():
    auth = AuthenticationConfig(
        method="ssh-key",
        private_key="~/.ssh/id_rsa",
        passphrase_env="CUSTOM_PASSPHRASE_VAR",
    )
    assert auth.method == "ssh-key"
    assert auth.passphrase_env == "CUSTOM_PASSPHRASE_VAR"


def test_reject_duplicate_project_names():
    with pytest.raises(ValidationError, match="Duplicate project name detected"):
        DeploymentConfig(
            server=ServerConfig(host="1.1.1.1", username="deploy"),
            projects=[
                ProjectConfig(name="app1", source="./app1", destination="/opt/app1"),
                ProjectConfig(name="app1", source="./app2", destination="/opt/app2"),
            ],
        )


def test_reject_empty_projects_list():
    with pytest.raises(ValidationError, match="At least one project must be defined"):
        DeploymentConfig(
            server=ServerConfig(host="1.1.1.1", username="deploy"),
            projects=[],
        )


def test_environment_variable_interpolation(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_VPS_HOST", "vps.example.com")
    monkeypatch.setenv("TEST_DEPLOY_USER", "ubuntu")

    config_content = """
server:
  host: "${TEST_VPS_HOST}"
  username: "${TEST_DEPLOY_USER}"
  port: 22
  authentication:
    method: "agent"

projects:
  - name: "my-app"
    source: "./my-app"
    destination: "/opt/apps/my-app"
"""
    cfg_file = tmp_path / "test_deploy.yaml"
    cfg_file.write_text(config_content, encoding="utf-8")

    loaded = load_config(cfg_file)
    assert loaded.server.host == "vps.example.com"
    assert loaded.server.username == "ubuntu"


def test_env_targets_default_and_validation():
    default_proj = ProjectConfig(name="app", source="./app", destination="/opt/app")
    assert default_proj.env_targets == [".env"]

    multi_proj = ProjectConfig(
        name="app",
        source="./app",
        destination="/opt/app",
        env_targets=["./.env", "frontend\\.env", ".env"],
    )
    assert multi_proj.env_targets == [".env", "frontend/.env"]

    for bad in ([], ["/etc/passwd"], ["../.env"], [""]):
        with pytest.raises(ValidationError):
            ProjectConfig(name="app", source="./app", destination="/opt/app", env_targets=bad)

