"""Compiled rule-set cache, LISTEN/NOTIFY subscriber, and 500 ms fallback poller."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import os
import asyncpg
import orjson

from app.engine.compile import CompiledRuleSet, compile_ruleset


class VersionManager:
    """Holds immutable `(version, CompiledRuleSet)` reference swapped atomically per worker."""

    def __init__(self, pool: asyncpg.Pool, max_cached: int = 32) -> None:
        self._pool = pool
        self._dsn = os.environ.get("DATABASE_URL", "postgresql://pricing:pricing@localhost:5432/pricing")
        self._max_cached = max_cached
        self._cache: OrderedDict[int, CompiledRuleSet] = OrderedDict()
        self._load_lock = asyncio.Lock()
        self.active: tuple[int, CompiledRuleSet] | None = None
        self._poll_interval = int(os.environ.get("POLL_INTERVAL_MS", "500")) / 1000.0
        self._notify_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._listen_conn: asyncpg.Connection | None = None

    async def start(self) -> None:
        """Load initial active version and start LISTEN + fallback poller."""
        await self.refresh_active()
        await self._ensure_listener()
        self._task = asyncio.create_task(self._watch_loop())

    async def stop(self) -> None:
        """Stop background watcher and close dedicated LISTEN connection."""
        self._stop_event.set()
        self._notify_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._listen_conn is not None and not self._listen_conn.is_closed():
            await self._listen_conn.close()

    def _on_notify(self, *_args: object) -> None:
        self._notify_event.set()

    async def _ensure_listener(self) -> None:
        if self._listen_conn is not None and not self._listen_conn.is_closed():
            return
        try:
            conn = await asyncpg.connect(self._dsn)
            await conn.add_listener("ruleset", self._on_notify)
            self._listen_conn = conn
        except Exception:
            self._listen_conn = None

    async def get_version(self, version: int) -> CompiledRuleSet:
        """Fetch and LRU-cache a specific historical version for replay/redeem."""
        cached = self._cache.get(version)
        if cached is not None:
            self._cache.move_to_end(version)
            return cached

        async with self._load_lock:
            cached = self._cache.get(version)
            if cached is not None:
                self._cache.move_to_end(version)
                return cached

            async with self._pool.acquire() as conn:
                row = await conn.fetchrow("SELECT rules FROM rule_sets WHERE version = $1", version)
            if row is None:
                raise KeyError(f"Rule set version {version} not found")

            compiled = compile_ruleset(version, row["rules"])
            self._cache[version] = compiled
            self._cache.move_to_end(version)
            while len(self._cache) > self._max_cached:
                self._cache.popitem(last=False)
            return compiled

    async def refresh_active(self) -> int | None:
        """Read `active_version` and compile/cache if needed; swap `self.active` atomically."""
        async with self._pool.acquire() as conn:
            val = await conn.fetchval("SELECT version FROM active_version WHERE id = 1")
        if val is None:
            return None
        version = int(val)
        if self.active is not None and self.active[0] == version:
            return version

        compiled = await self.get_version(version)
        self.active = (version, compiled)
        return version

    async def _watch_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._notify_event.wait(), timeout=self._poll_interval)
            except asyncio.TimeoutError:
                pass
            self._notify_event.clear()
            if self._stop_event.is_set():
                break
            try:
                await self._ensure_listener()
                await self.refresh_active()
            except Exception:
                # Keep worker alive; retry on next poll tick
                pass


async def create_draft_ruleset(
    pool: asyncpg.Pool,
    rules: list[dict],
    requested_version: int | None = None,
) -> dict:
    """Validate rules and persist an immutable draft version."""
    compile_ruleset(0, rules)  # validate eagerly
    checksum = hashlib.sha256(orjson.dumps(rules, option=orjson.OPT_SORT_KEYS)).hexdigest()

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(777001)")
            if requested_version is None:
                next_ver = await conn.fetchval("SELECT COALESCE(MAX(version), 0) + 1 FROM rule_sets")
                version = int(next_ver)
            else:
                version = requested_version
            await conn.execute(
                """
                INSERT INTO rule_sets (version, rules, checksum, status)
                VALUES ($1, $2::jsonb, $3, 'draft')
                """,
                version,
                rules,
                checksum,
            )

    return {
        "version": version,
        "checksum": checksum,
        "status": "draft",
        "rule_count": len(rules),
    }


async def publish_ruleset(pool: asyncpg.Pool, versions: VersionManager, version: int) -> dict:
    """Atomically publish `version`, update `active_version`, and emit `NOTIFY ruleset`."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT version FROM rule_sets WHERE version = $1 FOR UPDATE",
                version,
            )
            if row is None:
                raise KeyError(f"Rule set version {version} not found")
            await conn.execute(
                """
                UPDATE rule_sets
                SET status = 'published', published_at = COALESCE(published_at, now())
                WHERE version = $1
                """,
                version,
            )
            await conn.execute(
                "UPDATE active_version SET version = $1 WHERE id = 1",
                version,
            )
            await conn.execute("SELECT pg_notify('ruleset', $1::text)", str(version))

    await versions.refresh_active()
    return {"version": version, "status": "published"}
