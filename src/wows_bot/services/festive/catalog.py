"""Versioned festive season catalog loader with validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from wows_bot.tools.validate_festive_catalog import validate_catalog

DEFAULT_CATALOG_DIR = Path(__file__).resolve().parents[2] / "resources" / "festive_catalogs"


class FestiveCatalogLoader:
    """Loads and caches validated season JSON catalogs from disk."""

    def __init__(self, catalog_dir: Path | None = None) -> None:
        self.catalog_dir = catalog_dir or DEFAULT_CATALOG_DIR
        self._default_season: str = "15.11"
        self._seasons: dict[str, dict[str, Any]] = {}
        self._load_all()

    def _load_all(self) -> None:
        index_path = self.catalog_dir / "index.json"
        if index_path.exists():
            idx = json.loads(index_path.read_text(encoding="utf-8"))
            self._default_season = str(idx.get("default_season") or "15.11")
            season_ids = [str(s) for s in (idx.get("seasons") or [self._default_season])]
        else:
            season_ids = [p.stem for p in sorted(self.catalog_dir.glob("*.json")) if p.stem != "index"]
            if season_ids:
                self._default_season = season_ids[-1]

        for sid in season_ids:
            path = self.catalog_dir / f"{sid}.json"
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            errs = validate_catalog(data)
            if errs:
                raise ValueError(f"Invalid festive catalog {sid}: {'; '.join(errs)}")
            self._seasons[sid] = data

    @property
    def default_season_id(self) -> str:
        return self._default_season

    @property
    def available_seasons(self) -> list[str]:
        return list(self._seasons.keys())

    def get_season(self, season_id: str | None = None) -> dict[str, Any]:
        key = (season_id or self._default_season).strip()
        if key not in self._seasons:
            raise KeyError(f"unknown_season:{key}")
        return self._seasons[key]
