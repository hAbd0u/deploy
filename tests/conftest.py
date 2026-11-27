"""Pytest fixtures and test environment setup."""

import os
import shutil
import tempfile
from pathlib import Path
import pytest

from deploy.config import DeploymentConfig, ProjectConfig, ServerConfig, AuthenticationConfig
from deploy.ssh_client import SSHClient


@pytest.fixture
def temp_workspace():
    """Create a temporary workspace directory structure."""
    temp_dir = tempfile.mkdtemp(prefix="deploy_test_")
    ws = Path(temp_dir)
    yield ws
    shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.fixture
def sample_project(temp_workspace):
    """Create a populated project directory with source files, secrets, and caches."""
    project_dir = temp_workspace / "my-test-app"
    project_dir.mkdir(parents=True)

    # Core project files
    (project_dir / "docker-compose.yml").write_text("version: '3.8'\nservices: {}\n", encoding="utf-8")
    (project_dir / "Dockerfile").write_text("FROM alpine:latest\n", encoding="utf-8")
    (project_dir / "requirements.txt").write_text("fastapi>=0.100\n", encoding="utf-8")

    # Source code in subfolder
    src = project_dir / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello world')\n", encoding="utf-8")

    # Files that MUST be excluded
    git_dir = project_dir / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text("[core]\n", encoding="utf-8")

    node_modules = project_dir / "node_modules" / "some-pkg"
    node_modules.mkdir(parents=True)
    (node_modules / "index.js").write_text("module.exports = {};\n", encoding="utf-8")

    pycache = src / "__pycache__"
    pycache.mkdir()
    (pycache / "app.cpython-312.pyc").write_text("bytecode", encoding="utf-8")

    tests_dir = project_dir / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_app.py").write_text("def test_ok(): pass\n", encoding="utf-8")

    # Local env files
    (project_dir / ".env").write_text("LOCAL_SECRET=dev123\n", encoding="utf-8")
    (project_dir / ".env.local").write_text("LOCAL_SECRET=dev456\n", encoding="utf-8")
    (project_dir / ".env-production").write_text("PROD_SECRET=supersecretprod\n", encoding="utf-8")

    return project_dir


@pytest.fixture
def sample_config(sample_project):
    """Return a valid DeploymentConfig for testing."""
    return DeploymentConfig(
        server=ServerConfig(
            host="192.168.1.100",
            port=2222,
            username="deployer",
            authentication=AuthenticationConfig(
                method="ssh-key",
                private_key="~/.ssh/id_ed25519",
            ),
        ),
        global_exclusions=["*.swp", "*.tmp"],
        projects=[
            ProjectConfig(
                name="my-test-app",
                source=str(sample_project),
                destination="/opt/apps/my-test-app",
                production_env=".env-production",
                backup_env=True,
                exclusions=["*.custom_exclude"],
            )
        ],
    )

