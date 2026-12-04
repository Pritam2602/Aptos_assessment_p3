"""Rule compilation and immutable SKU/category indexing (Phase 2).

Pure module: no DB, no wall clock, no randomness.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CompiledRuleSet:
    """Immutable compiled rule set indexed by SKU, category, and order-level rules."""

    version: int
    by_sku: dict[str, tuple[Any, ...]]
    by_category: dict[str, tuple[Any, ...]]
    order_rules: tuple[Any, ...]


def compile_ruleset(version: int, raw_rules: list[dict[str, Any]]) -> CompiledRuleSet:
    """Validate and compile raw rule JSON into an indexed CompiledRuleSet."""
    raise NotImplementedError("Implement in Phase 2")
