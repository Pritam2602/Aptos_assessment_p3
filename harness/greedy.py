"""Naive greedy baseline showing where greedy fails on adversarial carts."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.engine.compile import CompiledRule, CompiledRuleSet, gather_candidate_rules
from app.engine.search import _best_order_level, _rule_unit_saving


def greedy_total(
    cart: dict[str, Any],
    context: dict[str, Any],
    ruleset: CompiledRuleSet,
    *,
    excluded_rules: frozenset[str] = frozenset(),
) -> int:
    """Greedily pick the single application / unit discount with largest immediate saving."""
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

    active_rules, _ = gather_candidate_rules(
        skus=skus,
        categories=categories,
        branch_id=branch_id,
        at=at,
        visit_in_month=visit_in_month,
        ruleset=ruleset,
        excluded_rules=excluded_rules,
    )

    used_non_stackable = [False] * len(units)
    used_stackable: list[set[str]] = [set() for _ in units]
    unit_saved = [0] * len(units)
    group_winners: dict[str, str] = {}
    rule_apps: dict[str, int] = {}
    total_saving = 0

    def is_better_action(
        cand: tuple[int, int, str, Any],
        cur: tuple[int, int, str, Any] | None,
    ) -> bool:
        if cur is None:
            return True
        return (cand[0], cand[1], -len(cand[2])) > (cur[0], cur[1], -len(cur[2])) if (
            cand[0] != cur[0] or cand[1] != cur[1]
        ) else cand[2] < cur[2]

    while True:
        best_action: tuple[int, int, str, Any] | None = None

        for r in active_rules:
            if r.is_order_level:
                continue
            if r.group is not None and r.group in group_winners and group_winners[r.group] != r.id:
                continue
            if r.max_applications is not None and rule_apps.get(r.id, 0) >= r.max_applications:
                continue

            if r.is_per_unit:
                for idx, (sku, cat, price) in enumerate(units):
                    if not r.target.matches(sku, cat):
                        continue
                    if r.stackable:
                        if r.id in used_stackable[idx]:
                            continue
                    elif used_non_stackable[idx]:
                        continue
                    s = min(price - unit_saved[idx], _rule_unit_saving(r, price))
                    if s > 0:
                        cand = (s, r.priority, r.id, ("unit", r, [idx], s))
                        if is_better_action(cand, best_action):
                            best_action = cand
                        break

            elif r.type == "bxgy":
                assert r.buy_target is not None and r.get_target is not None
                buy_avail = sorted(
                    (i for i, (s, c, _) in enumerate(units) if not used_non_stackable[i] and r.buy_target.matches(s, c)),
                    key=lambda i: (-units[i][2], i),
                )
                if len(buy_avail) < r.buy_qty:
                    continue
                b_idxs = buy_avail[: r.buy_qty]
                min_b = min(units[i][2] for i in b_idxs)
                b_set = set(b_idxs)
                get_avail = sorted(
                    (
                        i for i, (s, c, p) in enumerate(units)
                        if not used_non_stackable[i]
                        and i not in b_set
                        and r.get_target.matches(s, c)
                        and (not r.buy_target.matches(s, c) or p <= min_b)
                    ),
                    key=lambda i: (units[i][2], i),
                )
                if len(get_avail) < r.get_qty:
                    continue
                g_idxs = get_avail[: r.get_qty]
                s = sum(units[i][2] for i in g_idxs)
                if s > 0:
                    cand = (s, r.priority, r.id, ("multi", r, b_idxs + g_idxs, s))
                    if is_better_action(cand, best_action):
                        best_action = cand

            elif r.type == "bundle":
                picked_all: list[int] = []
                used_temp: set[int] = set()
                ok = True
                raw_sum = 0
                for comp in r.bundle_components:
                    c_avail = sorted(
                        (
                            i for i, (s, c, _) in enumerate(units)
                            if not used_non_stackable[i] and i not in used_temp and comp.target.matches(s, c)
                        ),
                        key=lambda i: (-units[i][2], i),
                    )
                    if len(c_avail) < comp.qty:
                        ok = False
                        break
                    chosen = c_avail[: comp.qty]
                    picked_all.extend(chosen)
                    used_temp.update(chosen)
                    raw_sum += sum(units[i][2] for i in chosen)
                if ok:
                    s = raw_sum - r.bundle_price_minor
                    if s > 0:
                        cand = (s, r.priority, r.id, ("multi", r, picked_all, s))
                        if is_better_action(cand, best_action):
                            best_action = cand

        if best_action is None:
            break

        _, _, _, (kind, rule, idxs, saving) = best_action
        if rule.group is not None:
            group_winners[rule.group] = rule.id
        rule_apps[rule.id] = rule_apps.get(rule.id, 0) + 1
        if kind == "unit":
            u_idx = idxs[0]
            unit_saved[u_idx] += saving
            if rule.stackable:
                used_stackable[u_idx].add(rule.id)
            else:
                used_non_stackable[u_idx] = True
        else:
            for u_idx in idxs:
                used_non_stackable[u_idx] = True
                unit_saved[u_idx] = units[u_idx][2]
        total_saving += saving

    order_rules = [r for r in active_rules if r.is_order_level]
    ord_s, _ = _best_order_level(raw_total - total_saving, order_rules, group_winners)
    return raw_total - (total_saving + ord_s)
