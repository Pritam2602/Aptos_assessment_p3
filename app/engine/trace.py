"""Deterministic explanation trace builder and canonical SHA-256 trace hash."""

from __future__ import annotations

import hashlib
from typing import Any
import orjson


def build_trace(
    *,
    version: int,
    applied: list[dict[str, Any]],
    rejected: list[dict[str, Any]],
    search_status: str,
    nodes_visited: int,
) -> dict[str, Any]:
    """Build sorted, hash-seed-independent trace dict."""
    sorted_applied = sorted(
        applied,
        key=lambda item: (str(item["rule"]), tuple(str(u) for u in item.get("units", ()))),
    )
    sorted_rejected = sorted(
        rejected,
        key=lambda item: (str(item["rule"]), str(item["reason"])),
    )
    return {
        "applied": sorted_applied,
        "rejected": sorted_rejected,
        "version": version,
        "search": search_status,
        "nodes_visited": nodes_visited,
    }


def compute_trace_hash(result: dict[str, Any]) -> str:
    """Return canonical SHA-256 hex digest of the pricing result (excluding non-deterministic fields)."""
    canonical = {
        "version": result["version"],
        "raw_total_minor": result["raw_total_minor"],
        "total_discount_minor": result["total_discount_minor"],
        "total_minor": result["total_minor"],
        "lines": result["lines"],
        "trace": {
            "applied": result["trace"]["applied"],
            "rejected": result["trace"]["rejected"],
            "version": result["trace"]["version"],
            "search": result["trace"]["search"],
        },
    }
    encoded = orjson.dumps(canonical, option=orjson.OPT_SORT_KEYS)
    return hashlib.sha256(encoded).hexdigest()
