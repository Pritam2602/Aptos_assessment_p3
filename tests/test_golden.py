"""Golden 40-cart test pack verification (one test case per file in harness/golden/)."""

from __future__ import annotations

import json
from pathlib import Path
import time
import pytest

from app.engine.compile import compile_ruleset
from app.engine.search import price_cart
from harness.greedy import greedy_total

GOLDEN_DIR = Path(__file__).resolve().parent.parent / "harness" / "golden"
GOLDEN_FILES = sorted(GOLDEN_DIR.glob("cart_*.json"))


@pytest.mark.parametrize("golden_path", GOLDEN_FILES, ids=lambda p: p.stem)
def test_golden_cart(golden_path: Path) -> None:
    data = json.loads(golden_path.read_text(encoding="utf-8"))
    rs = compile_ruleset(1, data["rules"])
    excluded = frozenset(data.get("excluded_rules", []))

    t0 = time.perf_counter()
    res = price_cart(data["cart"], data["context"], rs, excluded_rules=excluded)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert res["total_minor"] == data["expected_total_minor"], f"{data['name']}: got {res['total_minor']}"
    assert res["trace"]["search"] == "exact", f"{data['name']} was truncated"
    assert sum(line["total_discount_minor"] for line in res["lines"]) == res["total_discount_minor"]
    assert res["raw_total_minor"] - res["total_discount_minor"] == res["total_minor"]
    assert elapsed_ms < 50.0, f"{data['name']} took {elapsed_ms:.2f} ms"

    greedy = greedy_total(data["cart"], data["context"], rs, excluded_rules=excluded)
    if data["greedy_should_lose"]:
        assert greedy > data["expected_total_minor"], f"{data['name']}: greedy={greedy} did not lose"
    else:
        assert greedy == data["expected_total_minor"], f"{data['name']}: greedy={greedy} differed unexpectedly"


def test_golden_pack_has_40_carts_and_8_greedy_losers() -> None:
    assert len(GOLDEN_FILES) == 40
    losers = [
        p.stem for p in GOLDEN_FILES
        if json.loads(p.read_text(encoding="utf-8"))["greedy_should_lose"]
    ]
    assert len(losers) == 8
