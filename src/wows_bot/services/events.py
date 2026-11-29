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
            if is_control:
                # Guarantee revocation control frames are never dropped or evicted by a full queue
                while q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(event)
                continue
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # Drop oldest non-control message; preserve any pending revocation frame
                drained: list[dict[str, Any]] = []
                while not q.empty():
                    try:
                        drained.append(q.get_nowait())
                    except asyncio.QueueEmpty:
                        break
                controls = [m for m in drained if m.get("type") in ("account.revoked", "session.revoked")]
                others = [m for m in drained if m.get("type") not in ("account.revoked", "session.revoked")]
                if others:
                    others = others[1:]
                for m in [*controls, *others, event]:
                    with contextlib.suppress(asyncio.QueueFull):
                        q.put_nowait(m)

    def publish_all(self, event: dict[str, Any]) -> None:
        for acc_id in list(self._by_account.keys()):
            self.publish_to_account(acc_id, event)
