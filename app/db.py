"""Postgres connection pool with orjson jsonb codecs."""

from __future__ import annotations

import os
import asyncpg
import orjson


def _jsonb_encoder(value: object) -> str:
    return orjson.dumps(value).decode("utf-8")


def _jsonb_decoder(raw: str) -> object:
    return orjson.loads(raw)


async def _init_connection(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb",
        encoder=_jsonb_encoder,
        decoder=_jsonb_decoder,
        schema="pg_catalog",
    )


async def create_pool() -> asyncpg.Pool:
    dsn = os.environ.get("DATABASE_URL", "postgresql://pricing:pricing@localhost:5432/pricing")
    min_size = int(os.environ.get("DB_POOL_MIN", "2"))
    max_size = int(os.environ.get("DB_POOL_MAX", "12"))
    return await asyncpg.create_pool(
        dsn=dsn,
        min_size=min_size,
        max_size=max_size,
        init=_init_connection,
    )
