"""Integer minor-unit money math, basis points, largest-remainder spread, and refunds.

No floats anywhere. Implement in Phase 2.
"""

from __future__ import annotations

from typing import Sequence


def bp_discount(price_minor: int, percent_bp: int) -> int:
    """Compute floor(price_minor * percent_bp / 10_000)."""
    raise NotImplementedError("Implement in Phase 2")


def fixed_discount(price_minor: int, off_minor: int) -> int:
    """Cap fixed discount at unit price so no unit goes negative."""
    raise NotImplementedError("Implement in Phase 2")


def spread(total_discount_minor: int, weights_minor: Sequence[int]) -> list[int]:
    """Spread `total_discount_minor` across lines using largest remainder (ties -> later line).

    Used for both order-level discounts and multi-line bundle discounts so
    sum(line_discounts) == total_discount_minor always holds.
    """
    raise NotImplementedError("Implement in Phase 2")


def refund_for_lines(line_amounts_minor: Sequence[int], line_discounts_minor: Sequence[int]) -> int:
    """Compute exact refund amount for returned lines."""
    raise NotImplementedError("Implement in Phase 2")
