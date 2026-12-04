"""Deterministic explanation trace builder and canonical SHA-256 trace hash (Phase 2)."""

from __future__ import annotations

from typing import Any


def build_trace(
    *,
    version: int,
    applied: list[dict[str, Any]],
    rejected: list[dict[str, Any]],
    search_status: str,
    nodes_visited: int,
) -> dict[str, Any]:
    """Build sorted, hash-seed-independent trace dict."""
    raise NotImplementedError("Implement in Phase 2")


def compute_trace_hash(result: dict[str, Any]) -> str:
    """Return canonical SHA-256 hex digest of pricing result."""
    raise NotImplementedError("Implement in Phase 2")
