"""Unit tests for the pure pricing engine against worked examples and oracle."""

from __future__ import annotations

from datetime import datetime, timezone

from app.engine.compile import compile_ruleset
from app.engine.money import refund_for_lines
from app.engine.search import price_cart
from harness.greedy import greedy_total
from harness.oracle import oracle_best_total

CTX = {"branch_id": "B1", "at": "2026-12-04T10:00:00Z", "visit_in_month": 1}


def _assert_line_sum_invariant(result: dict) -> None:
    line_sum = sum(line["total_discount_minor"] for line in result["lines"])
    assert line_sum == result["total_discount_minor"]
    assert sum(line["final_minor"] for line in result["lines"]) == result["total_minor"]
    assert result["raw_total_minor"] - result["total_discount_minor"] == result["total_minor"]
    for line in result["lines"]:
        assert 0 <= line["total_discount_minor"] <= line["raw_minor"]
        assert line["final_minor"] >= 0


def test_worked_example_greedy_is_wrong() -> None:
    rs = compile_ruleset(
        12,
        [
            {
                "id": "X",
                "type": "bxgy",
                "params": {
                    "buy": {"target": {"categories": ["shirts"]}, "qty": 2},
                    "get": {"target": {"categories": ["caps"]}, "qty": 1},
                },
                "priority": 10,
            },
            {
                "id": "Y",
                "type": "percent_off",
                "target": {"categories": ["shirts"]},
                "params": {"percent_bp": 4000},
                "priority": 5,
            },
        ],
    )
    cart = {
        "lines": [
            {"line_id": "shirt", "sku": "SHIRT-1", "category": "shirts", "unit_price_minor": 2000, "qty": 2},
            {"line_id": "cap", "sku": "CAP-1", "category": "caps", "unit_price_minor": 1000, "qty": 1},
        ]
    }
    res = price_cart(cart, CTX, rs)
    assert res["total_minor"] == 3400
    assert oracle_best_total(cart, CTX, rs) == 3400
    assert greedy_total(cart, CTX, rs) == 4000
    assert res["trace"]["version"] == 12
    assert res["trace"]["applied"] == [{"rule": "Y", "units": ["shirt#1", "shirt#2"], "saving": 1600}]
    assert {"rule": "X", "reason": "worse_total"} in res["trace"]["rejected"]
    _assert_line_sum_invariant(res)


def test_worked_example_exclusivity_group() -> None:
    rs = compile_ruleset(
        1,
        [
            {"id": "P", "type": "percent_off", "target": {"skus": ["SKU1"]}, "params": {"percent_bp": 1000}, "group": "G", "priority": 10},
            {"id": "Q", "type": "percent_off", "target": {"skus": ["SKU1"]}, "params": {"percent_bp": 1500}, "group": "G", "priority": 5},
        ],
    )
    cart = {"lines": [{"line_id": "L1", "sku": "SKU1", "category": "cat", "unit_price_minor": 2000, "qty": 1}]}
    res = price_cart(cart, CTX, rs)
    assert res["total_minor"] == 1700
    assert {"rule": "P", "reason": "exclusive_with:Q"} in res["trace"]["rejected"]
    _assert_line_sum_invariant(res)


def test_worked_example_tie_break_priority_then_id() -> None:
    rs = compile_ruleset(
        1,
        [
            {"id": "R-LOW-PRIO", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 500}, "group": "G", "priority": 5},
            {"id": "R-B", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 500}, "group": "G", "priority": 10},
            {"id": "R-A", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 500}, "group": "G", "priority": 10},
        ],
    )
    cart = {"lines": [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 1}]}
    res = price_cart(cart, CTX, rs)
    assert res["total_minor"] == 500
    assert [a["rule"] for a in res["trace"]["applied"]] == ["R-A"]


def test_worked_example_exact_spread_and_partial_return() -> None:
    rs = compile_ruleset(
        1,
        [{"id": "ORD10", "type": "order_threshold", "params": {"min_spend_minor": 3000, "off_minor": 1000}}],
    )
    cart = {
        "lines": [
            {"line_id": "L1", "sku": "S1", "category": "c", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L2", "sku": "S2", "category": "c", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L3", "sku": "S3", "category": "c", "unit_price_minor": 1000, "qty": 1},
        ]
    }
    res = price_cart(cart, CTX, rs)
    assert [l["total_discount_minor"] for l in res["lines"]] == [333, 333, 334]
    assert res["total_minor"] == 2000
    assert refund_for_lines([res["lines"][2]["raw_minor"]], [res["lines"][2]["total_discount_minor"]]) == 666
    _assert_line_sum_invariant(res)


