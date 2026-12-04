"""Quote persistence and deterministic replay helpers (implemented in Phase 4)."""

from __future__ import annotations

from typing import Any
import asyncpg


async def create_and_store_quote(
    pool: asyncpg.Pool,
    version: int,
    request_payload: dict[str, Any],
    result: dict[str, Any],
) -> dict[str, Any]:
    raise NotImplementedError("Implement in Phase 4")


async def replay_quote(pool: asyncpg.Pool, quote_id: str, versions: Any) -> dict[str, Any]:
    raise NotImplementedError("Implement in Phase 4")
