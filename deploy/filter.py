"""File discovery, filtering, and exclusion engine."""

import fnmatch
from pathlib import Path
from typing import List, Optional, Set, Tuple


class FileFilter:
    """Evaluates local files against exclusion and inclusion rules."""

    def __init__(self, exclusions: List[str], inclusions: Optional[List[str]] = None):
        self.exclusions = [e.strip() for e in exclusions if e.strip() and not e.startswith("#")]
        self.inclusions = [i.strip() for i in (inclusions or []) if i.strip() and not i.startswith("#")]

    def is_excluded(self, rel_path: str, is_dir: bool = False) -> bool:
        """
        Determine whether a relative path should be excluded.
        rel_path should use forward slashes ('/').
        """
        norm_path = rel_path.replace("\\", "/").strip("/")
        if is_dir:
            norm_path += "/"

        # Check explicit inclusions first
        for inc in self.inclusions:
            pattern = inc.rstrip("/")
            if fnmatch.fnmatch(norm_path.rstrip("/"), pattern) or fnmatch.fnmatch(Path(norm_path).name, pattern):
                return False

        # Check exclusions
        parts = norm_path.split("/")
        for exc in self.exclusions:
            clean_exc = exc.rstrip("/")
            is_dir_pattern = exc.endswith("/")

            # Directory pattern match (e.g. "node_modules/")
            if is_dir_pattern:
                for part in parts[:-1] if not is_dir else parts:
                    if fnmatch.fnmatch(part, clean_exc):
                        return True
                if fnmatch.fnmatch(norm_path, exc) or fnmatch.fnmatch(norm_path + "/", exc):
                    return True

            # General file/directory glob match
            if fnmatch.fnmatch(norm_path.rstrip("/"), clean_exc):
                return True
            if fnmatch.fnmatch(parts[-1] if not is_dir else parts[-2], clean_exc):
                return True

            # Check if any parent folder matches the exclusion pattern
            current = ""
            for p in parts[:-1]:
                current = f"{current}/{p}" if current else p
                if fnmatch.fnmatch(p, clean_exc) or fnmatch.fnmatch(f"{current}/", exc):
                    return True

        return False

    def scan_directory(self, root_dir: Path) -> List[Tuple[Path, str, int]]:
        """
        Scan directory and return list of included files as (absolute_path, relative_posix_path, size).
        Skips traversing into excluded directories for performance.
        """
        root = root_dir.resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Source directory does not exist: {root}")

        included_files: List[Tuple[Path, str, int]] = []

        for item in root.rglob("*"):
            if item.is_dir():
                continue

            try:
                rel_path = item.relative_to(root).as_posix()
            except ValueError:
                continue

            # Check path segments
            parts = rel_path.split("/")
            skip = False
            # Check directory ancestors
            accum = ""
            for p in parts[:-1]:
                accum = f"{accum}/{p}" if accum else p
                if self.is_excluded(accum, is_dir=True):
                    skip = True
                    break

            if skip or self.is_excluded(rel_path, is_dir=False):
                continue

            try:
                size = item.stat().st_size
                included_files.append((item, rel_path, size))
            except OSError:
                # File locked or removed during scan
                continue

        return included_files

    def write_rsync_exclude_file(self, target_file: Path) -> None:
        """Write exclusions formatted for rsync's --exclude-from option."""
        target_file.parent.mkdir(parents=True, exist_ok=True)
        lines = []
        for exc in self.exclusions:
            clean = exc.strip()
            if clean:
                lines.append(clean)
        target_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

