"""Brute-force oracle for small carts (<= 8 units) to prove search optimality."""

from __future__ import annotations

from datetime import datetime, timezone
from itertools import combinations, product
from typing import Any

from app.engine.compile import CompiledRule, CompiledRuleSet, gather_candidate_rules
from app.engine.money import bp_discount, fixed_discount
from app.engine.search import _best_order_level, _rule_unit_saving, _unit_saving_options, UnitType


def oracle_best_total(
    cart: dict[str, Any],
    context: dict[str, Any],
    ruleset: CompiledRuleSet,
    *,
    excluded_rules: frozenset[str] = frozenset(),
) -> int:
    """Exhaustively compute the exact minimum valid total_minor for a small cart."""
    lines_in = cart["lines"]
    branch_id = str(context.get("branch_id", ""))
    visit_in_month = int(context.get("visit_in_month", 1))
    at_raw = context.get("at")
    if isinstance(at_raw, datetime):
        at = at_raw.astimezone(timezone.utc) if at_raw.tzinfo else at_raw.replace(tzinfo=timezone.utc)
    elif isinstance(at_raw, str):
        dt = datetime.fromisoformat(at_raw.replace("Z", "+00:00"))
        at = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    else:
        raise ValueError("context['at'] is required")

    units: list[tuple[str, str, int]] = []
    skus: set[str] = set()
    categories: set[str] = set()
    raw_total = 0
    for line in lines_in:
        sku = str(line["sku"])
        cat = str(line["category"])
        price = int(line["unit_price_minor"])
        qty = int(line["qty"])
        skus.add(sku)
        categories.add(cat)
        raw_total += price * qty
        for _ in range(qty):
            units.append((sku, cat, price))

    if len(units) > 10:
        raise ValueError(f"Oracle only supports <= 10 units (got {len(units)})")

    active_rules, _ = gather_candidate_rules(
        skus=skus,
        categories=categories,
        branch_id=branch_id,
        at=at,
        visit_in_month=visit_in_month,
        ruleset=ruleset,
        excluded_rules=excluded_rules,
    )

    multi_rules = [r for r in active_rules if r.is_multi_unit]
    per_unit_rules = [r for r in active_rules if r.is_per_unit]
    order_rules = [r for r in active_rules if r.is_order_level]

    groups: dict[str, list[CompiledRule]] = {}
    for r in active_rules:
        if r.group is not None:
            groups.setdefault(r.group, []).append(r)

    group_names = sorted(groups.keys())
    group_opt_lists = [[None] + [r.id for r in groups[g]] for g in group_names]

    best_saving = 0

    for choice_tup in product(*group_opt_lists):
        g_choices = dict(zip(group_names, choice_tup))
        allowed_multi = [
            r for r in multi_rules
            if r.group is None or g_choices[r.group] == r.id
        ]

        # Enumerate multi-unit applications on individual unit indices
        def enum_multi(mr_idx: int, apps_used: int, used_mask: int, multi_saving: int) -> None:
            nonlocal best_saving
            if mr_idx == len(allowed_multi):
                rem_indices = [i for i in range(len(units)) if not (used_mask & (1 << i))]
                # Enumerate all per-unit saving assignments on remaining units
                per_u_opts: list[list[int]] = []
                for u_i in rem_indices:
                    sku, cat, price = units[u_i]
                    ut = UnitType(idx=0, sku=sku, category=cat, price_minor=price, total_qty=1, line_slices=())
                    opts = _unit_saving_options(ut, per_unit_rules, g_choices)
                    per_u_opts.append([s for s, _ in opts])

                # Fast check if no threshold rule can fail due to item discounts
                sub_before_item = raw_total - multi_saving
                has_threshold = any(
                    (r.group is None or g_choices[r.group] == r.id) and r.min_spend_minor > 0
                    for r in order_rules
                )
                if not has_threshold:
                    item_s = sum(opts[0] for opts in per_u_opts)
                    ord_s, _ = _best_order_level(sub_before_item - item_s, order_rules, g_choices)
                    best_saving = max(best_saving, multi_saving + item_s + ord_s)
                    return

                for combo in product(*per_u_opts):
                    item_s = sum(combo)
                    ord_s, _ = _best_order_level(sub_before_item - item_s, order_rules, g_choices)
                    best_saving = max(best_saving, multi_saving + item_s + ord_s)
                return

            mr = allowed_multi[mr_idx]
            max_apps = mr.max_applications if mr.max_applications is not None else len(units)
            # Option 1: advance to next multi rule
            enum_multi(mr_idx + 1, 0, used_mask, multi_saving)
            if apps_used >= max_apps:
                return

            rem = [i for i in range(len(units)) if not (used_mask & (1 << i))]
            if mr.type == "bxgy":
                assert mr.buy_target is not None and mr.get_target is not None
                buy_pool = [i for i in rem if mr.buy_target.matches(units[i][0], units[i][1])]
                for b_set in combinations(buy_pool, mr.buy_qty):
                    b_mask = used_mask
                    for bi in b_set:
                        b_mask |= (1 << bi)
                    min_b_price = min(units[bi][2] for bi in b_set)
                    # Cheapest remaining get units satisfying overlap constraint
                    get_pool = sorted(
                        (
                            i for i in rem
                            if not (b_mask & (1 << i))
                            and mr.get_target.matches(units[i][0], units[i][1])
                            and (not mr.buy_target.matches(units[i][0], units[i][1]) or units[i][2] <= min_b_price)
                        ),
                        key=lambda i: (units[i][2], i),
                    )
                    if len(get_pool) < mr.get_qty:
                        continue
                    g_set = get_pool[: mr.get_qty]
                    new_mask = b_mask
                    app_s = 0
                    for gi in g_set:
                        new_mask |= (1 << gi)
                        app_s += units[gi][2]
                    if app_s > 0:
                        enum_multi(mr_idx, apps_used + 1, new_mask, multi_saving + app_s)
            else:
                # bundle
                def enum_bundle_comps(c_idx: int, cur_mask: int, raw_sum: int) -> None:
                    if c_idx == len(mr.bundle_components):
                        app_s = raw_sum - mr.bundle_price_minor
                        if app_s > 0:
                            enum_multi(mr_idx, apps_used + 1, cur_mask, multi_saving + app_s)
                        return
                    comp = mr.bundle_components[c_idx]
                    pool = [
                        i for i in rem
                        if not (cur_mask & (1 << i)) and comp.target.matches(units[i][0], units[i][1])
                    ]
                    for picked in combinations(pool, comp.qty):
                        nm = cur_mask
                        cs = raw_sum
                        for pi in picked:
                            nm |= (1 << pi)
                            cs += units[pi][2]
                        enum_bundle_comps(c_idx + 1, nm, cs)

                enum_bundle_comps(0, used_mask, 0)

        enum_multi(0, 0, 0, 0)

    return raw_total - best_saving
