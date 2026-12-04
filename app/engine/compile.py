"""Rule compilation, immutable SKU/category indexing, and condition filtering.

Pure module: no DB, no wall clock, no randomness.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

VALID_RULE_TYPES = frozenset({"percent_off", "fixed_off", "bxgy", "bundle", "order_threshold"})


@dataclass(frozen=True)
class TargetSpec:
    skus: frozenset[str]
    categories: frozenset[str]
    all_items: bool

    def matches(self, sku: str, category: str) -> bool:
        if self.all_items:
            return True
        return sku in self.skus or category in self.categories


@dataclass(frozen=True)
class BundleComponent:
    target: TargetSpec
    qty: int


@dataclass(frozen=True)
class CompiledRule:
    id: str
    type: str
    target: TargetSpec
    priority: int
    group: str | None
    stackable: bool
    nth_visit_in_month: int | None
    branches: frozenset[str]
    all_branches: bool
    valid_from: datetime | None
    valid_to: datetime | None
    per_customer_days: int | None
    # Type-specific fields
    percent_bp: int = 0
    off_minor: int = 0
    min_spend_minor: int = 0
    buy_target: TargetSpec | None = None
    buy_qty: int = 0
    get_target: TargetSpec | None = None
    get_qty: int = 0
    bundle_components: tuple[BundleComponent, ...] = ()
    bundle_price_minor: int = 0
    max_applications: int | None = None
    # Precomputed classification & sort key (computed once at compile time)
    kind: int = 0  # 0=per_unit, 1=multi_unit, 2=order_level
    sort_key: tuple[int, str] = (0, "")

    def __post_init__(self) -> None:
        k = 2 if self.type == "order_threshold" else (1 if self.type in ("bxgy", "bundle") else 0)
        object.__setattr__(self, "kind", k)
        object.__setattr__(self, "sort_key", (-self.priority, self.id))

    @property
    def is_per_unit(self) -> bool:
        return self.kind == 0

    @property
    def is_multi_unit(self) -> bool:
        return self.kind == 1

    @property
    def is_order_level(self) -> bool:
        return self.kind == 2


@dataclass(frozen=True)
class CompiledRuleSet:
    """Immutable compiled rule set indexed by SKU, category, and order-level rules."""

    version: int
    rules_by_id: dict[str, CompiledRule]
    by_sku: dict[str, tuple[CompiledRule, ...]]
    by_category: dict[str, tuple[CompiledRule, ...]]
    wildcard_item_rules: tuple[CompiledRule, ...]
    order_rules: tuple[CompiledRule, ...]


def _parse_iso_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError(f"Invalid datetime value: {value!r}")
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_target(raw: dict[str, Any] | None) -> TargetSpec:
    if not raw:
        return TargetSpec(skus=frozenset(), categories=frozenset(), all_items=True)
    skus = frozenset(str(s) for s in (raw.get("skus") or ()))
    categories = frozenset(str(c) for c in (raw.get("categories") or ()))
    all_items = "*" in skus or "*" in categories or (not skus and not categories)
    return TargetSpec(skus=skus, categories=categories, all_items=all_items)


def _compile_single_rule(raw: dict[str, Any]) -> CompiledRule:
    rule_id = str(raw["id"])
    rule_type = str(raw["type"])
    if rule_type not in VALID_RULE_TYPES:
        raise ValueError(f"Unsupported rule type {rule_type!r} on rule {rule_id}")

    params = raw.get("params") or {}
    conditions = raw.get("conditions") or {}
    limit = raw.get("limit") or {}

    raw_branches = conditions.get("branches")
    if not raw_branches:
        branches: frozenset[str] = frozenset()
        all_branches = True
    else:
        branches = frozenset(str(b) for b in raw_branches)
        all_branches = "*" in branches

    nth_raw = conditions.get("nth_visit_in_month")
    nth_visit = int(nth_raw) if nth_raw is not None else None

    per_cust_raw = limit.get("per_customer_days")
    per_customer_days = int(per_cust_raw) if per_cust_raw is not None else None

    group_raw = raw.get("group")
    group = str(group_raw) if group_raw is not None else None

    target = _parse_target(raw.get("target"))
    priority = int(raw.get("priority", 0))
    stackable = bool(raw.get("stackable", False))
    valid_from = _parse_iso_dt(conditions.get("valid_from"))
    valid_to = _parse_iso_dt(conditions.get("valid_to"))

    if rule_type == "percent_off":
        percent_bp = int(params["percent_bp"])
        if not (0 <= percent_bp <= 10_000):
            raise ValueError(f"Rule {rule_id}: percent_bp must be in [0, 10000]")
        return CompiledRule(
            id=rule_id,
            type=rule_type,
            target=target,
            priority=priority,
            group=group,
            stackable=stackable,
            nth_visit_in_month=nth_visit,
            branches=branches,
            all_branches=all_branches,
            valid_from=valid_from,
            valid_to=valid_to,
            per_customer_days=per_customer_days,
            percent_bp=percent_bp,
        )

    if rule_type == "fixed_off":
        off_minor = int(params.get("off_minor", params.get("amount_minor", 0)))
        if off_minor < 0:
            raise ValueError(f"Rule {rule_id}: off_minor must be >= 0")
        return CompiledRule(
            id=rule_id,
            type=rule_type,
            target=target,
            priority=priority,
            group=group,
            stackable=stackable,
            nth_visit_in_month=nth_visit,
            branches=branches,
            all_branches=all_branches,
            valid_from=valid_from,
            valid_to=valid_to,
            per_customer_days=per_customer_days,
            off_minor=off_minor,
        )

    if rule_type == "bxgy":
        buy = params["buy"]
        get = params["get"]
        buy_qty = int(buy["qty"])
        get_qty = int(get["qty"])
        if buy_qty < 1 or get_qty < 1:
            raise ValueError(f"Rule {rule_id}: bxgy qty must be >= 1")
        max_apps_raw = params.get("max_applications")
        return CompiledRule(
            id=rule_id,
            type=rule_type,
            target=target,
            priority=priority,
            group=group,
            stackable=stackable,
            nth_visit_in_month=nth_visit,
            branches=branches,
            all_branches=all_branches,
            valid_from=valid_from,
            valid_to=valid_to,
            per_customer_days=per_customer_days,
            buy_target=_parse_target(buy.get("target")),
            buy_qty=buy_qty,
            get_target=_parse_target(get.get("target")),
            get_qty=get_qty,
            max_applications=int(max_apps_raw) if max_apps_raw is not None else None,
        )

    if rule_type == "bundle":
        comps = tuple(
            BundleComponent(
                target=_parse_target(c.get("target")),
                qty=int(c.get("qty", 1)),
            )
            for c in params["components"]
        )
        if not comps or any(c.qty < 1 for c in comps):
            raise ValueError(f"Rule {rule_id}: invalid bundle components")
        price_minor = int(params["price_minor"])
        if price_minor < 0:
            raise ValueError(f"Rule {rule_id}: bundle price_minor must be >= 0")
        max_apps_raw = params.get("max_applications")
        return CompiledRule(
            id=rule_id,
            type=rule_type,
            target=target,
            priority=priority,
            group=group,
            stackable=stackable,
            nth_visit_in_month=nth_visit,
            branches=branches,
            all_branches=all_branches,
            valid_from=valid_from,
            valid_to=valid_to,
            per_customer_days=per_customer_days,
            bundle_components=comps,
            bundle_price_minor=price_minor,
            max_applications=int(max_apps_raw) if max_apps_raw is not None else None,
        )

    # order_threshold
    min_spend = int(params.get("min_spend_minor", params.get("min_total_minor", 0)))
    off_minor = int(params.get("off_minor", params.get("amount_minor", 0)))
    percent_bp = int(params.get("percent_bp", 0))
    if min_spend < 0 or off_minor < 0 or not (0 <= percent_bp <= 10_000):
        raise ValueError(f"Rule {rule_id}: invalid order_threshold params")
    return CompiledRule(
        id=rule_id,
        type=rule_type,
        target=target,
        priority=priority,
        group=group,
        stackable=stackable,
        nth_visit_in_month=nth_visit,
        branches=branches,
        all_branches=all_branches,
        valid_from=valid_from,
        valid_to=valid_to,
        per_customer_days=per_customer_days,
        off_minor=off_minor,
        percent_bp=percent_bp,
        min_spend_minor=min_spend,
    )


def _referenced_targets(rule: CompiledRule) -> tuple[bool, set[str], set[str]]:
    specs: list[TargetSpec] = []
    if rule.is_per_unit:
        specs.append(rule.target)
    elif rule.type == "bxgy":
        assert rule.buy_target is not None and rule.get_target is not None
        specs.extend([rule.buy_target, rule.get_target])
    elif rule.type == "bundle":
        specs.extend(c.target for c in rule.bundle_components)

    is_wild = False
    skus: set[str] = set()
    cats: set[str] = set()
    for spec in specs:
        if spec.all_items:
            is_wild = True
        skus.update(spec.skus)
        cats.update(spec.categories)
    return is_wild, skus, cats


def compile_ruleset(version: int, raw_rules: list[dict[str, Any]]) -> CompiledRuleSet:
    """Validate and compile raw rule JSON into an indexed CompiledRuleSet."""
    rules_by_id: dict[str, CompiledRule] = {}
    sku_map: dict[str, list[CompiledRule]] = {}
    cat_map: dict[str, list[CompiledRule]] = {}
    wild_list: list[CompiledRule] = []
    order_list: list[CompiledRule] = []

    compiled_all = [_compile_single_rule(r) for r in raw_rules]
    compiled_all.sort(key=lambda r: r.sort_key)

    for rule in compiled_all:
        if rule.id in rules_by_id:
            raise ValueError(f"Duplicate rule id {rule.id!r}")
        rules_by_id[rule.id] = rule

        if rule.is_order_level:
            order_list.append(rule)
            continue

        is_wild, skus, cats = _referenced_targets(rule)
        if is_wild:
            wild_list.append(rule)
        for sku in sorted(skus):
            sku_map.setdefault(sku, []).append(rule)
        for cat in sorted(cats):
            cat_map.setdefault(cat, []).append(rule)

    return CompiledRuleSet(
        version=version,
        rules_by_id=rules_by_id,
        by_sku={k: tuple(v) for k, v in sorted(sku_map.items())},
        by_category={k: tuple(v) for k, v in sorted(cat_map.items())},
        wildcard_item_rules=tuple(wild_list),
        order_rules=tuple(order_list),
    )


def condition_matches(rule: CompiledRule, branch_id: str, at: datetime, visit_in_month: int) -> bool:
    """Check non-cart conditions (branch, time window, Nth visit in month)."""
    if not rule.all_branches and branch_id not in rule.branches:
        return False
    if rule.nth_visit_in_month is not None and visit_in_month != rule.nth_visit_in_month:
        return False
    if rule.valid_from is not None and at < rule.valid_from:
        return False
    if rule.valid_to is not None and at > rule.valid_to:
        return False
    return True


def gather_candidate_rules(
    skus: set[str],
    categories: set[str],
    branch_id: str,
    at: datetime,
    visit_in_month: int,
    ruleset: CompiledRuleSet,
    excluded_rules: frozenset[str],
) -> tuple[list[CompiledRule], list[dict[str, str]]]:
    """Lookup relevant rules via index and filter by conditions + excluded_rules.

    Returns `(active_candidates_sorted, initial_rejections_sorted)`.
    """
    seen_ids: dict[str, CompiledRule] = {}
    for sku in sorted(skus):
        for r in ruleset.by_sku.get(sku, ()):
            seen_ids[r.id] = r
    for cat in sorted(categories):
        for r in ruleset.by_category.get(cat, ()):
            seen_ids[r.id] = r
    for r in ruleset.wildcard_item_rules:
        seen_ids[r.id] = r
    for r in ruleset.order_rules:
        seen_ids[r.id] = r

    active: list[CompiledRule] = []
    rejected: list[dict[str, str]] = []

    for rule in sorted(seen_ids.values(), key=lambda r: r.sort_key):
        if rule.id in excluded_rules:
            rejected.append({"rule": rule.id, "reason": "customer_limit_used"})
            continue
        if not condition_matches(rule, branch_id, at, visit_in_month):
            rejected.append({"rule": rule.id, "reason": "condition_not_met"})
            continue
        active.append(rule)

    return active, rejected
