"""Deterministic branch-and-bound best-price search (Phase 2).

Key invariants to implement in Phase 2:
- Connected-component split across independent SKUs/groups when no threshold couples them.
- Group choices cover per-unit, multi-unit, and order-level rules sharing an exclusivity group.
- Multi-unit branching (bxgy, bundle) enforces `get <= buy` on overlapping bxgy pools.
- Leaf handles order-threshold traps (bounded item-discount cap when max item saving drops below min_spend).
- Strict `<` pruning against an explicit deterministic tie-break comparator `(-saving, sorted_rule_keys)`.
- Hard cap of 20,000 nodes / 25 ms (`search="truncated"`).
"""

from __future__ import annotations

from typing import Any
from app.engine.compile import CompiledRuleSet


def price_cart(
    cart: dict[str, Any],
    context: dict[str, Any],
    ruleset: CompiledRuleSet,
    *,
    excluded_rules: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Price a cart deterministically under `ruleset`."""
    raise NotImplementedError("Implement in Phase 2")
