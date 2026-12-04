"""Quote pricing, persistence, and deterministic replay."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import uuid
import asyncpg

from app.engine.search import price_cart
from app.schemas import QuoteRequest
from app.versions import VersionManager


async def price_and_store_quote(
    pool: asyncpg.Pool,
    versions: VersionManager,
    req: QuoteRequest,
) -> dict[str, Any]:
    """Read active `(version, compiled)` once, price purely in memory, and persist quote."""
    active = versions.active
    if active is None:
        await versions.refresh_active()
        active = versions.active
    assert active is not None
    version, compiled = active

    at = req.at or datetime.now(timezone.utc)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    else:
        at = at.astimezone(timezone.utc)

    lines_list = [line.model_dump() for line in req.lines]
    cart = {"lines": lines_list}
    context = {
        "customer_id": req.customer_id,
        "branch_id": req.branch_id,
        "at": at.isoformat(),
        "visit_in_month": req.visit_in_month,
    }

    result = price_cart(cart, context, compiled)
    quote_id = f"Q-{uuid.uuid4().hex[:16]}"
    stored_request = {
        "customer_id": req.customer_id,
        "branch_id": req.branch_id,
        "at": at.isoformat(),
        "visit_in_month": req.visit_in_month,
        "lines": lines_list,
    }

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SET LOCAL synchronous_commit = off")
            await conn.execute(
                """
                INSERT INTO quotes (id, version, request, total_minor, result, trace_hash)
                VALUES ($1, $2, $3::jsonb, $4, $5::jsonb, $6)
                """,
                quote_id,
                version,
                stored_request,
                result["total_minor"],
                result,
                result["trace_hash"],
            )

    return {
        "quote_id": quote_id,
        "version": version,
        "raw_total_minor": result["raw_total_minor"],
        "total_discount_minor": result["total_discount_minor"],
        "total_minor": result["total_minor"],
        "lines": result["lines"],
        "trace": result["trace"],
        "trace_hash": result["trace_hash"],
    }


async def get_quote(pool: asyncpg.Pool, quote_id: str) -> dict[str, Any]:
    """Fetch a stored quote by ID."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id, version, request, total_minor, result, trace_hash, created_at FROM quotes WHERE id = $1",
            quote_id,
        )
    if row is None:
        raise KeyError(f"Quote {quote_id} not found")
    res = row["result"]
    return {
        "quote_id": row["id"],
        "version": int(row["version"]),
        "request": row["request"],
        "raw_total_minor": res["raw_total_minor"],
        "total_discount_minor": res["total_discount_minor"],
        "total_minor": int(row["total_minor"]),
        "lines": res["lines"],
        "trace": res["trace"],
        "trace_hash": str(row["trace_hash"]),
        "created_at": row["created_at"].isoformat(),
    }


async def replay_quote(pool: asyncpg.Pool, quote_id: str, versions: VersionManager) -> dict[str, Any]:
    """Reprice stored quote under its recorded version and compare totals + trace_hash."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT version, request, total_minor, result, trace_hash FROM quotes WHERE id = $1",
            quote_id,
        )
    if row is None:
        raise KeyError(f"Quote {quote_id} not found")

    version = int(row["version"])
    req_data = row["request"]
    orig_result = row["result"]
    orig_total = int(row["total_minor"])
    orig_hash = str(row["trace_hash"])

    compiled = await versions.get_version(version)
    cart = {"lines": req_data["lines"]}
    context = {
        "customer_id": req_data["customer_id"],
        "branch_id": req_data["branch_id"],
        "at": req_data["at"],
        "visit_in_month": req_data["visit_in_month"],
    }
    replayed = price_cart(cart, context, compiled)
    match = replayed["total_minor"] == orig_total and replayed["trace_hash"] == orig_hash

    return {
        "quote_id": quote_id,
        "version": version,
        "match": match,
        "original": orig_result,
        "replayed": replayed,
    }


async def simulate_ruleset(
    pool: asyncpg.Pool,
    versions: VersionManager,
    *,
    draft_version: int,
    days: int = 7,
    limit: int = 200,
) -> dict[str, Any]:
    """Reprice recent quotes/orders under `draft_version` without mutating state."""
    compiled = await versions.get_version(draft_version)
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, version, request, total_minor
            FROM quotes
            WHERE created_at >= now() - make_interval(days => $1)
            ORDER BY created_at DESC
            LIMIT $2
            """,
            days,
            limit,
        )

    baseline_sum = 0
    simulated_sum = 0
    diffs: list[dict[str, Any]] = []
    for row in rows:
        req_data = row["request"]
        orig_total = int(row["total_minor"])
        sim = price_cart(
            {"lines": req_data["lines"]},
            {
                "customer_id": req_data["customer_id"],
                "branch_id": req_data["branch_id"],
                "at": req_data["at"],
                "visit_in_month": req_data["visit_in_month"],
            },
            compiled,
        )
        sim_total = int(sim["total_minor"])
        baseline_sum += orig_total
        simulated_sum += sim_total
        if sim_total != orig_total:
            diffs.append({
                "quote_id": row["id"],
                "original_version": int(row["version"]),
                "original_total_minor": orig_total,
                "simulated_total_minor": sim_total,
                "delta_minor": sim_total - orig_total,
            })

    return {
        "draft_version": draft_version,
        "quotes_evaluated": len(rows),
        "baseline_total_minor": baseline_sum,
        "simulated_total_minor": simulated_sum,
        "delta_minor": simulated_sum - baseline_sum,
        "changed_quotes": len(diffs),
        "sample_diffs": diffs[:20],
    }
