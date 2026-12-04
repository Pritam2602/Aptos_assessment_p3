"""Deterministic branch-and-bound best-price search.

Pure module: no DB, no wall clock, no randomness.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.engine.compile import CompiledRule, CompiledRuleSet, gather_candidate_rules
from app.engine.money import bp_discount, fixed_discount, spread
from app.engine.trace import build_trace, compute_trace_hash

MAX_NODES = 1_000


@dataclass(frozen=True)
class UnitType:
    idx: int
    sku: str
    category: str
    price_minor: int
    total_qty: int
    # (line_idx, qty_on_line) in original input line order
    line_slices: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class MultiAppOption:
    rule: CompiledRule
    # Counts consumed per unit-type index
    consumed: tuple[int, ...]
    # For bxgy: counts of `get` units per unit-type index (for line attribution)
    get_consumed: tuple[int, ...]
    saving: int


@dataclass
class _SearchBudget:
    nodes: int = 0
    truncated: bool = False

    def tick(self) -> bool:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            self.truncated = True
            return False
        return True


@dataclass
class _Solution:
    saving: int
    # Deterministic tie-break key: tuple of (-priority, rule_id, count_or_detail)
    tie_key: tuple[tuple[int, str, Any], ...]
    multi_apps: tuple[MultiAppOption, ...]
    # Per unit-type idx -> list of (count, tuple[CompiledRule, ...], per_unit_saving)
    unit_picks: tuple[tuple[tuple[int, tuple[CompiledRule, ...], int], ...], ...]
    order_rules: tuple[tuple[CompiledRule, int], ...]
    group_choices: dict[str, str | None]


def _is_better(cand_saving: int, cand_tie: tuple[Any, ...], best: _Solution | None) -> bool:
    if best is None:
        return True
    if cand_saving != best.saving:
        return cand_saving > best.saving
    return cand_tie < best.tie_key


def _rule_unit_saving(rule: CompiledRule, price_minor: int) -> int:
    if rule.type == "percent_off":
        return bp_discount(price_minor, rule.percent_bp)
    if rule.type == "fixed_off":
        return fixed_discount(price_minor, rule.off_minor)
    return 0


def _order_rule_saving(rule: CompiledRule, subtotal_minor: int) -> int:
    if subtotal_minor <= 0 or subtotal_minor < rule.min_spend_minor:
        return 0
    if rule.off_minor > 0 and rule.percent_bp > 0:
        # Fixed + percent if both provided (rare)
        return min(subtotal_minor, rule.off_minor + bp_discount(subtotal_minor, rule.percent_bp))
    if rule.off_minor > 0:
        return fixed_discount(subtotal_minor, rule.off_minor)
    if rule.percent_bp > 0:
        return bp_discount(subtotal_minor, rule.percent_bp)
    return 0


def _best_order_level(
    subtotal_minor: int,
    order_rules: list[CompiledRule],
    group_choices: dict[str, str | None],
) -> tuple[int, tuple[tuple[CompiledRule, int], ...]]:
    """Pick optimal valid subset of order-level rules for a given post-item subtotal."""
    if subtotal_minor <= 0 or not order_rules:
        return 0, ()

    eligible: list[tuple[CompiledRule, int]] = []
    for r in order_rules:
        if r.group is not None and group_choices.get(r.group) != r.id:
            continue
        s = _order_rule_saving(r, subtotal_minor)
        if s > 0:
            eligible.append((r, s))

    if not eligible:
        return 0, ()

    stackable = [(r, s) for r, s in eligible if r.stackable]
    non_stackable = [(r, s) for r, s in eligible if not r.stackable]

    stack_raw = sum(s for _, s in stackable)
    # Try either 0 non-stackable rules (stackable only) or 1 non-stackable rule + stackables
    candidates: list[tuple[int, tuple[tuple[CompiledRule, int], ...]]] = []

    if stackable:
        s_cap = min(subtotal_minor, stack_raw)
        # Attribute capped savings deterministically in rule sort order
        rem = s_cap
        chosen_stack: list[tuple[CompiledRule, int]] = []
        for r, s in stackable:
            take = min(rem, s)
            if take > 0:
                chosen_stack.append((r, take))
                rem -= take
        candidates.append((s_cap, tuple(chosen_stack)))

    for r_ns, s_ns in non_stackable:
        raw = s_ns + stack_raw
        s_cap = min(subtotal_minor, raw)
        chosen: list[tuple[CompiledRule, int]] = []
        rem = s_cap
        take_ns = min(rem, s_ns)
        if take_ns > 0:
            chosen.append((r_ns, take_ns))
            rem -= take_ns
        for r_st, s_st in stackable:
            take = min(rem, s_st)
            if take > 0:
                chosen.append((r_st, take))
                rem -= take
        chosen.sort(key=lambda item: item[0].sort_key)
        candidates.append((s_cap, tuple(chosen)))

    if not candidates:
        return 0, ()

    best_s, best_list = min(
        candidates,
        key=lambda c: (-c[0], tuple(r.sort_key for r, _ in c[1])),
    )
    return best_s, best_list


def _generate_bxgy_options(
    rule: CompiledRule,
    unit_types: list[UnitType],
    remaining: tuple[int, ...],
) -> list[MultiAppOption]:
    assert rule.buy_target is not None and rule.get_target is not None
    buy_candidates = [
        ut for ut in unit_types
        if remaining[ut.idx] > 0 and rule.buy_target.matches(ut.sku, ut.category)
    ]
    get_candidates = [
        ut for ut in unit_types
        if remaining[ut.idx] > 0 and rule.get_target.matches(ut.sku, ut.category)
    ]
    if not buy_candidates or not get_candidates:
        return []

    n_ut = len(unit_types)
    buy_picks: list[tuple[tuple[int, ...], int]] = []

    def enum_buy(pos: int, left: int, counts: list[int], min_buy_price: int | None) -> None:
        if left == 0:
            buy_picks.append((tuple(counts), min_buy_price if min_buy_price is not None else 0))
            return
        if pos == len(buy_candidates):
            return
        ut = buy_candidates[pos]
        avail = remaining[ut.idx]
        max_take = min(avail, left)
        for take in range(max_take, -1, -1):
            counts[ut.idx] = take
            next_min = min_buy_price
            if take > 0:
                next_min = ut.price_minor if next_min is None else min(next_min, ut.price_minor)
            enum_buy(pos + 1, left - take, counts, next_min)
        counts[ut.idx] = 0

    enum_buy(0, rule.buy_qty, [0] * n_ut, None)

    # Sort get_candidates cheapest-first to enforce "cheapest free" among remaining get pool.
    get_sorted = sorted(get_candidates, key=lambda ut: (ut.price_minor, ut.idx))
    options_map: dict[tuple[tuple[int, ...], tuple[int, ...]], MultiAppOption] = {}

    for b_counts, min_b_price in buy_picks:
        # Greedily take the cheapest available get units that satisfy overlap constraint.
        g_counts = [0] * n_ut
        need_get = rule.get_qty
        saving = 0
        for ut in get_sorted:
            if need_get == 0:
                break
            avail_after_buy = remaining[ut.idx] - b_counts[ut.idx]
            if avail_after_buy <= 0:
                continue
            if rule.buy_target.matches(ut.sku, ut.category) and ut.price_minor > min_b_price:
                continue
            take = min(avail_after_buy, need_get)
            g_counts[ut.idx] = take
            need_get -= take
            saving += take * ut.price_minor

        if need_get == 0 and saving > 0:
            consumed = tuple(b_counts[i] + g_counts[i] for i in range(n_ut))
            g_tup = tuple(g_counts)
            key = (consumed, g_tup)
            if key not in options_map:
                options_map[key] = MultiAppOption(
                    rule=rule,
                    consumed=consumed,
                    get_consumed=g_tup,
                    saving=saving,
                )

    options = list(options_map.values())
    options.sort(key=lambda o: (-o.saving, tuple(-x for x in o.get_consumed), o.consumed))
    return options


def _generate_bundle_options(
    rule: CompiledRule,
    unit_types: list[UnitType],
    remaining: tuple[int, ...],
) -> list[MultiAppOption]:
    comps = rule.bundle_components
    n_ut = len(unit_types)
    comp_matches: list[tuple[list[UnitType], int]] = []
    for c in comps:
        matched = [ut for ut in unit_types if remaining[ut.idx] > 0 and c.target.matches(ut.sku, ut.category)]
        if sum(remaining[ut.idx] for ut in matched) < c.qty:
            return []
        comp_matches.append((matched, c.qty))

    options_map: dict[tuple[int, ...], MultiAppOption] = {}
    counts = [0] * n_ut

    def enum_comp(c_idx: int, u_pos: int, left: int, raw_sum: int) -> None:
        if left == 0:
            if c_idx + 1 == len(comp_matches):
                saving = raw_sum - rule.bundle_price_minor
                if saving > 0:
                    consumed = tuple(counts)
                    if consumed not in options_map:
                        options_map[consumed] = MultiAppOption(
                            rule=rule,
                            consumed=consumed,
                            get_consumed=(0,) * n_ut,
                            saving=saving,
                        )
                return
            next_matched, next_qty = comp_matches[c_idx + 1]
            enum_comp(c_idx + 1, 0, next_qty, raw_sum)
            return

        matched, _ = comp_matches[c_idx]
        if u_pos == len(matched):
            return
        ut = matched[u_pos]
        avail = remaining[ut.idx] - counts[ut.idx]
        max_take = min(avail, left)
        for take in range(max_take, -1, -1):
            counts[ut.idx] += take
            enum_comp(c_idx, u_pos + 1, left - take, raw_sum + take * ut.price_minor)
            counts[ut.idx] -= take

    first_matched, first_qty = comp_matches[0]
    enum_comp(0, 0, first_qty, 0)
    options = list(options_map.values())
    options.sort(key=lambda o: (-o.saving, o.consumed))
    return options


def _unit_saving_options(
    ut: UnitType,
    per_unit_rules: list[CompiledRule],
    group_choices: dict[str, str | None],
) -> list[tuple[int, tuple[CompiledRule, ...]]]:
    """Return deduplicated `(saving, rules_tuple)` options for one unit of `ut`, sorted best-first."""
    allowed = [
        r for r in per_unit_rules
        if r.target.matches(ut.sku, ut.category)
        and (r.group is None or group_choices.get(r.group) == r.id)
    ]
    if not allowed:
        return [(0, ())]

    ns_rules = [r for r in allowed if not r.stackable]
    st_rules = [r for r in allowed if r.stackable]

    # Collect distinct non-stackable choices (None + each ns rule)
    ns_choices: list[CompiledRule | None] = [None] + ns_rules
    # Stackable rules: usually all or subset (if threshold trap needs partial)
    st_subsets: list[tuple[CompiledRule, ...]] = [()]
    if st_rules:
        if len(st_rules) <= 4:
            # Enumerate subsets cleanly for small stackable count
            for r in st_rules:
                st_subsets = st_subsets + [sub + (r,) for sub in st_subsets]
        else:
            st_subsets.append(tuple(st_rules))

    best_by_saving: dict[int, tuple[CompiledRule, ...]] = {}
    for ns in ns_choices:
        ns_saving = _rule_unit_saving(ns, ut.price_minor) if ns is not None else 0
        for st_sub in st_subsets:
            st_saving = sum(_rule_unit_saving(r, ut.price_minor) for r in st_sub)
            total_s = min(ut.price_minor, ns_saving + st_saving)
            rules_used = tuple(sorted(
                ([ns] if ns is not None else []) + list(st_sub),
                key=lambda r: r.sort_key,
            ))
            prev = best_by_saving.get(total_s)
            if prev is None or tuple(r.sort_key for r in rules_used) < tuple(r.sort_key for r in prev):
                best_by_saving[total_s] = rules_used

    out = sorted(
        best_by_saving.items(),
        key=lambda kv: (-kv[0], tuple(r.sort_key for r in kv[1])),
    )
    return out


def _solve_capped_item_savings(
    unit_types: list[UnitType],
    remaining: tuple[int, ...],
    all_options: list[list[tuple[int, tuple[CompiledRule, ...]]]],
    cap: int,
    budget: _SearchBudget | None = None,
) -> tuple[int, tuple[tuple[tuple[int, tuple[CompiledRule, ...], int], ...], ...]]:
    """Find max item saving <= `cap` across remaining units (for order-threshold traps)."""
    active_indices = [i for i, q in enumerate(remaining) if q > 0 and all_options[i][0][0] > 0]
    n_ut = len(unit_types)
    empty_picks: list[list[tuple[int, tuple[CompiledRule, ...], int]]] = [
        [(remaining[i], (), 0)] if remaining[i] > 0 else []
        for i in range(n_ut)
    ]
    if cap <= 0 or not active_indices:
        return 0, tuple(tuple(x) for x in empty_picks)

    suffix_max = [0] * (len(active_indices) + 1)
    for k in range(len(active_indices) - 1, -1, -1):
        idx = active_indices[k]
        suffix_max[k] = suffix_max[k + 1] + remaining[idx] * all_options[idx][0][0]

    best_saving = -1
    best_tie: tuple[Any, ...] = ()
    best_assign: list[list[tuple[int, tuple[CompiledRule, ...], int]]] = empty_picks
    seen_states: set[tuple[int, int]] = set()

    current_assign: list[list[tuple[int, tuple[CompiledRule, ...], int]]] = [
        [(remaining[i], (), 0)] if remaining[i] > 0 else []
        for i in range(n_ut)
    ]

    def dfs_cap(pos: int, saving_so_far: int) -> None:
        nonlocal best_saving, best_tie, best_assign
        if budget is not None and not budget.tick():
            return
        if best_saving == cap:
            return
        if saving_so_far + min(cap - saving_so_far, suffix_max[pos]) < best_saving:
            return
        if pos == len(active_indices):
            tie = tuple(
                r.sort_key
                for picks in current_assign
                for cnt, rules, _ in picks
                if cnt > 0
                for r in rules
            )
            if saving_so_far > best_saving or (saving_so_far == best_saving and tie < best_tie):
                best_saving = saving_so_far
                best_tie = tie
                best_assign = [list(p) for p in current_assign]
            return

        state_k = (pos, saving_so_far)
        if state_k in seen_states and best_saving >= 0:
            return
        seen_states.add(state_k)

        ut_idx = active_indices[pos]
        qty = remaining[ut_idx]
        opts = all_options[ut_idx]

        # Fast path when only 2 options (best, 0)
        if len(opts) == 2 and opts[1][0] == 0:
            s_val, s_rules = opts[0]
            max_take = min(qty, (cap - saving_so_far) // s_val) if s_val > 0 else qty
            for take in range(max_take, -1, -1):
                picks_u: list[tuple[int, tuple[CompiledRule, ...], int]] = []
                if take > 0:
                    picks_u.append((take, s_rules, s_val))
                if qty - take > 0:
                    picks_u.append((qty - take, (), 0))
                current_assign[ut_idx] = picks_u
                dfs_cap(pos + 1, saving_so_far + take * s_val)
                if best_saving == cap or (budget is not None and budget.truncated):
                    return
            return

        # General multi-option distribution over `qty` units
        def enum_dist(o_idx: int, left: int, cur_s: int, built: list[tuple[int, tuple[CompiledRule, ...], int]]) -> None:
            if best_saving == cap or (budget is not None and budget.truncated):
                return
            if left == 0:
                current_assign[ut_idx] = list(built)
                dfs_cap(pos + 1, saving_so_far + cur_s)
                return
            if o_idx == len(opts) - 1:
                s_val, s_rules = opts[o_idx]
                add_s = left * s_val
                if saving_so_far + cur_s + add_s <= cap:
                    built.append((left, s_rules, s_val))
                    current_assign[ut_idx] = list(built)
                    dfs_cap(pos + 1, saving_so_far + cur_s + add_s)
                    built.pop()
                return
            s_val, s_rules = opts[o_idx]
            max_t = left if s_val == 0 else min(left, (cap - saving_so_far - cur_s) // s_val)
            for t_cnt in range(max_t, -1, -1):
                if t_cnt > 0:
                    built.append((t_cnt, s_rules, s_val))
                enum_dist(o_idx + 1, left - t_cnt, cur_s + t_cnt * s_val, built)
                if t_cnt > 0:
                    built.pop()
                if best_saving == cap or (budget is not None and budget.truncated):
                    return

        enum_dist(0, qty, 0, [])

    dfs_cap(0, 0)
    return max(0, best_saving), tuple(tuple(x) for x in best_assign)


def _solve_coupled(
    unit_types: list[UnitType],
    active_rules: list[CompiledRule],
    budget: _SearchBudget,
    *,
    ut_indexed_rules: dict[tuple[str, str, int], list[CompiledRule]] | None = None,
) -> _Solution:
    raw_total = sum(ut.price_minor * ut.total_qty for ut in unit_types)
    n_ut = len(unit_types)
    init_remaining = tuple(ut.total_qty for ut in unit_types)

    # Filter out multi-unit rules with 0 valid applications and order rules exceeding raw_total
    bundle_opts_cache: dict[int, list[MultiAppOption]] = {}
    multi_rules: list[CompiledRule] = []
    for r in active_rules:
        if r.kind != 1:
            continue
        if r.type == "bundle":
            opts = _generate_bundle_options(r, unit_types, init_remaining)
            if opts:
                bundle_opts_cache[len(multi_rules)] = opts
                multi_rules.append(r)
        else:
            if _generate_bxgy_options(r, unit_types, init_remaining):
                multi_rules.append(r)

    per_unit_rules = [r for r in active_rules if r.kind == 0]
    order_rules = [r for r in active_rules if r.kind == 2 and r.min_spend_minor <= raw_total]

    # Collect exclusivity groups that have >= 2 feasible active rules
    feasible_rules = multi_rules + per_unit_rules + order_rules
    group_members: dict[str, list[CompiledRule]] = {}
    for r in feasible_rules:
        if r.group is not None:
            group_members.setdefault(r.group, []).append(r)

    multi_group_names = sorted(g for g, members in group_members.items() if len(members) >= 2)
    single_groups: dict[str, str | None] = {
        g: members[0].id for g, members in group_members.items() if len(members) == 1
    }

    # Precompute per-unit matching rules & savings ONCE using index if provided
    ut_ns_rules: list[list[tuple[CompiledRule, int]]] = []
    ut_st_rules: list[list[tuple[CompiledRule, int]]] = []
    ut_ns_fast: list[list[tuple[str, str | None, int]]] = []
    ut_st_fast: list[list[tuple[str, str | None, int]]] = []
    rule_ut_potentials: dict[str, list[tuple[int, int]]] = {}
    for idx_u, ut in enumerate(unit_types):
        ns_list: list[tuple[CompiledRule, int]] = []
        st_list: list[tuple[CompiledRule, int]] = []
        cand_pu = (
            [r for r in ut_indexed_rules[(ut.sku, ut.category, ut.price_minor)] if r.kind == 0]
            if ut_indexed_rules is not None
            else [r for r in per_unit_rules if r.target.matches(ut.sku, ut.category)]
        )
        for r in cand_pu:
            s = _rule_unit_saving(r, ut.price_minor)
            if s <= 0:
                continue
            rule_ut_potentials.setdefault(r.id, []).append((idx_u, s))
            if r.stackable:
                st_list.append((r, s))
            else:
                ns_list.append((r, s))
        ns_list.sort(key=lambda item: (-item[1], item[0].sort_key))
        ut_ns_rules.append(ns_list)
        ut_st_rules.append(st_list)
        ut_ns_fast.append([(r.id, r.group, s) for r, s in ns_list])
        ut_st_fast.append([(r.id, r.group, s) for r, s in st_list])

    # Precompute order rule bounds as plain tuples
    ord_ns_fast = [(r.id, r.group, _order_rule_saving(r, raw_total)) for r in order_rules if not r.stackable]
    ord_st_fast = [(r.id, r.group, _order_rule_saving(r, raw_total)) for r in order_rules if r.stackable]
    has_positive_threshold = any(r.min_spend_minor > 0 for r in order_rules)

    # Track best multi_saving reached at (mr_idx, apps_for_rule, remaining, group_choices)
    seen_bxgy_states: dict[tuple[int, int, tuple[int, ...], tuple[tuple[str, str | None], ...]], int] = {}

    best: _Solution | None = None

    def make_tie_key(
        multi_apps: list[MultiAppOption],
        unit_picks: tuple[tuple[tuple[int, tuple[CompiledRule, ...], int], ...], ...],
        chosen_orders: tuple[tuple[CompiledRule, int], ...],
    ) -> tuple[tuple[int, str, int, tuple[int, ...]], ...]:
        keys: list[tuple[int, str, int, tuple[int, ...]]] = []
        for ma in multi_apps:
            keys.append((-ma.rule.priority, ma.rule.id, 0, ma.consumed))
        for ut_idx, picks in enumerate(unit_picks):
            for cnt, rules, _ in picks:
                if cnt > 0:
                    for r in rules:
                        keys.append((-r.priority, r.id, 1, (ut_idx, -cnt)))
        for r, _ in chosen_orders:
            keys.append((-r.priority, r.id, 2, ()))
        keys.sort()
        return tuple(keys)

    def _fast_best_per_unit(
        ut_idx: int,
        group_choices: dict[str, str | None],
    ) -> tuple[int, tuple[CompiledRule, ...]]:
        """O(k) exact best per-unit pick using pre-sorted rules (no subset enumeration)."""
        best_ns_rule: CompiledRule | None = None
        best_ns_s = 0
        for r, s in ut_ns_rules[ut_idx]:
            if r.group is None or group_choices.get(r.group) == r.id:
                best_ns_rule = r
                best_ns_s = s
                break

        st_picked: list[CompiledRule] = []
        st_sum = 0
        for r, s in ut_st_rules[ut_idx]:
            if r.group is None or group_choices.get(r.group) == r.id:
                st_picked.append(r)
                st_sum += s

        total_s = min(unit_types[ut_idx].price_minor, best_ns_s + st_sum)
        if total_s == 0:
            return 0, ()
        if best_ns_rule is not None and not st_picked:
            return total_s, (best_ns_rule,)
        rules_used = tuple(sorted(([best_ns_rule] if best_ns_rule is not None else []) + st_picked, key=lambda r: r.sort_key))
        return total_s, rules_used

    def evaluate_leaf(
        remaining: tuple[int, ...],
        multi_apps: list[MultiAppOption],
        multi_saving: int,
        group_choices: dict[str, str | None],
    ) -> None:
        nonlocal best
        subtotal_before_item = raw_total - multi_saving

        # Fast path: O(k) per unit type without subset enumeration
        item_saving_max = 0
        max_picks_list: list[tuple[tuple[int, tuple[CompiledRule, ...], int], ...]] = []
        for i in range(n_ut):
            q = remaining[i]
            if q == 0:
                max_picks_list.append(())
                continue
            s_best, r_best = _fast_best_per_unit(i, group_choices)
            item_saving_max += q * s_best
            max_picks_list.append(((q, r_best, s_best),))

        max_picks = tuple(max_picks_list)
        sub_after_max = subtotal_before_item - item_saving_max
        order_s, chosen_orders = _best_order_level(sub_after_max, order_rules, group_choices)
        total_s = multi_saving + item_saving_max + order_s
        tie_k = make_tie_key(multi_apps, max_picks, chosen_orders)
        if _is_better(total_s, tie_k, best):
            best = _Solution(
                saving=total_s,
                tie_key=tie_k,
                multi_apps=tuple(multi_apps),
                unit_picks=max_picks,
                order_rules=chosen_orders,
                group_choices=dict(group_choices),
            )

        # Threshold-trap check: only run full options when a promising threshold is crossed
        if item_saving_max > 0 and has_positive_threshold:
            thresholds: set[int] = set()
            for r in order_rules:
                if r.group is not None and group_choices.get(r.group) != r.id:
                    continue
                if sub_after_max < r.min_spend_minor <= subtotal_before_item:
                    thresholds.add(r.min_spend_minor)

            if not thresholds:
                return

            max_ord_possible, _ = _best_order_level(subtotal_before_item, order_rules, group_choices)
            unit_opts: list[list[tuple[int, tuple[CompiledRule, ...]]]] | None = None

            for min_spend in sorted(thresholds):
                cap = subtotal_before_item - min_spend
                if best is not None and multi_saving + cap + max_ord_possible < best.saving:
                    continue
                if unit_opts is None:
                    unit_opts = [_unit_saving_options(ut, per_unit_rules, group_choices) for ut in unit_types]
                capped_item_s, capped_picks = _solve_capped_item_savings(
                    unit_types, remaining, unit_opts, cap, budget=budget
                )
                sub_capped = subtotal_before_item - capped_item_s
                ord_s2, chosen_ord2 = _best_order_level(sub_capped, order_rules, group_choices)
                tot2 = multi_saving + capped_item_s + ord_s2
                tie2 = make_tie_key(multi_apps, capped_picks, chosen_ord2)
                if _is_better(tot2, tie2, best):
                    best = _Solution(
                        saving=tot2,
                        tie_key=tie2,
                        multi_apps=tuple(multi_apps),
                        unit_picks=capped_picks,
                        order_rules=chosen_ord2,
                        group_choices=dict(group_choices),
                    )
                if budget.truncated:
                    return

    def upper_bound(
        mr_idx: int,
        remaining: tuple[int, ...],
        multi_saving: int,
        group_choices: dict[str, str | None],
    ) -> int:
        # Per-unit potential using precomputed flat tuples
        pu_bound = 0
        for i, q in enumerate(remaining):
            if q == 0:
                continue
            best_ns = 0
            for r_id, r_grp, s in ut_ns_fast[i]:
                if r_grp is None or r_grp not in group_choices or group_choices[r_grp] == r_id:
                    best_ns = s
                    break
            st_sum = 0
            for r_id, r_grp, s in ut_st_fast[i]:
                if r_grp is None or r_grp not in group_choices or group_choices[r_grp] == r_id:
                    st_sum += s
            p_max = unit_types[i].price_minor
            pu_bound += q * (p_max if best_ns + st_sum > p_max else best_ns + st_sum)

        # Undecided multi-unit rule potential
        mu_bound = 0
        for j in range(mr_idx, len(multi_rules)):
            mr = multi_rules[j]
            if mr.group is not None and mr.group in group_choices and group_choices[mr.group] != mr.id:
                continue
            max_apps = mr.max_applications if mr.max_applications is not None else 1_000_000
            if mr.type == "bundle":
                opts = bundle_opts_cache[j]
                if not opts:
                    continue
                best_rule_s = 0
                for o in opts:
                    fit = max_apps
                    for idx_u, need in enumerate(o.consumed):
                        if need > 0:
                            fit = min(fit, remaining[idx_u] // need)
                    if fit > 0:
                        best_rule_s = max(best_rule_s, fit * o.saving)
                mu_bound += best_rule_s
            else:
                assert mr.buy_target is not None and mr.get_target is not None
                buy_avail = sum(remaining[u.idx] for u in unit_types if mr.buy_target.matches(u.sku, u.category))
                get_prices = sorted(
                    (
                        u.price_minor
                        for u in unit_types
                        if remaining[u.idx] > 0 and mr.get_target.matches(u.sku, u.category)
                        for _ in range(remaining[u.idx])
                    ),
                    reverse=True,
                )
                total_pool = sum(
                    remaining[u.idx]
                    for u in unit_types
                    if mr.buy_target.matches(u.sku, u.category) or mr.get_target.matches(u.sku, u.category)
                )
                max_fit = min(
                    max_apps,
                    buy_avail // mr.buy_qty,
                    len(get_prices) // mr.get_qty,
                    total_pool // (mr.buy_qty + mr.get_qty),
                )
                if max_fit > 0:
                    mu_bound += sum(get_prices[: max_fit * mr.get_qty])

        # Tight order upper bound respecting already-chosen groups
        max_ns_ord = 0
        for r_id, r_grp, s in ord_ns_fast:
            if s > max_ns_ord and (r_grp is None or r_grp not in group_choices or group_choices[r_grp] == r_id):
                max_ns_ord = s
        st_ord_sum = 0
        for r_id, r_grp, s in ord_st_fast:
            if r_grp is None or r_grp not in group_choices or group_choices[r_grp] == r_id:
                st_ord_sum += s
        total_b = multi_saving + pu_bound + mu_bound + max_ns_ord + st_ord_sum
        return raw_total if total_b > raw_total else total_b

    def dfs_groups(
        g_idx: int,
        remaining: tuple[int, ...],
        multi_apps: list[MultiAppOption],
        multi_saving: int,
        group_choices: dict[str, str | None],
    ) -> None:
        if best is not None and not budget.tick():
            return
        if best is not None and upper_bound(len(multi_rules), remaining, multi_saving, group_choices) < best.saving:
            return
        while g_idx < len(multi_group_names) and multi_group_names[g_idx] in group_choices:
            g_idx += 1
        if g_idx == len(multi_group_names):
            evaluate_leaf(remaining, multi_apps, multi_saving, group_choices)
            return

        g_name = multi_group_names[g_idx]
        # Only branch on non-multi rules in g_name that actually have positive potential on remaining units or order level
        members = []
        for r in group_members[g_name]:
            if r.is_multi_unit:
                continue
            if r.is_order_level:
                members.append((_order_rule_saving(r, raw_total), r))
            else:
                pot = sum(
                    remaining[idx_u] * s_val
                    for idx_u, s_val in rule_ut_potentials.get(r.id, ())
                    if remaining[idx_u] > 0
                )
                if pot > 0:
                    members.append((pot, r))

        if not members:
            group_choices[g_name] = None
            dfs_groups(g_idx + 1, remaining, multi_apps, multi_saving, group_choices)
            group_choices.pop(g_name, None)
            return

        members.sort(key=lambda item: (-item[0], item[1].sort_key))
        for _, r in members:
            group_choices[g_name] = r.id
            dfs_groups(g_idx + 1, remaining, multi_apps, multi_saving, group_choices)
            if budget.truncated:
                break
        if not budget.truncated and has_positive_threshold:
            group_choices[g_name] = None
            dfs_groups(g_idx + 1, remaining, multi_apps, multi_saving, group_choices)
        group_choices.pop(g_name, None)

    def dfs_multi(
        mr_idx: int,
        opt_idx: int,
        apps_for_rule: int,
        remaining: tuple[int, ...],
        multi_apps: list[MultiAppOption],
        multi_saving: int,
        group_choices: dict[str, str | None],
    ) -> None:
        if best is not None and not budget.tick():
            return
        if best is not None and upper_bound(mr_idx, remaining, multi_saving, group_choices) < best.saving:
            return
        if mr_idx == len(multi_rules):
            dfs_groups(0, remaining, multi_apps, multi_saving, group_choices)
            return

        mr = multi_rules[mr_idx]

        # If group already locked to a different rule, skip this multi-unit rule
        if mr.group is not None and mr.group in group_choices and group_choices[mr.group] != mr.id:
            dfs_multi(mr_idx + 1, 0, 0, remaining, multi_apps, multi_saving, group_choices)
            return

        max_apps = mr.max_applications if mr.max_applications is not None else 1_000_000

        if mr.type == "bxgy":
            state_key = (mr_idx, apps_for_rule, remaining, tuple(sorted(group_choices.items())))
            prev_seen = seen_bxgy_states.get(state_key)
            if prev_seen is not None and multi_saving < prev_seen:
                return
            if prev_seen is None or multi_saving > prev_seen:
                seen_bxgy_states[state_key] = multi_saving

            if apps_for_rule < max_apps:
                bxgy_opts = _generate_bxgy_options(mr, unit_types, remaining)
                for o in bxgy_opts:
                    new_rem = tuple(remaining[i] - o.consumed[i] for i in range(n_ut))
                    prev_group_set = mr.group is not None and mr.group in group_choices
                    if mr.group is not None and not prev_group_set:
                        group_choices[mr.group] = mr.id
                    multi_apps.append(o)
                    dfs_multi(mr_idx, 0, apps_for_rule + 1, new_rem, multi_apps, multi_saving + o.saving, group_choices)
                    multi_apps.pop()
                    if mr.group is not None and not prev_group_set:
                        group_choices.pop(mr.group, None)
                    if budget.truncated:
                        return
            # Advance to next multi-unit rule
            dfs_multi(mr_idx + 1, 0, 0, remaining, multi_apps, multi_saving, group_choices)
            return

        opts = bundle_opts_cache[mr_idx]
        if opt_idx >= len(opts) or apps_for_rule >= max_apps:
            dfs_multi(mr_idx + 1, 0, 0, remaining, multi_apps, multi_saving, group_choices)
            return

        # Fast path: single option vector for this rule -> branch k = max_fit .. 0 at once
        if len(opts) == 1 and apps_for_rule == 0:
            o = opts[0]
            fit = max_apps
            for idx_u, need in enumerate(o.consumed):
                if need > 0:
                    fit = min(fit, remaining[idx_u] // need)
            for k in range(fit, 0, -1):
                new_rem = tuple(remaining[i] - k * o.consumed[i] for i in range(n_ut))
                prev_group_set = mr.group is not None and mr.group in group_choices
                if mr.group is not None and not prev_group_set:
                    group_choices[mr.group] = mr.id
                multi_apps.extend([o] * k)
                dfs_multi(mr_idx + 1, 0, 0, new_rem, multi_apps, multi_saving + k * o.saving, group_choices)
                del multi_apps[-k:]
                if mr.group is not None and not prev_group_set:
                    group_choices.pop(mr.group, None)
                if budget.truncated:
                    return
            # k = 0 branch
            dfs_multi(mr_idx + 1, 0, 0, remaining, multi_apps, multi_saving, group_choices)
            return

        o = opts[opt_idx]
        can_take = all(remaining[i] >= o.consumed[i] for i in range(n_ut))
        if can_take:
            new_rem = tuple(remaining[i] - o.consumed[i] for i in range(n_ut))
            prev_group_set = mr.group is not None and mr.group in group_choices
            if mr.group is not None and not prev_group_set:
                group_choices[mr.group] = mr.id
            multi_apps.append(o)
            dfs_multi(mr_idx, opt_idx, apps_for_rule + 1, new_rem, multi_apps, multi_saving + o.saving, group_choices)
            multi_apps.pop()
            if mr.group is not None and not prev_group_set:
                group_choices.pop(mr.group, None)
            if budget.truncated:
                return

        # Skip this option vector and move to opt_idx + 1
        dfs_multi(mr_idx, opt_idx + 1, apps_for_rule, remaining, multi_apps, multi_saving, group_choices)

    if budget.truncated:
        # Ensure component still evaluates a valid baseline leaf when prior components exhausted budget
        base_groups = dict(single_groups)
        for g_name in multi_group_names:
            first_non_multi = next((r for r in group_members[g_name] if not r.is_multi_unit), None)
            base_groups[g_name] = first_non_multi.id if first_non_multi is not None else None
        evaluate_leaf(init_remaining, [], 0, base_groups)
    else:
        dfs_multi(0, 0, 0, init_remaining, [], 0, dict(single_groups))
    assert best is not None
    return best


def _split_components(
    unit_types: list[UnitType],
    active_rules: list[CompiledRule],
) -> list[tuple[list[UnitType], list[CompiledRule]]]:
    """Partition unit_types and rules into independent connected components."""
    if not unit_types:
        return []

    n_ut = len(unit_types)
    item_rules = [r for r in active_rules if not r.is_order_level]
    if not item_rules:
        return [([ut], []) for ut in unit_types]

    parent = list(range(n_ut))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # Connect unit_types touched by the same rule or same exclusivity group
    rule_touches: list[list[int]] = []
    group_touches: dict[str, list[int]] = {}

    for r in item_rules:
        if r.is_per_unit:
            touched = [ut.idx for ut in unit_types if r.target.matches(ut.sku, ut.category)]
        elif r.type == "bxgy":
            assert r.buy_target is not None and r.get_target is not None
            touched = [
                ut.idx for ut in unit_types
                if r.buy_target.matches(ut.sku, ut.category) or r.get_target.matches(ut.sku, ut.category)
            ]
        else:
            touched = [
                ut.idx for ut in unit_types
                if any(c.target.matches(ut.sku, ut.category) for c in r.bundle_components)
            ]
        rule_touches.append(touched)
        for u in touched[1:]:
            union(touched[0], u)
        if r.group is not None and touched:
            group_touches.setdefault(r.group, []).extend(touched)

    for touched in group_touches.values():
        for u in touched[1:]:
            union(touched[0], u)

    comp_uts: dict[int, list[UnitType]] = {}
    for ut in unit_types:
        comp_uts.setdefault(find(ut.idx), []).append(ut)

    comp_rules: dict[int, list[CompiledRule]] = {root: [] for root in comp_uts}
    for r, touched in zip(item_rules, rule_touches):
        if touched:
            comp_rules[find(touched[0])].append(r)

    components: list[tuple[list[UnitType], list[CompiledRule]]] = []
    for root in sorted(comp_uts):
        uts = comp_uts[root]
        # Re-index unit types 0..k-1 inside component
        reindexed = [
            UnitType(
                idx=i,
                sku=ut.sku,
                category=ut.category,
                price_minor=ut.price_minor,
                total_qty=ut.total_qty,
                line_slices=ut.line_slices,
            )
            for i, ut in enumerate(uts)
        ]
        components.append((reindexed, comp_rules[root]))
    return components


def price_cart(
    cart: dict[str, Any],
    context: dict[str, Any],
    ruleset: CompiledRuleSet,
    *,
    excluded_rules: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Price a cart deterministically under `ruleset`."""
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
        raise ValueError("context['at'] timestamp is required for deterministic pricing")

    # Group identical units in deterministic input line order
    ut_key_map: dict[tuple[str, str, int], list[tuple[int, int]]] = {}
    skus: set[str] = set()
    categories: set[str] = set()
    raw_total_minor = 0

    for line_idx, line in enumerate(lines_in):
        sku = str(line["sku"])
        cat = str(line["category"])
        price = int(line["unit_price_minor"])
        qty = int(line["qty"])
        skus.add(sku)
        categories.add(cat)
        raw_total_minor += price * qty
        ut_key_map.setdefault((sku, cat, price), []).append((line_idx, qty))

    unit_types: list[UnitType] = []
    for idx, ((sku, cat, price), slices) in enumerate(ut_key_map.items()):
        unit_types.append(
            UnitType(
                idx=idx,
                sku=sku,
                category=cat,
                price_minor=price,
                total_qty=sum(q for _, q in slices),
                line_slices=tuple(slices),
            )
        )

    active_rules, rejected_list = gather_candidate_rules(
        skus=skus,
        categories=categories,
        branch_id=branch_id,
        at=at,
        visit_in_month=visit_in_month,
        ruleset=ruleset,
        excluded_rules=excluded_rules,
    )

    budget = _SearchBudget()

    # Check if connected-component splitting is safe using indexed lookup per unit type (O(cart), no O(cart*rules))
    active_ids = {r.id for r in active_rules}
    ut_indexed_rules: dict[tuple[str, str, int], list[CompiledRule]] = {}
    max_item_saving_est = 0
    touched_multi_rules: dict[str, CompiledRule] = {}

    for ut in unit_types:
        seen_ut: dict[str, CompiledRule] = {}
        for r in ruleset.by_sku.get(ut.sku, ()):
            if r.id in active_ids:
                seen_ut[r.id] = r
        for r in ruleset.by_category.get(ut.category, ()):
            if r.id in active_ids:
                seen_ut[r.id] = r
        for r in ruleset.wildcard_item_rules:
            if r.id in active_ids:
                seen_ut[r.id] = r

        matched_list = list(seen_ut.values())
        ut_indexed_rules[(ut.sku, ut.category, ut.price_minor)] = matched_list

        best_ns_u = 0
        st_u = 0
        max_bxgy_u = 0
        for r in matched_list:
            if r.kind == 0:
                s = _rule_unit_saving(r, ut.price_minor)
                if r.stackable:
                    st_u += s
                elif s > best_ns_u:
                    best_ns_u = s
            elif r.kind == 1:
                touched_multi_rules[r.id] = r
                if r.type == "bxgy" and r.get_target is not None and r.get_target.matches(ut.sku, ut.category):
                    max_bxgy_u = ut.price_minor
        # A unit cannot simultaneously take a non-stackable per-unit promo AND be free via bxgy
        max_item_saving_est += ut.total_qty * min(ut.price_minor, max(best_ns_u, max_bxgy_u) + st_u)

    # Tight upper bound on extra saving from bundle rules
    max_bundle_extra = 0
    for r in touched_multi_rules.values():
        if r.type == "bundle":
            comp_max = 0
            apps_bound = r.max_applications if r.max_applications is not None else 1_000_000
            for c in r.bundle_components:
                matched_uts = [ut for ut in unit_types if c.target.matches(ut.sku, ut.category)]
                avail_c = sum(ut.total_qty for ut in matched_uts)
                apps_bound = min(apps_bound, avail_c // c.qty)
                best_c = max((ut.price_minor for ut in matched_uts), default=0)
                comp_max += c.qty * best_c
            if apps_bound > 0 and comp_max > r.bundle_price_minor:
                max_bundle_extra += apps_bound * (comp_max - r.bundle_price_minor)

    max_saving_est = min(raw_total_minor, max_item_saving_est + max_bundle_extra)
    min_possible_subtotal = raw_total_minor - max_saving_est

    # Exact dominance filter for non-stackable fixed order_rules:
    # An ungrouped rule `r_best` always eligible at `min_possible_subtotal` strictly dominates
    # any worse non-stackable fixed order rule with equal/smaller saving and worse sort_key.
    raw_order_rules = [r for r in active_rules if r.kind == 2 and r.min_spend_minor <= raw_total_minor]
    always_free_ns = [
        r for r in raw_order_rules
        if not r.stackable and r.group is None and r.percent_bp == 0 and r.min_spend_minor <= min_possible_subtotal
    ]
    dom_order_rules: list[CompiledRule] = []
    best_dom: CompiledRule | None = None
    if always_free_ns:
        best_dom = min(always_free_ns, key=lambda r: (-r.off_minor, r.sort_key))

    dominated_order_ids: set[str] = set()
    for r in raw_order_rules:
        if (
            best_dom is not None
            and r is not best_dom
            and not r.stackable
            and r.percent_bp == 0
            and (-r.off_minor, r.sort_key) > (-best_dom.off_minor, best_dom.sort_key)
        ):
            dominated_order_ids.add(r.id)
            continue
        dom_order_rules.append(r)

    order_rules = dom_order_rules
    search_active_rules = [r for r in active_rules if r.id not in dominated_order_ids and (r.kind != 2 or r.min_spend_minor <= raw_total_minor)]
    item_groups = {r.group for r in active_rules if r.kind != 2 and r.group is not None}
    group_counts: dict[str, int] = {}
    for r in active_rules:
        if r.kind != 2 and r.group is not None:
            group_counts[r.group] = group_counts.get(r.group, 0) + 1
    for r in order_rules:
        if r.group is not None:
            group_counts[r.group] = group_counts.get(r.group, 0) + 1
    coupled_by_order = any(
        (r.min_spend_minor > min_possible_subtotal and r.min_spend_minor <= raw_total_minor)
        or (r.percent_bp > 0 and len(order_rules) >= 2)
        or (r.group is not None and (r.group in item_groups or group_counts[r.group] >= 2))
        for r in order_rules
    )

    # Materialize per-line allocations and trace
    n_lines = len(lines_in)
    line_unit_ids: list[list[str]] = [
        [f"{line['line_id']}#{k}" for k in range(1, int(line["qty"]) + 1)]
        for line in lines_in
    ]
    # Track next available unit offset inside each UnitType's flattened line units
    ut_unit_pool: list[list[tuple[int, str, int]]] = []
    for ut in unit_types:
        pool: list[tuple[int, str, int]] = []
        for l_idx, l_qty in ut.line_slices:
            for k in range(l_qty):
                # Find unit_id from line_unit_ids (slices are in line order so each line appears once per ut)
                pool.append((l_idx, line_unit_ids[l_idx][k], ut.price_minor))
        ut_unit_ids = pool
        ut_unit_pool.append(ut_unit_ids)

    item_disc = [0] * n_lines
    bundle_disc = [0] * n_lines
    applied_entries: dict[str, dict[str, Any]] = {}
    chosen_group_winners: dict[str, str | None] = {}

    def record_applied(rule: CompiledRule, units: list[str], saving: int) -> None:
        entry = applied_entries.get(rule.id)
        if entry is None:
            entry = {
                "rule": rule.id,
                "units": [],
                "saving": 0,
            }
            if rule.per_customer_days is not None:
                entry["conditional"] = "customer_limit"
            applied_entries[rule.id] = entry
        entry["units"].extend(units)
        entry["saving"] += saving

    def materialize_component(comp_uts: list[UnitType], sol: _Solution) -> None:
        chosen_group_winners.update(sol.group_choices)
        # Map component unit_type to global unit pool cursors
        # Notice comp_uts have original line_slices!
        cursors: dict[tuple[str, str, int], int] = {}
        global_pools: list[list[tuple[int, str, int]]] = []
        for ut in comp_uts:
            key = (ut.sku, ut.category, ut.price_minor)
            g_idx = next(u.idx for u in unit_types if (u.sku, u.category, u.price_minor) == key)
            global_pools.append(ut_unit_pool[g_idx])
            cursors[key] = 0

        # 1. Multi-unit applications
        for ma in sol.multi_apps:
            if ma.rule.type == "bxgy":
                buy_only = [ma.consumed[i] - ma.get_consumed[i] for i in range(len(comp_uts))]
                app_units: list[str] = []
                for i, ut in enumerate(comp_uts):
                    key = (ut.sku, ut.category, ut.price_minor)
                    pool = global_pools[i]
                    pos = cursors[key]
                    # Consume buy units
                    for _ in range(buy_only[i]):
                        _, uid, _ = pool[pos]
                        app_units.append(uid)
                        pos += 1
                    # Consume get (free) units
                    for _ in range(ma.get_consumed[i]):
                        l_idx, uid, u_price = pool[pos]
                        app_units.append(uid)
                        item_disc[l_idx] += u_price
                        pos += 1
                    cursors[key] = pos
                record_applied(ma.rule, app_units, ma.saving)
            else:
                # bundle: spread bundle saving across participating component units
                part_lines: list[int] = []
                part_uids: list[str] = []
                part_prices: list[int] = []
                for i, ut in enumerate(comp_uts):
                    key = (ut.sku, ut.category, ut.price_minor)
                    pool = global_pools[i]
                    pos = cursors[key]
                    for _ in range(ma.consumed[i]):
                        l_idx, uid, u_price = pool[pos]
                        part_lines.append(l_idx)
                        part_uids.append(uid)
                        part_prices.append(u_price)
                        pos += 1
                    cursors[key] = pos
                shares = spread(ma.saving, part_prices)
                for l_idx, share in zip(part_lines, shares):
                    bundle_disc[l_idx] += share
                record_applied(ma.rule, part_uids, ma.saving)

        # 2. Per-unit applications
        for i, ut in enumerate(comp_uts):
            key = (ut.sku, ut.category, ut.price_minor)
            pool = global_pools[i]
            pos = cursors[key]
            for cnt, rules_tup, per_u_saving in sol.unit_picks[i]:
                for _ in range(cnt):
                    l_idx, uid, _ = pool[pos]
                    pos += 1
                    if per_u_saving <= 0 or not rules_tup:
                        continue
                    item_disc[l_idx] += per_u_saving
                    # Attribute unit saving across rules_tup (usually 1 rule; if stackable, split up to cap)
                    rem_cap = per_u_saving
                    for r in rules_tup:
                        r_save = min(rem_cap, _rule_unit_saving(r, ut.price_minor))
                        if r_save > 0:
                            record_applied(r, [uid], r_save)
                            rem_cap -= r_save
            cursors[key] = pos

    chosen_order_rules: tuple[tuple[CompiledRule, int], ...] = ()
    if coupled_by_order:
        sol = _solve_coupled(unit_types, search_active_rules, budget, ut_indexed_rules=ut_indexed_rules)
        materialize_component(unit_types, sol)
        chosen_order_rules = sol.order_rules
    else:
        components = _split_components(unit_types, search_active_rules)
        for comp_uts, comp_rules in components:
            sol = _solve_coupled(comp_uts, comp_rules, budget, ut_indexed_rules=ut_indexed_rules)
            materialize_component(comp_uts, sol)
        # Any order rule whose group wasn't coupled with item rules is the sole rule in its group
        for r in order_rules:
            if r.group is not None and r.group not in chosen_group_winners:
                chosen_group_winners[r.group] = r.id
        # Apply any min_spend==0 (or uncoupled) order rules on post-item subtotal
        sub_after_items = raw_total_minor - sum(item_disc) - sum(bundle_disc)
        _, chosen_order_rules = _best_order_level(sub_after_items, order_rules, chosen_group_winners)

    # 3. Spread order-level discounts across lines
    order_total_saving = sum(s for _, s in chosen_order_rules)
    weights = [
        int(lines_in[i]["unit_price_minor"]) * int(lines_in[i]["qty"]) - item_disc[i] - bundle_disc[i]
        for i in range(n_lines)
    ]
    order_disc = spread(order_total_saving, weights)

    for r, r_save in chosen_order_rules:
        if r.group is not None:
            chosen_group_winners[r.group] = r.id
        record_applied(r, [], r_save)

    # 4. Build rejected list for active candidates that did not apply
    applied_ids = set(applied_entries.keys())
    for r in active_rules:
        if r.id in applied_ids:
            continue
        if r.group is not None:
            winner = chosen_group_winners.get(r.group)
            if winner is not None and winner != r.id:
                rejected_list.append({"rule": r.id, "reason": f"exclusive_with:{winner}"})
                continue
        rejected_list.append({"rule": r.id, "reason": "worse_total"})

    # 5. Assemble line breakdown and final trace
    lines_out: list[dict[str, Any]] = []
    total_discount_minor = 0
    for i, line in enumerate(lines_in):
        raw_line = int(line["unit_price_minor"]) * int(line["qty"])
        line_disc = item_disc[i] + bundle_disc[i] + order_disc[i]
        total_discount_minor += line_disc
        lines_out.append({
            "line_id": line["line_id"],
            "sku": line["sku"],
            "category": line["category"],
            "qty": int(line["qty"]),
            "unit_price_minor": int(line["unit_price_minor"]),
            "raw_minor": raw_line,
            "item_discount_minor": item_disc[i],
            "bundle_discount_minor": bundle_disc[i],
            "order_discount_minor": order_disc[i],
            "total_discount_minor": line_disc,
            "final_minor": raw_line - line_disc,
        })

    applied_list = []
    for entry in applied_entries.values():
        entry["units"] = sorted(entry["units"])
        applied_list.append(entry)

    trace = build_trace(
        version=ruleset.version,
        applied=applied_list,
        rejected=rejected_list,
        search_status="truncated" if budget.truncated else "exact",
        nodes_visited=budget.nodes,
    )

    result = {
        "version": ruleset.version,
        "raw_total_minor": raw_total_minor,
        "total_discount_minor": total_discount_minor,
        "total_minor": raw_total_minor - total_discount_minor,
        "lines": lines_out,
        "trace": trace,
    }
    result["trace_hash"] = compute_trace_hash(result)
    return result
