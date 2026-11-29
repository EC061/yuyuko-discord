"""Lightweight in-process pub/sub event bus for WebSocket real-time updates."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any


class EventBus:
    """Routes live radar, post-game, and battle-feed events to connected WebSocket clients."""

    def __init__(self, max_queue_size: int = 128) -> None:
        self._max_queue_size = max_queue_size
        self._by_account: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}

    @asynccontextmanager
    async def subscribe(self, account_id: str) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        bucket = self._by_account.setdefault(account_id, set())
        bucket.add(q)
        try:
            yield q
        finally:
            bucket.discard(q)
            if not bucket:
                self._by_account.pop(account_id, None)

    def publish_to_account(self, account_id: str, event: dict[str, Any]) -> None:
        queues = self._by_account.get(account_id)
        if not queues:
            return
        is_control = event.get("type") in ("account.revoked", "session.revoked")
        for q in list(queues):
            if not is_control:
                try:
                    q.put_nowait(event)
                    continue
                except asyncio.QueueFull:
                    pass

            # Drain and repack so control frames are ALWAYS prioritized, deduplicated,
            # and never evicted by either normal events or subsequent control frames.
            drained: list[dict[str, Any]] = []
            while not q.empty():
                try:
                    drained.append(q.get_nowait())
                except asyncio.QueueEmpty:
                    break
            controls: list[dict[str, Any]] = []
            seen_controls: set[tuple[Any, Any]] = set()
            others: list[dict[str, Any]] = []
            for m in (*drained, event):
                if m.get("type") in ("account.revoked", "session.revoked"):
                    key = (m.get("type"), m.get("family_id"))
                    if key not in seen_controls:
                        seen_controls.add(key)
                        controls.append(m)
                else:
                    others.append(m)

            max_others = max(0, self._max_queue_size - len(controls))
            if len(others) > max_others:
                others = others[-max_others:] if max_others > 0 else []
            for m in (*controls, *others):
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(m)

    def publish_all(self, event: dict[str, Any]) -> None:
        for acc_id in list(self._by_account.keys()):
            self.publish_to_account(acc_id, event)
