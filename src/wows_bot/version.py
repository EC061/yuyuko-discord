"""Single source of truth for the backend package version."""

from __future__ import annotations

import tomllib
from functools import lru_cache
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as dist_version
from pathlib import Path


@lru_cache(maxsize=1)
def get_backend_version() -> str:
    """Resolve backend version from installed distribution metadata or source pyproject.toml."""
    try:
        return dist_version("wows-discord-bot")
    except PackageNotFoundError:
        pass

    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            ver = str(data.get("project", {}).get("version") or "").strip()
            if ver:
                return ver
        except Exception:
            pass
    return "unknown"
