"""Compiled rule-set cache, LISTEN/NOTIFY subscriber, and 500 ms fallback poller."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import os
import asyncpg

from app.engine.compile import CompiledRuleSet


class VersionManager:
    """Holds immutable `(version, CompiledRuleSet)` reference swapped atomically per worker."""

    def __init__(self, pool: asyncpg.Pool, max_cached: int = 32) -> None:
        self._pool = pool
        self._max_cached = max_cached
        self._cache: OrderedDict[int, CompiledRuleSet] = OrderedDict()
        self.active: tuple[int, CompiledRuleSet] | None = None
        self._poll_interval = int(os.environ.get("POLL_INTERVAL_MS", "500")) / 1000.0
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._listen_conn: asyncpg.Connection | None = None

    async def start(self) -> None:
        """Load initial active version and start LISTEN + fallback poller."""
        await self.refresh_active()
        self._task = asyncio.create_task(self._watch_loop())

    async def stop(self) -> None:
        """Stop background watcher and close dedicated LISTEN connection."""
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._listen_conn is not None and not self._listen_conn.is_closed():
            await self._listen_conn.close()

    async def refresh_active(self) -> int | None:
        """Read `active_version` and compile/cache if needed; swap `self.active` atomically."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow("SELECT version FROM active_version WHERE id = 1")
            if row is None:
                return None
            version = int(row["version"])
            if self.active is not None and self.active[0] == version:
                return version
            # Phase 4: compile rule_sets row and atomically replace self.active
            _ = version
            return version

    async def get_version(self, version: int) -> CompiledRuleSet:
        """Fetch and LRU-cache a specific historical version for replay/redeem."""
        raise NotImplementedError("Implement in Phase 4")

    async def _watch_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._poll_interval)
            except asyncio.TimeoutError:
                await self.refresh_active()
