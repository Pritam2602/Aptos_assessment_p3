"""Pydantic v2 API boundary schemas (used only at HTTP boundaries)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field


class CartLineIn(BaseModel):
    line_id: str
    sku: str
    category: str
    unit_price_minor: int = Field(ge=0)
    qty: int = Field(ge=1)


class QuoteRequest(BaseModel):
    customer_id: str
    branch_id: str
    at: datetime | None = None
    visit_in_month: int = Field(default=1, ge=1)
    lines: list[CartLineIn] = Field(min_length=1)


class RuleSetCreateRequest(BaseModel):
    version: int | None = Field(default=None, ge=1)
    rules: list[dict[str, Any]]


class OrderCreateRequest(BaseModel):
    quote_id: str


class SimulateRequest(BaseModel):
    draft_version: int = Field(ge=1)
    days: int = Field(default=7, ge=1, le=90)
    limit: int = Field(default=200, ge=1, le=1000)


class HealthResponse(BaseModel):
    status: Literal["ok"]
    replica: str
    active_version: int | None = None
