"""Once-per-30-days promo claim reservation, confirm, cancel, and refund."""

from __future__ import annotations

import os
from typing import Any
import uuid
import asyncpg

from app.engine.money import refund_for_lines
from app.engine.search import price_cart
from app.versions import VersionManager


class _ClaimLost(Exception):
    def __init__(self, rule_id: str) -> None:
        super().__init__(rule_id)
        self.rule_id = rule_id


class ConflictError(Exception):
    pass


_CLAIM_UPSERT_SQL = """
INSERT INTO promo_claims (customer_id, rule_id, status, order_id, claimed_at, hold_until)
VALUES ($1, $2, 'reserved', $3, now(), now() + make_interval(secs => $4))
ON CONFLICT (customer_id, rule_id) DO UPDATE
  SET status = 'reserved',
      order_id = EXCLUDED.order_id,
      claimed_at = EXCLUDED.claimed_at,
      hold_until = EXCLUDED.hold_until
  WHERE promo_claims.status = 'released'
     OR (promo_claims.status = 'reserved' AND promo_claims.hold_until < now())
     OR (promo_claims.status = 'consumed' AND promo_claims.claimed_at < now() - make_interval(days => $5))
RETURNING order_id;
"""


async def redeem_quote(
    pool: asyncpg.Pool,
    quote_id: str,
    versions: VersionManager,
    hold_seconds: int | None = None,
) -> dict[str, Any]:
    """Reserve limited offers in sorted rule_id order inside one DB transaction.

    Rolls back and reprices under `quote.version` (excluding lost rules) if any claim fails.
    """
    if hold_seconds is None:
        hold_seconds = int(os.environ.get("HOLD_SECONDS", "900"))

    async with pool.acquire() as conn:
        quote_row = await conn.fetchrow(
            "SELECT version, request, result FROM quotes WHERE id = $1",
            quote_id,
        )
        if quote_row is None:
            raise KeyError(f"Quote {quote_id} not found")

        existing = await conn.fetchrow("SELECT id FROM orders WHERE quote_id = $1", quote_id)
        if existing is not None:
            raise ConflictError(f"Quote {quote_id} already redeemed as {existing['id']}")

        version = int(quote_row["version"])
        req_data = quote_row["request"]
        customer_id = str(req_data["customer_id"])
        compiled = await versions.get_version(version)

        order_id = f"ORD-{uuid.uuid4().hex[:16]}"
        excluded: set[str] = set()
        cur_result = quote_row["result"]

        cart = {"lines": req_data["lines"]}
        context = {
            "customer_id": customer_id,
            "branch_id": req_data["branch_id"],
            "at": req_data["at"],
            "visit_in_month": req_data["visit_in_month"],
        }

        while True:
            limited_rules = sorted(
                (
                    entry["rule"]
                    for entry in cur_result["trace"]["applied"]
                    if compiled.rules_by_id[entry["rule"]].per_customer_days is not None
                )
            )
            try:
                async with conn.transaction():
                    for rule_id in limited_rules:
                        days = int(compiled.rules_by_id[rule_id].per_customer_days or 30)
                        claimed = await conn.fetchval(
                            _CLAIM_UPSERT_SQL,
                            customer_id,
                            rule_id,
                            order_id,
                            hold_seconds,
                            days,
                        )
                        if claimed is None:
                            raise _ClaimLost(rule_id)

                    await conn.execute(
                        """
                        INSERT INTO orders (id, quote_id, customer_id, version, status, total_minor, result)
                        VALUES ($1, $2, $3, $4, 'reserved', $5, $6::jsonb)
                        """,
                        order_id,
                        quote_id,
                        customer_id,
                        version,
                        cur_result["total_minor"],
                        cur_result,
                    )
                break
            except _ClaimLost as lost:
                excluded.add(lost.rule_id)
                cur_result = price_cart(
                    cart,
                    context,
                    compiled,
                    excluded_rules=frozenset(excluded),
                )
            except asyncpg.UniqueViolationError as exc:
                raise ConflictError(f"Quote {quote_id} already redeemed") from exc

    return {
        "order_id": order_id,
        "quote_id": quote_id,
        "customer_id": customer_id,
        "version": version,
        "status": "reserved",
        "raw_total_minor": cur_result["raw_total_minor"],
        "total_discount_minor": cur_result["total_discount_minor"],
        "total_minor": cur_result["total_minor"],
        "lines": cur_result["lines"],
        "trace": cur_result["trace"],
        "trace_hash": cur_result["trace_hash"],
    }


