"""Property-based test proving search == brute-force oracle on 300 random small carts."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from app.engine.compile import compile_ruleset
from app.engine.search import price_cart
from harness.oracle import oracle_best_total

CTX = {"branch_id": "B1", "at": "2026-12-04T10:00:00Z", "visit_in_month": 1}

SKUS = ["S1", "S2", "S3", "S4"]
CATS = {"S1": "catA", "S2": "catA", "S3": "catB", "S4": "catC"}
GROUPS = [None, "G1", "G2"]


@st.composite
def random_cart_and_rules(draw: st.DrawFn) -> tuple[dict, list[dict]]:
    n_lines = draw(st.integers(min_value=1, max_value=4))
    lines = []
    total_units = 0
    for i in range(n_lines):
        sku = draw(st.sampled_from(SKUS))
        max_q = max(1, min(3, 6 - total_units))
        if total_units >= 6:
            break
        qty = draw(st.integers(min_value=1, max_value=max_q))
        total_units += qty
        lines.append({
            "line_id": f"L{i+1}",
            "sku": sku,
            "category": CATS[sku],
            "unit_price_minor": draw(st.sampled_from([500, 1000, 1500, 2000, 3000])),
            "qty": qty,
        })

    n_rules = draw(st.integers(min_value=1, max_value=5))
    rules: list[dict] = []
    for r_i in range(n_rules):
        r_type = draw(st.sampled_from(["percent_off", "fixed_off", "bxgy", "bundle", "order_threshold"]))
        prio = draw(st.integers(min_value=1, max_value=20))
        grp = draw(st.sampled_from(GROUPS))
        stackable = draw(st.booleans()) if r_type in ("percent_off", "fixed_off", "order_threshold") else False
        target_sku = draw(st.sampled_from(SKUS))
        target_cat = draw(st.sampled_from(["catA", "catB", "catC"]))
        target = (
            {"skus": [target_sku]}
            if draw(st.booleans())
            else {"categories": [target_cat]}
        )

        if r_type == "percent_off":
            rule = {
                "id": f"R{r_i}",
                "type": "percent_off",
                "target": target,
                "params": {"percent_bp": draw(st.sampled_from([1000, 2000, 3000, 5000]))},
                "priority": prio,
                "group": grp,
                "stackable": stackable,
            }
        elif r_type == "fixed_off":
            rule = {
                "id": f"R{r_i}",
                "type": "fixed_off",
                "target": target,
                "params": {"off_minor": draw(st.sampled_from([200, 400, 800, 1200]))},
                "priority": prio,
                "group": grp,
                "stackable": stackable,
            }
        elif r_type == "bxgy":
            b_sku = draw(st.sampled_from(SKUS))
            g_sku = draw(st.sampled_from(SKUS))
            b_targ = {"skus": [b_sku]} if draw(st.booleans()) else {"categories": [CATS[b_sku]]}
            g_targ = {"skus": [g_sku]} if draw(st.booleans()) else {"categories": [CATS[g_sku]]}
            rule = {
                "id": f"R{r_i}",
                "type": "bxgy",
                "params": {
                    "buy": {"target": b_targ, "qty": draw(st.integers(min_value=1, max_value=2))},
                    "get": {"target": g_targ, "qty": 1},
                },
                "priority": prio,
                "group": grp,
            }
        elif r_type == "bundle":
            s_a, s_b = draw(st.sampled_from(SKUS)), draw(st.sampled_from(SKUS))
            rule = {
                "id": f"R{r_i}",
                "type": "bundle",
                "params": {
                    "components": [
                        {"target": {"skus": [s_a]}, "qty": 1},
                        {"target": {"skus": [s_b]}, "qty": 1},
                    ],
                    "price_minor": draw(st.sampled_from([800, 1500, 2200, 3000])),
                },
                "priority": prio,
                "group": grp,
            }
        else:
            rule = {
                "id": f"R{r_i}",
                "type": "order_threshold",
                "params": {
                    "min_spend_minor": draw(st.sampled_from([0, 1500, 3000, 5000])),
                    "off_minor": draw(st.sampled_from([300, 700, 1200])),
                },
                "priority": prio,
                "group": grp,
                "stackable": stackable,
            }
        rules.append(rule)

    return {"lines": lines}, rules


@settings(max_examples=300, deadline=None)
@given(data=random_cart_and_rules())
def test_search_matches_brute_force_oracle(data: tuple[dict, list[dict]]) -> None:
    cart, rules = data
    rs = compile_ruleset(1, rules)
    res = price_cart(cart, CTX, rs)
    expected = oracle_best_total(cart, CTX, rs)

    assert res["trace"]["search"] == "exact"
    assert res["total_minor"] == expected
    assert sum(line["total_discount_minor"] for line in res["lines"]) == res["total_discount_minor"]
    assert res["raw_total_minor"] - res["total_discount_minor"] == res["total_minor"]
