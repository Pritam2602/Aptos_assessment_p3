"""Once-per-30-days promo claim reservation, confirm, cancel, and refund (Phase 4)."""

from __future__ import annotations

from typing import Any
import asyncpg


async def redeem_quote(
    pool: asyncpg.Pool,
    quote_id: str,
    versions: Any,
    hold_seconds: int = 900,
) -> dict[str, Any]:
    """Reserve limited offers in sorted rule_id order inside one DB transaction.

    Rolls back and reprices under quote.version (excluding lost rules) if any claim fails.
    """
    raise NotImplementedError("Implement in Phase 4")


async def confirm_order(pool: asyncpg.Pool, order_id: str) -> dict[str, Any]:
    """Consume reserved claims guarded by `AND order_id = $3 AND status = 'reserved'`."""
    raise NotImplementedError("Implement in Phase 4")


async def cancel_order(pool: asyncpg.Pool, order_id: str) -> dict[str, Any]:
    """Release reserved claims guarded by `AND order_id = $3 AND status = 'reserved'`."""
    raise NotImplementedError("Implement in Phase 4")
