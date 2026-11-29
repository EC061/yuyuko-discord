"""Lightweight in-process pub/sub event bus for WebSocket real-time updates."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

CONTROL_EVENT_TYPES = frozenset({"account.revoked", "session.revoked"})


class EventSubscription:
    """Lossless-control, bounded-data subscription queue for a single WebSocket client."""

    def __init__(self, max_data_size: int = 128) -> None:
        self._controls: deque[dict[str, Any]] = deque()
        self._seen_controls: set[tuple[Any, Any]] = set()
        self._data: deque[dict[str, Any]] = deque(maxlen=max(1, max_data_size))
        self._ready = asyncio.Event()

    def push(self, event: dict[str, Any]) -> None:
        if event.get("type") in CONTROL_EVENT_TYPES:
            key = (event.get("type"), event.get("family_id"))
            if key not in self._seen_controls:
                self._seen_controls.add(key)
                self._controls.append(event)
        else:
            self._data.append(event)
        self._ready.set()

    def empty(self) -> bool:
        return not self._controls and not self._data

    def get_nowait(self) -> dict[str, Any]:
        if self._controls:
            ev = self._controls.popleft()
            self._seen_controls.discard((ev.get("type"), ev.get("family_id")))
            if self.empty():
                self._ready.clear()
            return ev
        if self._data:
            ev = self._data.popleft()
            if self.empty():
                self._ready.clear()
            return ev
        raise asyncio.QueueEmpty

    async def get(self) -> dict[str, Any]:
        while True:
            try:
                return self.get_nowait()
            except asyncio.QueueEmpty:
                self._ready.clear()
                await self._ready.wait()


class EventBus:
    """Routes live radar, post-game, and battle-feed events to connected WebSocket clients."""

    def __init__(self, max_queue_size: int = 128) -> None:
        self._max_queue_size = max_queue_size
        self._by_account: dict[str, set[EventSubscription]] = {}

    @asynccontextmanager
    async def subscribe(self, account_id: str) -> AsyncIterator[EventSubscription]:
        sub = EventSubscription(max_data_size=self._max_queue_size)
        bucket = self._by_account.setdefault(account_id, set())
        bucket.add(sub)
        try:
            yield sub
        finally:
            bucket.discard(sub)
            if not bucket:
                self._by_account.pop(account_id, None)

    def publish_to_account(self, account_id: str, event: dict[str, Any]) -> None:
        subs = self._by_account.get(account_id)
        if not subs:
            return
        for sub in list(subs):
            sub.push(event)

    def publish_all(self, event: dict[str, Any]) -> None:
        for acc_id in list(self._by_account.keys()):
            self.publish_to_account(acc_id, event)
