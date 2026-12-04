"""FastAPI routes only (skeleton ready for Phase 4 wiring)."""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import ORJSONResponse

from app.db import create_pool
from app.schemas import HealthResponse, OrderCreateRequest, QuoteRequest, RuleSetCreateRequest
from app.versions import VersionManager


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


@app.post("/rulesets", status_code=501)
async def create_ruleset(_body: RuleSetCreateRequest) -> None:
    raise HTTPException(status_code=501, detail="Not implemented yet (Phase 4)")


@app.post("/rulesets/{version}/publish", status_code=501)
async def publish_ruleset(version: int) -> None:
    raise HTTPException(status_code=501, detail=f"Not implemented yet (Phase 4): v{version}")


@app.post("/quotes", status_code=501)
async def create_quote(_body: QuoteRequest) -> None:
    raise HTTPException(status_code=501, detail="Not implemented yet (Phase 4)")


@app.get("/quotes/{quote_id}/replay", status_code=501)
async def get_quote_replay(quote_id: str) -> None:
    raise HTTPException(status_code=501, detail=f"Not implemented yet (Phase 4): {quote_id}")


@app.post("/orders", status_code=501)
async def create_order(_body: OrderCreateRequest) -> None:
    raise HTTPException(status_code=501, detail="Not implemented yet (Phase 4)")


@app.post("/orders/{order_id}/confirm", status_code=501)
async def post_confirm_order(order_id: str) -> None:
    raise HTTPException(status_code=501, detail=f"Not implemented yet (Phase 4): {order_id}")


@app.post("/orders/{order_id}/cancel", status_code=501)
async def post_cancel_order(order_id: str) -> None:
    raise HTTPException(status_code=501, detail=f"Not implemented yet (Phase 4): {order_id}")


@app.get("/orders/{order_id}/refund", status_code=501)
async def get_order_refund(order_id: str, lines: str = Query(...)) -> None:
    raise HTTPException(
        status_code=501,
        detail=f"Not implemented yet (Phase 4): {order_id} lines={lines}",
    )
