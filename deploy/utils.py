"""Utility functions for path handling, hashing, and security sanitization."""

import hashlib
import os
import re
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional, Union


def to_posix_path(path: Union[str, Path]) -> str:
    """
    Convert a path (Windows or POSIX) to a POSIX path suitable for rsync on Windows.
    Examples:
      - 'E:\\projects\\app' -> '/e/projects/app'
      - 'C:/Users/app' -> '/c/Users/app'
      - '/var/www' -> '/var/www'
      - 'relative/path' -> 'relative/path'
    """
    path_str = str(path).strip()
    if not path_str:
        return ""

    # Replace backslashes with forward slashes
    normalized = path_str.replace("\\", "/")

    # Check for Windows drive letter: e.g. E: or C:
    match = re.match(r"^([a-zA-Z]):/(.*)$", normalized)
    if match:
        drive_letter = match.group(1).lower()
        subpath = match.group(2)
        return f"/{drive_letter}/{subpath}"

    # Also handle drive without slash: E: -> /e
    match_drive_only = re.match(r"^([a-zA-Z]):$", normalized)
    if match_drive_only:
        drive_letter = match_drive_only.group(1).lower()
        return f"/{drive_letter}"

    return normalized


def normalize_local_path(path: Union[str, Path]) -> Path:
    """Normalize local path resolving user home ~ and expanding environment vars."""
    expanded = os.path.expanduser(os.path.expandvars(str(path)))
    return Path(expanded).resolve()


def normalize_remote_path(path: str) -> PurePosixPath:
    """Normalize remote Linux path to a clean PurePosixPath."""
    clean = path.replace("\\", "/").rstrip("/")
    if not clean:
        clean = "/"
    return PurePosixPath(clean)


def sha256_file(path: Union[str, Path], chunk_size: int = 65536) -> str:
    """Calculate the SHA-256 hex digest of a local file in memory-efficient chunks."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"Cannot compute hash: file does not exist: {target}")

    hasher = hashlib.sha256()
    with target.open("rb") as f:
        while chunk := f.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()


def format_bytes(bytes_count: int) -> str:
    """Format bytes into human-readable representation."""
    units = ["B", "KB", "MB", "GB", "TB"]
    count = float(bytes_count)
    unit_idx = 0
    while count >= 1024.0 and unit_idx < len(units) - 1:
        count /= 1024.0
        unit_idx += 1
    return f"{count:.2f} {units[unit_idx]}" if unit_idx > 0 else f"{int(count)} B"


def sanitize_secrets(text: str, secrets: Optional[Iterable[str]] = None) -> str:
    """Mask sensitive passwords, private keys, and passphrases in text."""
    if not text or not secrets:
        return text

    sanitized = text
    for secret in secrets:
        if secret and len(secret.strip()) > 3:
            sanitized = sanitized.replace(secret, "********")
    return sanitized

