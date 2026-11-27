"""Tests for file filtering and exclusion logic."""

from pathlib import Path
from deploy.config import DEFAULT_EXCLUSIONS
from deploy.filter import FileFilter


def test_baseline_exclusions():
    ff = FileFilter(exclusions=DEFAULT_EXCLUSIONS)

    # Must be excluded
    assert ff.is_excluded(".git/HEAD") is True
    assert ff.is_excluded(".git/objects/abc") is True
    assert ff.is_excluded("node_modules/express/index.js") is True
    assert ff.is_excluded("frontend/node_modules/react/index.js") is True
    assert ff.is_excluded("src/__pycache__/app.cpython-312.pyc") is True
    assert ff.is_excluded(".pytest_cache/v/cache/lastfailed") is True
    assert ff.is_excluded(".env") is True
    assert ff.is_excluded(".env.local") is True
    assert ff.is_excluded(".env.development") is True
    assert ff.is_excluded("debug.log") is True
    assert ff.is_excluded("tests/test_app.py") is True

    # Must be included
    assert ff.is_excluded("Dockerfile") is False
    assert ff.is_excluded("docker-compose.yml") is False
    assert ff.is_excluded("docker-compose.prod.yml") is False
    assert ff.is_excluded("requirements.txt") is False
    assert ff.is_excluded("package.json") is False
    assert ff.is_excluded("package-lock.json") is False
    assert ff.is_excluded("src/main.py") is False
    assert ff.is_excluded(".env-production") is False
    assert ff.is_excluded(".env.example") is False


def test_scan_directory_with_sample_project(sample_project):
    ff = FileFilter(exclusions=DEFAULT_EXCLUSIONS)
    scanned = ff.scan_directory(sample_project)

    relative_paths = [rel for _, rel, _ in scanned]

    # Verify essentials are present
    assert "Dockerfile" in relative_paths
    assert "docker-compose.yml" in relative_paths
    assert "requirements.txt" in relative_paths
    assert "src/app.py" in relative_paths
    assert ".env-production" in relative_paths

    # Verify secrets and bloat are excluded
    assert ".env" not in relative_paths
    assert ".env.local" not in relative_paths
    assert any(".git" in p for p in relative_paths) is False
    assert any("node_modules" in p for p in relative_paths) is False
    assert any("__pycache__" in p for p in relative_paths) is False
    assert any("tests" in p for p in relative_paths) is False

