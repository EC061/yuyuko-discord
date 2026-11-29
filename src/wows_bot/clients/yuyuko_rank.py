"""Optional tokenless client for Yuyuko's public global ship leaderboard endpoint."""

from __future__ import annotations

from typing import Any

import httpx
from loguru import logger

from wows_bot.config import Realm


class YuyukoRankClient:
    """Queries `/public/rank/yuyuko_ship/{realm}` without requiring any Yuyuko API token.

    Returns None on any error so callers fall back cleanly to the local SQLite leaderboard.
    """

    def __init__(self, base_url: str, enabled: bool = True, timeout: float = 12.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.enabled = enabled
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={"User-Agent": "wows-stats-police/1.0"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _num(val: Any, default: float = 0.0) -> float:
        if isinstance(val, (int, float)):
            return float(val)
        if isinstance(val, str):
            try:
                return float(val)
            except ValueError:
                return default
        return default

    async def fetch_ship_rank(
        self,
        realm: Realm,
        ship_id: int,
        page: int = 1,
        limit: int = 20,
    ) -> list[dict[str, Any]] | None:
        if not self.enabled:
            return None
        url = f"{self.base_url}/public/rank/yuyuko_ship/{realm}"
        try:
            resp = await self._client.get(url, params={"shipId": ship_id, "page": page})
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("code") != 200:
                return None
            data = payload.get("data") or {}
            items = data.get("value") if isinstance(data, dict) else data
            if not isinstance(items, list):
                return None
            parsed: list[dict[str, Any]] = []
            for item in items[:limit]:
                if not isinstance(item, dict):
                    continue
                user_info = item.get("userInfo") if isinstance(item.get("userInfo"), dict) else {}
                clan_info = user_info.get("clanInfo") if isinstance(user_info.get("clanInfo"), dict) else {}
                # Yuyuko v3 returns flat metrics (battle, wins, damage, frags, xp) and pr={"value": ...};
                # keep legacy nested battleInfo/prInfo fallbacks for backwards compatibility.
                battle_info = item.get("battleInfo") if isinstance(item.get("battleInfo"), dict) else {}
                avg_info = battle_info.get("avgInfo") if isinstance(battle_info.get("avgInfo"), dict) else {}
                nested_battle = (
                    battle_info.get("battleInfo")
                    if isinstance(battle_info.get("battleInfo"), dict)
                    else {}
                )
                pr_raw = item.get("pr")
                pr_info = item.get("prInfo") if isinstance(item.get("prInfo"), dict) else {}
                if isinstance(pr_raw, dict):
                    pr_val = self._num(pr_raw.get("value"), 0.0)
                elif pr_raw is not None:
                    pr_val = self._num(pr_raw, 0.0)
                else:
                    pr_val = self._num(pr_info.get("value"), 0.0)

                b_count = (
                    item.get("battle")
                    if item.get("battle") is not None
                    else nested_battle.get("battle") or item.get("battles") or 0
                )
                wins_raw = (
                    item.get("wins")
                    if item.get("wins") is not None
                    else avg_info.get("win") or item.get("winRate") or 0.0
                )
                dmg_raw = (
                    item.get("damage")
                    if item.get("damage") is not None
                    else avg_info.get("damage") or item.get("avgDamage") or 0.0
                )
                frags_raw = (
                    item.get("frags")
                    if item.get("frags") is not None
                    else avg_info.get("frags") or item.get("avgFrags") or 0.0
                )
                xp_raw = (
                    item.get("xp")
                    if item.get("xp") is not None
                    else avg_info.get("xp") or item.get("avgXp") or 0.0
                )
                parsed.append(
                    {
                        "account_id": int(self._num(user_info.get("accountId") or item.get("accountId"), 0)),
                        "nickname": str(user_info.get("userName") or item.get("userName") or "Unknown"),
                        "clan_tag": str(clan_info.get("tag") or ""),
                        "battles": int(self._num(b_count, 0)),
                        "win_rate": round(self._num(wins_raw, 0.0), 2),
                        "avg_damage": round(self._num(dmg_raw, 0.0), 1),
                        "avg_frags": round(self._num(frags_raw, 0.0), 2),
                        "avg_xp": round(self._num(xp_raw, 0.0), 1),
                        "pr": int(round(pr_val)),
                    }
                )
            return parsed
        except Exception as exc:
            logger.warning("Yuyuko public ship.rank unavailable ({}): {}", url, exc)
            return None
