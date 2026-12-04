"""FastAPI routes only (thin HTTP layer delegating to versions, quotes, and claims)."""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
from typing import Any, AsyncIterator

import asyncpg
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import ORJSONResponse

from app.claims import ConflictError, cancel_order, compute_order_refund, confirm_order, get_order, redeem_quote
from app.db import create_pool
from app.quotes import get_quote, price_and_store_quote, replay_quote, simulate_ruleset
from app.schemas import HealthResponse, OrderCreateRequest, QuoteRequest, RuleSetCreateRequest, SimulateRequest
from app.versions import VersionManager, create_draft_ruleset, publish_ruleset


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.replica_id = os.environ.get("REPLICA_ID", "local")
    if os.environ.get("SKIP_DB", "0") == "1":
        app.state.pool = None
        app.state.versions = None
        yield
        return

    pool = await create_pool()
    versions = VersionManager(pool)
    await versions.start()
    app.state.pool = pool
    app.state.versions = versions
    try:
        yield
    finally:
        await versions.stop()
        await pool.close()


app = FastAPI(
    title="Aptos P3 Promotion & Pricing Engine",
    default_response_class=ORJSONResponse,
    lifespan=lifespan,
)


def _require_services() -> tuple[asyncpg.Pool, VersionManager]:
    pool: asyncpg.Pool | None = getattr(app.state, "pool", None)
    versions: VersionManager | None = getattr(app.state, "versions", None)
    if pool is None or versions is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return pool, versions


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    versions: VersionManager | None = getattr(app.state, "versions", None)
    active_ver: int | None = None
    if versions is not None and versions.active is not None:
        active_ver = versions.active[0]
    elif getattr(app.state, "pool", None) is not None:
        async with app.state.pool.acquire() as conn:
            val = await conn.fetchval("SELECT version FROM active_version WHERE id = 1")
            active_ver = int(val) if val is not None else None

    return HealthResponse(
        status="ok",
        replica=getattr(app.state, "replica_id", "local"),
        active_version=active_ver,
    )


@app.post("/rulesets", status_code=201)
async def post_ruleset(body: RuleSetCreateRequest) -> dict[str, Any]:
    pool, _ = _require_services()
    try:
        return await create_draft_ruleset(pool, body.rules, body.version)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(status_code=409, detail="Rule set version already exists") from exc


@app.post("/rulesets/{version}/publish")
async def post_publish_ruleset(version: int) -> dict[str, Any]:
    pool, versions = _require_services()
    try:
        return await publish_ruleset(pool, versions, version)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/quotes", status_code=201)
async def post_quote(body: QuoteRequest) -> dict[str, Any]:
    pool, versions = _require_services()
    return await price_and_store_quote(pool, versions, body)


@app.get("/quotes/{quote_id}")
async def get_quote_by_id(quote_id: str) -> dict[str, Any]:
    pool, _ = _require_services()
    try:
        return await get_quote(pool, quote_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/quotes/{quote_id}/replay")
async def get_quote_replay(quote_id: str) -> dict[str, Any]:
    pool, versions = _require_services()
    try:
        return await replay_quote(pool, quote_id, versions)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/orders", status_code=201)
async def post_order(body: OrderCreateRequest) -> dict[str, Any]:
    pool, versions = _require_services()
    try:
        return await redeem_quote(pool, body.quote_id, versions)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/orders/{order_id}")
async def get_order_by_id(order_id: str) -> dict[str, Any]:
    pool, _ = _require_services()
    try:
        return await get_order(pool, order_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/orders/{order_id}/confirm")
async def post_confirm_order(order_id: str) -> dict[str, Any]:
    pool, versions = _require_services()
    try:
        return await confirm_order(pool, order_id, versions)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/orders/{order_id}/cancel")
async def post_cancel_order(order_id: str) -> dict[str, Any]:
    pool, _ = _require_services()
    try:
        return await cancel_order(pool, order_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/orders/{order_id}/refund")
async def get_order_refund(order_id: str, lines: str = Query(...)) -> dict[str, Any]:
    pool, _ = _require_services()
    line_ids = [item.strip() for item in lines.split(",") if item.strip()]
    try:
        return await compute_order_refund(pool, order_id, line_ids)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/simulate")
async def post_simulate(body: SimulateRequest) -> dict[str, Any]:
    pool, versions = _require_services()
    try:
        return await simulate_ruleset(
            pool,
            versions,
            draft_version=body.draft_version,
            days=body.days,
            limit=body.limit,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