def test_excluded_customer_limit_and_conditions() -> None:
    rs = compile_ruleset(
        1,
        [
            {
                "id": "R-LIM",
                "type": "fixed_off",
                "target": {"skus": ["A"]},
                "params": {"off_minor": 500},
                "limit": {"per_customer_days": 30},
            },
            {
                "id": "R-VISIT3",
                "type": "fixed_off",
                "target": {"skus": ["A"]},
                "params": {"off_minor": 300},
                "conditions": {"nth_visit_in_month": 3, "branches": ["B1"]},
            },
        ],
    )
    cart = {"lines": [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 1}]}
    res = price_cart(cart, {"branch_id": "B1", "at": datetime(2026, 12, 4, tzinfo=timezone.utc), "visit_in_month": 3}, rs, excluded_rules=frozenset({"R-LIM"}))
    assert res["total_minor"] == 700
    assert {"rule": "R-LIM", "reason": "customer_limit_used"} in res["trace"]["rejected"]
    assert [a["rule"] for a in res["trace"]["applied"]] == ["R-VISIT3"]


def test_all_eight_greedy_loser_cases() -> None:
    cases = [
        # Case 1
        (
            [
                {"id": "R-BXGY", "type": "bxgy", "params": {"buy": {"target": {"categories": ["shirts"]}, "qty": 2}, "get": {"target": {"categories": ["caps"]}, "qty": 1}}, "priority": 10},
                {"id": "R-SHIRT40", "type": "percent_off", "target": {"categories": ["shirts"]}, "params": {"percent_bp": 4000}, "priority": 5},
            ],
            [
                {"line_id": "L1", "sku": "SHIRT", "category": "shirts", "unit_price_minor": 2000, "qty": 2},
                {"line_id": "L2", "sku": "CAP", "category": "caps", "unit_price_minor": 1000, "qty": 1},
            ],
            3400,
        ),
        # Case 2: threshold skip
        (
            [
                {"id": "R-JACKET20", "type": "percent_off", "target": {"skus": ["JKT"]}, "params": {"percent_bp": 2000}},
                {"id": "R-SAVE30", "type": "order_threshold", "params": {"min_spend_minor": 9000, "off_minor": 3000}},
            ],
            [{"line_id": "L1", "sku": "JKT", "category": "outer", "unit_price_minor": 10000, "qty": 1}],
            7000,
        ),
        # Case 3: partial unit downgrade to hit threshold
        (
            [
                {"id": "R-JEANS30", "type": "percent_off", "target": {"skus": ["JEANS"]}, "params": {"percent_bp": 3000}},
                {"id": "R-ORDER25", "type": "order_threshold", "params": {"min_spend_minor": 8500, "off_minor": 2500}},
            ],
            [{"line_id": "L1", "sku": "JEANS", "category": "pants", "unit_price_minor": 5000, "qty": 2}],
            6000,
        ),
        # Case 4: bundle vs bxgy + fixed_off
        (
            [
                {"id": "R-MEAL", "type": "bundle", "params": {"components": [{"target": {"skus": ["BRG"]}}, {"target": {"skus": ["FRS"]}}, {"target": {"skus": ["DRK"]}}], "price_minor": 1600}},
                {"id": "R-BURGER400", "type": "fixed_off", "target": {"skus": ["BRG"]}, "params": {"off_minor": 400}},
                {"id": "R-SNACK", "type": "bxgy", "params": {"buy": {"target": {"skus": ["FRS"]}, "qty": 1}, "get": {"target": {"skus": ["DRK"]}, "qty": 1}}},
            ],
            [
                {"line_id": "L1", "sku": "BRG", "category": "food", "unit_price_minor": 1200, "qty": 1},
                {"line_id": "L2", "sku": "FRS", "category": "food", "unit_price_minor": 500, "qty": 1},
                {"line_id": "L3", "sku": "DRK", "category": "drink", "unit_price_minor": 400, "qty": 1},
            ],
            1300,
        ),
        # Case 5: competing bundles
        (
            [
                {"id": "R-B1", "type": "bundle", "params": {"components": [{"target": {"skus": ["LAP"]}}, {"target": {"skus": ["MOU"]}}], "price_minor": 48000}},
                {"id": "R-B2", "type": "bundle", "params": {"components": [{"target": {"skus": ["LAP"]}}, {"target": {"skus": ["BAG"]}}], "price_minor": 49500}},
                {"id": "R-MOUSE50", "type": "percent_off", "target": {"skus": ["MOU"]}, "params": {"percent_bp": 5000}},
            ],
            [
                {"line_id": "L1", "sku": "LAP", "category": "tech", "unit_price_minor": 50000, "qty": 1},
                {"line_id": "L2", "sku": "MOU", "category": "tech", "unit_price_minor": 3000, "qty": 1},
                {"line_id": "L3", "sku": "BAG", "category": "acc", "unit_price_minor": 4000, "qty": 1},
            ],
            51000,
        ),
        # Case 6: bxgy vs fixed_off on buy units
        (
            [
                {"id": "R-B2G1", "type": "bxgy", "params": {"buy": {"target": {"skus": ["COF"]}, "qty": 2}, "get": {"target": {"skus": ["PST"]}, "qty": 1}}},
                {"id": "R-COFFEE250", "type": "fixed_off", "target": {"skus": ["COF"]}, "params": {"off_minor": 250}},
            ],
            [
                {"line_id": "L1", "sku": "COF", "category": "cafe", "unit_price_minor": 600, "qty": 2},
                {"line_id": "L2", "sku": "PST", "category": "cafe", "unit_price_minor": 400, "qty": 1},
            ],
            1100,
        ),
        # Case 7: exclusivity group cascade
        (
            [
                {"id": "R-G1-A", "type": "bundle", "group": "g1", "params": {"components": [{"target": {"skus": ["SHIRT"]}}, {"target": {"skus": ["TIE"]}}], "price_minor": 3600}},
                {"id": "R-G1-B", "type": "percent_off", "group": "g1", "target": {"skus": ["SHIRT"]}, "params": {"percent_bp": 2500}},
                {"id": "R-TIE600", "type": "fixed_off", "target": {"skus": ["TIE"]}, "params": {"off_minor": 600}},
            ],
            [
                {"line_id": "L1", "sku": "SHIRT", "category": "apparel", "unit_price_minor": 3000, "qty": 1},
                {"line_id": "L2", "sku": "TIE", "category": "apparel", "unit_price_minor": 1500, "qty": 1},
            ],
            3150,
        ),
        # Case 8: bxgy same-category mixed prices
        (
            [
                {"id": "R-SHIRT-B2G1", "type": "bxgy", "params": {"buy": {"target": {"categories": ["shirts"]}, "qty": 2}, "get": {"target": {"categories": ["shirts"]}, "qty": 1}}},
                {"id": "R-A25", "type": "percent_off", "target": {"skus": ["SHIRT-A"]}, "params": {"percent_bp": 2500}},
            ],
            [
                {"line_id": "L1", "sku": "SHIRT-A", "category": "shirts", "unit_price_minor": 3000, "qty": 2},
                {"line_id": "L2", "sku": "SHIRT-B", "category": "shirts", "unit_price_minor": 1000, "qty": 2},
            ],
            6250,
        ),
    ]

    for idx, (rules, lines, expected_total) in enumerate(cases, start=1):
        rs = compile_ruleset(1, rules)
        cart = {"lines": lines}
        res = price_cart(cart, CTX, rs)
        oracle = oracle_best_total(cart, CTX, rs)
        greedy = greedy_total(cart, CTX, rs)
        assert res["total_minor"] == expected_total, f"Case {idx}: got {res['total_minor']}"
        assert oracle == expected_total, f"Case {idx} oracle mismatch: {oracle}"
        assert greedy > expected_total, f"Case {idx} greedy ({greedy}) should lose to {expected_total}"
        _assert_line_sum_invariant(res)


