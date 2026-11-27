"""Tests for utility helpers."""

from pathlib import Path
import pytest
from deploy.utils import format_bytes, sanitize_secrets, sha256_file, to_posix_path


def test_to_posix_path():
    assert to_posix_path("E:\\projects\\app") == "/e/projects/app"
    assert to_posix_path("E:/projects/app") == "/e/projects/app"
    assert to_posix_path("c:\\Users\\deploy\\code") == "/c/Users/deploy/code"
    assert to_posix_path("/var/www/html") == "/var/www/html"
    assert to_posix_path("relative/path/file.txt") == "relative/path/file.txt"
    assert to_posix_path("") == ""


def test_sha256_file(tmp_path):
    f = tmp_path / "hello.txt"
    f.write_text("Hello, world!", encoding="utf-8")
    expected_hash = "315f5bdb76d078c43b8ac0064e4a0164612b1fce77c869345bfc94c75894edd3"
    assert sha256_file(f) == expected_hash


def test_format_bytes():
    assert format_bytes(500) == "500 B"
    assert format_bytes(1024) == "1.00 KB"
    assert format_bytes(1048576) == "1.00 MB"
    assert format_bytes(1073741824) == "1.00 GB"


def test_sanitize_secrets():
    raw = "Deploy failed for password secretpass123 and token mysecretkey"
    sanitized = sanitize_secrets(raw, ["secretpass123", "mysecretkey"])
    assert "secretpass123" not in sanitized
    assert "mysecretkey" not in sanitized
    assert "********" in sanitized

