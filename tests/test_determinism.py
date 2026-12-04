"""Determinism tests: 1,000 runs and PYTHONHASHSEED=1 vs =2 produce one trace hash."""

from __future__ import annotations

import os
import subprocess
import sys

from app.engine.compile import compile_ruleset
from app.engine.search import price_cart

RULES = [
    {"id": "R-A", "type": "fixed_off", "target": {"categories": ["apparel"]}, "params": {"off_minor": 500}, "group": "G", "priority": 10},
    {"id": "R-B", "type": "fixed_off", "target": {"categories": ["apparel"]}, "params": {"off_minor": 500}, "group": "G", "priority": 10},
    {"id": "R-BND", "type": "bundle", "params": {"components": [{"target": {"skus": ["S1"]}}, {"target": {"skus": ["S2"]}}], "price_minor": 2400}, "priority": 8},
    {"id": "R-ORD", "type": "order_threshold", "params": {"min_spend_minor": 2000, "off_minor": 300}, "priority": 5},
]
CART = {
    "lines": [
        {"line_id": "L1", "sku": "S1", "category": "apparel", "unit_price_minor": 1500, "qty": 2},
        {"line_id": "L2", "sku": "S2", "category": "apparel", "unit_price_minor": 1500, "qty": 1},
        {"line_id": "L3", "sku": "S3", "category": "acc", "unit_price_minor": 1000, "qty": 1},
    ]
}
CTX = {"branch_id": "B1", "at": "2026-12-04T12:00:00Z", "visit_in_month": 1}


def test_1000_runs_identical_trace_hash() -> None:
    rs = compile_ruleset(7, RULES)
    hashes = {price_cart(CART, CTX, rs)["trace_hash"] for _ in range(1000)}
    assert len(hashes) == 1


def test_pythonhashseed_invariance() -> None:
    snippet = (
        "import json; "
        "from app.engine.compile import compile_ruleset; "
        "from app.engine.search import price_cart; "
        f"rs = compile_ruleset(7, {RULES!r}); "
        f"res = price_cart({CART!r}, {CTX!r}, rs); "
        "print(res['trace_hash'])"
    )
    hashes = []
    for seed in ("1", "2"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        out = subprocess.check_output([sys.executable, "-c", snippet], env=env, text=True).strip()
        hashes.append(out)
    assert hashes[0] == hashes[1] and len(hashes[0]) == 64