def test_bundle_spread_and_stackable_rules() -> None:
    rs = compile_ruleset(
        1,
        [
            {
                "id": "R-BND",
                "type": "bundle",
                "params": {"components": [{"target": {"skus": ["A"]}}, {"target": {"skus": ["B"]}}], "price_minor": 1500},
            },
            {
                "id": "R-VIP",
                "type": "percent_off",
                "target": {"skus": ["C"]},
                "params": {"percent_bp": 1000},
                "stackable": True,
            },
            {
                "id": "R-C200",
                "type": "fixed_off",
                "target": {"skus": ["C"]},
                "params": {"off_minor": 200},
                "stackable": False,
            },
        ],
    )
    cart = {
        "lines": [
            {"line_id": "L1", "sku": "A", "category": "x", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L2", "sku": "B", "category": "x", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L3", "sku": "C", "category": "x", "unit_price_minor": 1000, "qty": 1},
        ]
    }
    res = price_cart(cart, CTX, rs)
    # Bundle saves 500 across A(1000) and B(1000) -> 250 each; C gets 200 + 100 = 300 -> total saving 800
    assert res["total_minor"] == 2200
    assert res["lines"][0]["bundle_discount_minor"] == 250
    assert res["lines"][1]["bundle_discount_minor"] == 250
    assert res["lines"][2]["item_discount_minor"] == 300
    _assert_line_sum_invariant(res)


def test_zero_price_line_and_duplicate_sku_lines_and_order_percent() -> None:
    rs = compile_ruleset(
        1,
        [
            {"id": "R-ORD-PCT", "type": "order_threshold", "params": {"min_spend_minor": 2000, "percent_bp": 1000}},
            {"id": "R-BXGY", "type": "bxgy", "params": {"buy": {"target": {"skus": ["SHIRT"]}, "qty": 2}, "get": {"target": {"skus": ["CAP"]}, "qty": 1}}},
        ],
    )
    cart = {
        "lines": [
            {"line_id": "L1", "sku": "SHIRT", "category": "apparel", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L2", "sku": "SHIRT", "category": "apparel", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L3", "sku": "CAP", "category": "acc", "unit_price_minor": 500, "qty": 1},
            {"line_id": "L4", "sku": "FREEBIE", "category": "promo", "unit_price_minor": 0, "qty": 2},
        ]
    }
    res = price_cart(cart, CTX, rs)
    # Raw = 2500; BXGY saves 500 -> post-item = 2000 >= 2000; 10% order saves 200 -> total = 1800
    assert res["total_minor"] == 1800
    assert res["lines"][3]["total_discount_minor"] == 0
    _assert_line_sum_invariant(res)
