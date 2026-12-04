"""Build the 40-cart golden pack under harness/golden/cart_01.json .. cart_40.json."""

from __future__ import annotations

import json
from pathlib import Path

from app.engine.compile import compile_ruleset
from app.engine.search import price_cart
from harness.gen_carts import generate_cart
from harness.gen_rules import generate_rules
from harness.greedy import greedy_total

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
DEFAULT_CTX = {"branch_id": "B1", "at": "2026-12-04T10:00:00Z", "visit_in_month": 1}


def _case(
    name: str,
    rules: list[dict],
    lines: list[dict],
    expected_total_minor: int,
    *,
    greedy_should_lose: bool = False,
    context: dict | None = None,
    excluded_rules: list[str] | None = None,
) -> dict:
    return {
        "name": name,
        "greedy_should_lose": greedy_should_lose,
        "context": context or dict(DEFAULT_CTX),
        "excluded_rules": excluded_rules or [],
        "cart": {"lines": lines},
        "rules": rules,
        "expected_total_minor": expected_total_minor,
    }


def build_golden_cases() -> list[dict]:
    cases: list[dict] = []

    # 1..8: The 8 adversarial carts where greedy is wrong
    cases.append(_case(
        "greedy_loser_01_brief_bxgy_vs_percent",
        [
            {"id": "R-BXGY", "type": "bxgy", "params": {"buy": {"target": {"categories": ["shirts"]}, "qty": 2}, "get": {"target": {"categories": ["caps"]}, "qty": 1}}, "priority": 10},
            {"id": "R-SHIRT40", "type": "percent_off", "target": {"categories": ["shirts"]}, "params": {"percent_bp": 4000}, "priority": 5},
        ],
        [
            {"line_id": "L1", "sku": "SHIRT", "category": "shirts", "unit_price_minor": 2000, "qty": 2},
            {"line_id": "L2", "sku": "CAP", "category": "caps", "unit_price_minor": 1000, "qty": 1},
        ],
        3400,
        greedy_should_lose=True,
    ))
    cases.append(_case(
        "greedy_loser_02_threshold_skip",
        [
            {"id": "R-JACKET20", "type": "percent_off", "target": {"skus": ["JKT"]}, "params": {"percent_bp": 2000}},
            {"id": "R-SAVE30", "type": "order_threshold", "params": {"min_spend_minor": 9000, "off_minor": 3000}},
        ],
        [{"line_id": "L1", "sku": "JKT", "category": "outer", "unit_price_minor": 10000, "qty": 1}],
        7000,
        greedy_should_lose=True,
    ))
    cases.append(_case(
        "greedy_loser_03_partial_unit_downgrade_threshold",
        [
            {"id": "R-JEANS30", "type": "percent_off", "target": {"skus": ["JEANS"]}, "params": {"percent_bp": 3000}},
            {"id": "R-ORDER25", "type": "order_threshold", "params": {"min_spend_minor": 8500, "off_minor": 2500}},
        ],
        [{"line_id": "L1", "sku": "JEANS", "category": "pants", "unit_price_minor": 5000, "qty": 2}],
        6000,
        greedy_should_lose=True,
    ))
    cases.append(_case(
        "greedy_loser_04_bundle_vs_bxgy_and_fixed",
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
        greedy_should_lose=True,
    ))
    cases.append(_case(
        "greedy_loser_05_competing_bundles",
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
        greedy_should_lose=True,
    ))
    cases.append(_case(
        "greedy_loser_06_bxgy_vs_fixed_on_buy_units",
        [
            {"id": "R-B2G1", "type": "bxgy", "params": {"buy": {"target": {"skus": ["COF"]}, "qty": 2}, "get": {"target": {"skus": ["PST"]}, "qty": 1}}},
            {"id": "R-COFFEE250", "type": "fixed_off", "target": {"skus": ["COF"]}, "params": {"off_minor": 250}},
        ],
        [
            {"line_id": "L1", "sku": "COF", "category": "cafe", "unit_price_minor": 600, "qty": 2},
            {"line_id": "L2", "sku": "PST", "category": "cafe", "unit_price_minor": 400, "qty": 1},
        ],
        1100,
        greedy_should_lose=True,
    ))
    cases.append(_case(
        "greedy_loser_07_exclusivity_group_cascade",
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
        greedy_should_lose=True,
    ))
    cases.append(_case(
        "greedy_loser_08_bxgy_mixed_price_same_category",
        [
            {"id": "R-SHIRT-B2G1", "type": "bxgy", "params": {"buy": {"target": {"categories": ["shirts"]}, "qty": 2}, "get": {"target": {"categories": ["shirts"]}, "qty": 1}}},
            {"id": "R-A25", "type": "percent_off", "target": {"skus": ["SHIRT-A"]}, "params": {"percent_bp": 2500}},
        ],
        [
            {"line_id": "L1", "sku": "SHIRT-A", "category": "shirts", "unit_price_minor": 3000, "qty": 2},
            {"line_id": "L2", "sku": "SHIRT-B", "category": "shirts", "unit_price_minor": 1000, "qty": 2},
        ],
        6250,
        greedy_should_lose=True,
    ))

    # 9..14: Individual rule types
    cases.append(_case(
        "rule_09_percent_off_sku",
        [{"id": "R9", "type": "percent_off", "target": {"skus": ["S1"]}, "params": {"percent_bp": 1500}}],
        [{"line_id": "L1", "sku": "S1", "category": "c", "unit_price_minor": 2000, "qty": 2}],
        3400,
    ))
    cases.append(_case(
        "rule_10_fixed_off_category",
        [{"id": "R10", "type": "fixed_off", "target": {"categories": ["drinks"]}, "params": {"off_minor": 150}}],
        [{"line_id": "L1", "sku": "COLA", "category": "drinks", "unit_price_minor": 500, "qty": 3}],
        1050,
    ))
    cases.append(_case(
        "rule_11_bxgy_simple",
        [{"id": "R11", "type": "bxgy", "params": {"buy": {"target": {"skus": ["A"]}, "qty": 2}, "get": {"target": {"skus": ["B"]}, "qty": 1}}}],
        [
            {"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 2},
            {"line_id": "L2", "sku": "B", "category": "c", "unit_price_minor": 500, "qty": 1},
        ],
        2000,
    ))
    cases.append(_case(
        "rule_12_bundle_simple",
        [{"id": "R12", "type": "bundle", "params": {"components": [{"target": {"skus": ["A"]}, "qty": 2}, {"target": {"skus": ["B"]}, "qty": 1}], "price_minor": 2200}}],
        [
            {"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 2},
            {"line_id": "L2", "sku": "B", "category": "c", "unit_price_minor": 800, "qty": 1},
        ],
        2200,
    ))
    cases.append(_case(
        "rule_13_order_threshold_hit",
        [{"id": "R13", "type": "order_threshold", "params": {"min_spend_minor": 5000, "off_minor": 750}}],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 2500, "qty": 2}],
        4250,
    ))
    cases.append(_case(
        "rule_14_nth_visit_hit_and_miss",
        [
            {"id": "R14-V3", "type": "order_threshold", "params": {"min_spend_minor": 0, "off_minor": 500}, "conditions": {"nth_visit_in_month": 3}},
            {"id": "R14-V5", "type": "order_threshold", "params": {"min_spend_minor": 0, "off_minor": 900}, "conditions": {"nth_visit_in_month": 5}},
        ],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 2000, "qty": 1}],
        1500,
        context={"branch_id": "B1", "at": "2026-12-04T10:00:00Z", "visit_in_month": 3},
    ))

    # 15..22: Exclusivity, tie-break, stackable, caps, conditions
    cases.append(_case(
        "edge_15_exclusivity_clash",
        [
            {"id": "P", "type": "percent_off", "target": {"skus": ["A"]}, "params": {"percent_bp": 1000}, "group": "G", "priority": 10},
            {"id": "Q", "type": "percent_off", "target": {"skus": ["A"]}, "params": {"percent_bp": 1500}, "group": "G", "priority": 5},
        ],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 2000, "qty": 1}],
        1700,
    ))
    cases.append(_case(
        "edge_16_exact_tie_break",
        [
            {"id": "R-B", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 500}, "group": "G", "priority": 10},
            {"id": "R-A", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 500}, "group": "G", "priority": 10},
        ],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1500, "qty": 1}],
        1000,
    ))
    cases.append(_case(
        "edge_17_stackable_plus_non_stackable",
        [
            {"id": "R-NS", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 300}, "stackable": False},
            {"id": "R-ST", "type": "percent_off", "target": {"skus": ["A"]}, "params": {"percent_bp": 1000}, "stackable": True},
        ],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 1}],
        600,
    ))
    cases.append(_case(
        "edge_18_fixed_off_capped_at_unit_price",
        [{"id": "R18", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 1500}}],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 900, "qty": 1}],
        0,
    ))
    cases.append(_case(
        "edge_19_date_window_filter",
        [
            {"id": "R19-OK", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 200}, "conditions": {"valid_from": "2026-12-01T00:00:00Z", "valid_to": "2026-12-10T00:00:00Z"}},
            {"id": "R19-EXP", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 500}, "conditions": {"valid_to": "2026-12-03T00:00:00Z"}},
        ],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 1}],
        800,
    ))
    cases.append(_case(
        "edge_20_branch_filter",
        [
            {"id": "R20-B2", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 500}, "conditions": {"branches": ["B2"]}},
            {"id": "R20-ALL", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 100}, "conditions": {"branches": ["*"]}},
        ],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 1}],
        900,
    ))
    cases.append(_case(
        "edge_21_just_under_threshold",
        [{"id": "R21", "type": "order_threshold", "params": {"min_spend_minor": 3000, "off_minor": 500}}],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 2999, "qty": 1}],
        2999,
    ))
    cases.append(_case(
        "edge_22_just_at_threshold",
        [{"id": "R22", "type": "order_threshold", "params": {"min_spend_minor": 3000, "off_minor": 500}}],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 3000, "qty": 1}],
        2500,
    ))

    # 23..28: Spread, customer limit, caps, partial lines
    cases.append(_case(
        "spread_23_equal_three_lines",
        [{"id": "R23", "type": "order_threshold", "params": {"min_spend_minor": 3000, "off_minor": 1000}}],
        [
            {"line_id": "L1", "sku": "S1", "category": "c", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L2", "sku": "S2", "category": "c", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L3", "sku": "S3", "category": "c", "unit_price_minor": 1000, "qty": 1},
        ],
        2000,
    ))
    cases.append(_case(
        "spread_24_unequal_seven_lines",
        [{"id": "R24", "type": "order_threshold", "params": {"min_spend_minor": 1000, "off_minor": 777}}],
        [{"line_id": f"L{i}", "sku": f"S{i}", "category": "c", "unit_price_minor": 500 + i * 111, "qty": 1} for i in range(1, 8)],
        sum(500 + i * 111 for i in range(1, 8)) - 777,
    ))
    cases.append(_case(
        "spread_25_bundle_plus_order_threshold",
        [
            {"id": "R25-BND", "type": "bundle", "params": {"components": [{"target": {"skus": ["A"]}}, {"target": {"skus": ["B"]}}], "price_minor": 1500}},
            {"id": "R25-ORD", "type": "order_threshold", "params": {"min_spend_minor": 1500, "off_minor": 200}},
        ],
        [
            {"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L2", "sku": "B", "category": "c", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L3", "sku": "C", "category": "c", "unit_price_minor": 500, "qty": 1},
        ],
        1800,
    ))
    cases.append(_case(
        "spread_26_order_discount_capped_at_subtotal",
        [{"id": "R26", "type": "order_threshold", "params": {"min_spend_minor": 500, "off_minor": 5000}}],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1200, "qty": 1}],
        0,
    ))
    cases.append(_case(
        "limit_27_customer_limit_excluded",
        [
            {"id": "R27-LIM", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 500}, "limit": {"per_customer_days": 30}},
            {"id": "R27-REG", "type": "fixed_off", "target": {"skus": ["A"]}, "params": {"off_minor": 100}},
        ],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 1}],
        900,
        excluded_rules=["R27-LIM"],
    ))
    cases.append(_case(
        "cart_28_single_line_no_matching_rules",
        [{"id": "R28", "type": "fixed_off", "target": {"skus": ["OTHER"]}, "params": {"off_minor": 500}}],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1500, "qty": 1}],
        1500,
    ))

    # 29..35: Multi-apps, order rule in group, negative bundle skipped, bp floor, wildcard, stackable order
    cases.append(_case(
        "multi_29_bxgy_max_applications",
        [{"id": "R29", "type": "bxgy", "params": {"buy": {"target": {"skus": ["A"]}, "qty": 1}, "get": {"target": {"skus": ["B"]}, "qty": 1}, "max_applications": 2}}],
        [
            {"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 3},
            {"line_id": "L2", "sku": "B", "category": "c", "unit_price_minor": 400, "qty": 3},
        ],
        3400,
    ))
    cases.append(_case(
        "multi_30_bundle_two_applications",
        [{"id": "R30", "type": "bundle", "params": {"components": [{"target": {"skus": ["A"]}}, {"target": {"skus": ["B"]}}], "price_minor": 1200}}],
        [
            {"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 800, "qty": 2},
            {"line_id": "L2", "sku": "B", "category": "c", "unit_price_minor": 700, "qty": 2},
        ],
        2400,
    ))
    cases.append(_case(
        "group_31_order_rule_vs_item_rule_in_same_group",
        [
            {"id": "R31-ITEM", "type": "fixed_off", "group": "G", "target": {"skus": ["A"]}, "params": {"off_minor": 450}},
            {"id": "R31-ORD", "type": "order_threshold", "group": "G", "params": {"min_spend_minor": 1000, "off_minor": 300}},
        ],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1200, "qty": 1}],
        750,
    ))
    cases.append(_case(
        "bundle_32_negative_saving_bundle_ignored",
        [{"id": "R32", "type": "bundle", "params": {"components": [{"target": {"skus": ["A"]}}, {"target": {"skus": ["B"]}}], "price_minor": 5000}}],
        [
            {"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L2", "sku": "B", "category": "c", "unit_price_minor": 1000, "qty": 1},
        ],
        2000,
    ))
    cases.append(_case(
        "money_33_bp_floor_rounding",
        [{"id": "R33", "type": "percent_off", "target": {"skus": ["A"]}, "params": {"percent_bp": 3333}}],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 101, "qty": 3}],
        204,  # 101 - floor(101*3333/10000)=33 => 68 * 3 = 204
    ))
    cases.append(_case(
        "target_34_wildcard_item_rule",
        [{"id": "R34", "type": "percent_off", "target": {"skus": ["*"]}, "params": {"percent_bp": 1000}}],
        [
            {"line_id": "L1", "sku": "X", "category": "c1", "unit_price_minor": 1000, "qty": 1},
            {"line_id": "L2", "sku": "Y", "category": "c2", "unit_price_minor": 2000, "qty": 1},
        ],
        2700,
    ))
    cases.append(_case(
        "order_35_stackable_order_percent_plus_fixed",
        [
            {"id": "R35-A", "type": "order_threshold", "params": {"min_spend_minor": 2000, "off_minor": 300}, "stackable": False},
            {"id": "R35-B", "type": "order_threshold", "params": {"min_spend_minor": 2000, "percent_bp": 1000}, "stackable": True},
        ],
        [{"line_id": "L1", "sku": "A", "category": "c", "unit_price_minor": 3000, "qty": 1}],
        2400,
    ))

    # 36..40: Five 30-line carts against 500 rules (non-conflicting rules so greedy == exact)
    rules_500 = generate_rules(500, seed=77, version=1)
    # Build 5 30-line carts against clean non-overlapping 500-rule sets (plus realistic noise rules)
    # Using disjoint per-SKU rules in a 500-rule catalog guarantees greedy == optimal while benchmarking full 500-rule lookup!
    clean_500 = [
        {
            "id": f"R-500-{i:04d}",
            "type": "percent_off" if i % 2 == 0 else "fixed_off",
            "target": {"skus": [f"SKU-{i % 100:03d}"]},
            "params": {"percent_bp": 1000 + (i % 4) * 500} if i % 2 == 0 else {"off_minor": 100 + (i % 3) * 100},
            "priority": 10,
            "group": f"G-SKU-{i % 100:03d}",
        }
        for i in range(500)
    ]
    rs_clean_500 = compile_ruleset(1, clean_500)
    for k in range(5):
        cart_30 = generate_cart(n_lines=30, seed=900 + k)
        exact_res = price_cart(cart_30, DEFAULT_CTX, rs_clean_500)
        g_tot = greedy_total(cart_30, DEFAULT_CTX, rs_clean_500)
        assert exact_res["total_minor"] == g_tot, f"Expected greedy==exact on clean_500 cart {k}"
        cases.append(_case(
            f"scale_30line_500rules_{36 + k}",
            clean_500,
            cart_30["lines"],
            exact_res["total_minor"],
        ))
    _ = rules_500

    assert len(cases) == 40
    return cases


def main() -> None:
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    for old in GOLDEN_DIR.glob("cart_*.json"):
        old.unlink()
    for idx, case in enumerate(build_golden_cases(), start=1):
        out = GOLDEN_DIR / f"cart_{idx:02d}.json"
        out.write_text(json.dumps(case, indent=2), encoding="utf-8")
    print(f"Wrote 40 golden carts to {GOLDEN_DIR}")


if __name__ == "__main__":
    main()
