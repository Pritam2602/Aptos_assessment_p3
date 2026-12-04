"""Integer minor-unit money math, basis points, largest-remainder spread, and refunds.

No floats anywhere in monetary calculations.
"""

from __future__ import annotations

from typing import Sequence

BPS_DENOMINATOR = 10_000


def bp_discount(price_minor: int, percent_bp: int) -> int:
    """Compute floor(price_minor * percent_bp / 10_000), clamped to [0, price_minor]."""
    if price_minor <= 0 or percent_bp <= 0:
        return 0
    disc = (price_minor * percent_bp) // BPS_DENOMINATOR
    return min(disc, price_minor)


def fixed_discount(price_minor: int, off_minor: int) -> int:
    """Cap fixed discount at unit price so no unit goes negative."""
    if price_minor <= 0 or off_minor <= 0:
        return 0
    return min(price_minor, off_minor)


def spread(total_discount_minor: int, weights_minor: Sequence[int]) -> list[int]:
    """Spread `total_discount_minor` across lines using largest remainder.

    Ties on remainder go to the later line (higher index).
    Guarantees:
      - sum(result) == min(total_discount_minor, sum(weights_minor)) when positive
      - 0 <= result[i] <= weights_minor[i] for every line i
    """
    n = len(weights_minor)
    if n == 0 or total_discount_minor <= 0:
        return [0] * n

    total_weight = sum(weights_minor)
    if total_weight <= 0:
        return [0] * n

    discount = min(total_discount_minor, total_weight)
    base = [(discount * w) // total_weight for w in weights_minor]
    leftover = discount - sum(base)

    if leftover > 0:
        # Sort eligible lines (w > 0 and base[i] < w) by largest remainder, then later index.
        order = sorted(
            (i for i, w in enumerate(weights_minor) if w > 0 and base[i] < w),
            key=lambda i: (-((discount * weights_minor[i]) % total_weight), -i),
        )
        for idx in order[:leftover]:
            base[idx] += 1

    return base


def refund_for_lines(
    line_amounts_minor: Sequence[int],
    line_discounts_minor: Sequence[int],
) -> int:
    """Compute exact refund amount for a set of returned lines."""
    if len(line_amounts_minor) != len(line_discounts_minor):
        raise ValueError("line_amounts_minor and line_discounts_minor length mismatch")
    return sum(amt - disc for amt, disc in zip(line_amounts_minor, line_discounts_minor))
