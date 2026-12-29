"""Division sizes from replay battle results."""

from __future__ import annotations

from typing import Any


def division_size(rows: list[dict[str, Any]], account_id: int) -> int | None:
    """Division size (1-3) of a player; None when the replay does not say."""
    prebattle = next((r.get("prebattle_id") for r in rows if r.get("account_db_id") == account_id), None)
    if prebattle is None:
        return None
    if prebattle == 0:
        return 1
    return max(1, min(3, sum(1 for r in rows if r.get("prebattle_id") == prebattle)))