async def get_order(pool: asyncpg.Pool, order_id: str) -> dict[str, Any]:
    """Fetch a stored order by ID."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id, quote_id, customer_id, version, status, total_minor, result, created_at, updated_at FROM orders WHERE id = $1",
            order_id,
        )
    if row is None:
        raise KeyError(f"Order {order_id} not found")
    res = row["result"]
    return {
        "order_id": row["id"],
        "quote_id": row["quote_id"],
        "customer_id": row["customer_id"],
        "version": int(row["version"]),
        "status": row["status"],
        "raw_total_minor": res["raw_total_minor"],
        "total_discount_minor": res["total_discount_minor"],
        "total_minor": int(row["total_minor"]),
        "lines": res["lines"],
        "trace": res["trace"],
        "trace_hash": res["trace_hash"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


async def confirm_order(pool: asyncpg.Pool, order_id: str, versions: VersionManager) -> dict[str, Any]:
    """Consume reserved claims guarded by `AND order_id = $3 AND status = 'reserved'`."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT id, customer_id, version, status, result FROM orders WHERE id = $1 FOR UPDATE",
                order_id,
            )
            if row is None:
                raise KeyError(f"Order {order_id} not found")
            if row["status"] == "confirmed":
                return {"order_id": order_id, "status": "confirmed"}
            if row["status"] == "cancelled":
                raise ConflictError(f"Order {order_id} was cancelled")

            compiled = await versions.get_version(int(row["version"]))
            expected_limited = sorted(
                entry["rule"]
                for entry in row["result"]["trace"]["applied"]
                if compiled.rules_by_id[entry["rule"]].per_customer_days is not None
            )

            if expected_limited:
                updated_rows = await conn.fetch(
                    """
                    UPDATE promo_claims
                    SET status = 'consumed', claimed_at = now()
                    WHERE customer_id = $1
                      AND rule_id = ANY($2::text[])
                      AND order_id = $3
                      AND status = 'reserved'
                      AND hold_until >= now()
                    RETURNING rule_id
                    """,
                    row["customer_id"],
                    expected_limited,
                    order_id,
                )
                if len(updated_rows) != len(expected_limited):
                    raise ConflictError(f"Order {order_id} promo hold expired or claimed elsewhere")

            await conn.execute(
                "UPDATE orders SET status = 'confirmed', updated_at = now() WHERE id = $1",
                order_id,
            )

    return {"order_id": order_id, "status": "confirmed"}


async def cancel_order(pool: asyncpg.Pool, order_id: str) -> dict[str, Any]:
    """Release reserved claims guarded by `AND order_id = $1 AND status = 'reserved'`."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT id, status FROM orders WHERE id = $1 FOR UPDATE",
                order_id,
            )
            if row is None:
                raise KeyError(f"Order {order_id} not found")
            if row["status"] == "confirmed":
                raise ConflictError(f"Order {order_id} is already confirmed")
            if row["status"] == "cancelled":
                return {"order_id": order_id, "status": "cancelled"}

            await conn.execute(
                """
                UPDATE promo_claims
                SET status = 'released'
                WHERE order_id = $1 AND status = 'reserved'
                """,
                order_id,
            )
            await conn.execute(
                "UPDATE orders SET status = 'cancelled', updated_at = now() WHERE id = $1",
                order_id,
            )

    return {"order_id": order_id, "status": "cancelled"}


async def compute_order_refund(pool: asyncpg.Pool, order_id: str, line_ids: list[str]) -> dict[str, Any]:
    """Compute exact integer refund amount for returned line IDs on an order."""
    if not line_ids:
        raise ValueError("At least one line_id is required")
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT id, result FROM orders WHERE id = $1", order_id)
    if row is None:
        raise KeyError(f"Order {order_id} not found")

    by_line_id = {line["line_id"]: line for line in row["result"]["lines"]}
    amounts: list[int] = []
    discounts: list[int] = []
    seen: set[str] = set()
    for lid in line_ids:
        if lid in seen:
            raise ValueError(f"Duplicate line_id {lid!r}")
        if lid not in by_line_id:
            raise KeyError(f"Line {lid!r} not found in order {order_id}")
        seen.add(lid)
        line = by_line_id[lid]
        amounts.append(int(line["raw_minor"]))
        discounts.append(int(line["total_discount_minor"]))

    refund_minor = refund_for_lines(amounts, discounts)
    return {
        "order_id": order_id,
        "lines": line_ids,
        "refund_minor": refund_minor,
    }
