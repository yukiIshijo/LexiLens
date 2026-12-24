"""Filesystem locations shared by both applications."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_home_cache_key: str | None = None
_home_cache: Path | None = None


def _usable_directory(path: Path) -> bool:
    """Create the directory and confirm that a file can actually be written."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        marker = path / ".lexilens-write-test"
        marker.write_bytes(b"")
        marker.unlink()
        return True
    except OSError:
        return False


def app_home() -> Path:
    """Return a writable user-data directory.

    Normally this is %LOCALAPPDATA%\\LexiLens.  Restricted or portable
    environments (for example a locked-down LocalAppData folder) fall back to
    a ``data`` folder beside a packaged executable, then to the user profile
    and the temp directory.  The settings page always shows the path in use.
    """
    global _home_cache_key, _home_cache
    override = os.environ.get("LEXILENS_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    cache_key = "default"
    if _home_cache_key == cache_key and _home_cache is not None:
        return _home_cache
    candidates: list[Path] = []
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if local:
        candidates.append(Path(local) / "LexiLens")
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "data")
    candidates.append(Path.home() / "LexiLensData")
    candidates.append(Path(tempfile.gettempdir()) / "LexiLens")
    chosen = candidates[0]
    for candidate in candidates:
        if _usable_directory(candidate):
            chosen = candidate
            break
    _home_cache_key, _home_cache = cache_key, chosen
    return chosen


def resources_dir() -> Path:
    override = os.environ.get("LEXILENS_RESOURCES", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "resources"
    return Path(__file__).resolve().parent.parent / "resources"


def ensure_home() -> Path:
    home = app_home()
    (home / "dictionaries").mkdir(parents=True, exist_ok=True)
    (home / "captures").mkdir(parents=True, exist_ok=True)
    return home


def bundled_dictionaries_dir() -> Path:
    return resources_dir() / "dictionaries"


def user_dictionaries_dir() -> Path:
    return ensure_home() / "dictionaries"


def captures_dir() -> Path:
    return ensure_home() / "captures"


def config_path() -> Path:
    return ensure_home() / "config.json"


def history_path() -> Path:
    return ensure_home() / "history.json"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))
