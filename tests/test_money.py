"""Unit tests for integer money, basis points, spread, and refund."""

from app.engine.money import bp_discount, fixed_discount, refund_for_lines, spread


def test_spread_1000_across_three_equal_lines() -> None:
    shares = spread(1000, [1000, 1000, 1000])
    assert shares == [333, 333, 334]
    assert sum(shares) == 1000
    assert refund_for_lines([1000], [shares[2]]) == 666


def test_spread_caps_at_total_weight() -> None:
    shares = spread(5000, [1000, 2000])
    assert shares == [1000, 2000]


def test_spread_zero_and_empty() -> None:
    assert spread(0, [100, 200]) == [0, 0]
    assert spread(100, []) == []
    assert spread(100, [0, 0]) == [0, 0]


def test_bp_and_fixed_discount() -> None:
    assert bp_discount(2000, 4000) == 800
    assert bp_discount(101, 3333) == 33  # floor
    assert fixed_discount(800, 1000) == 800
    assert fixed_discount(1000, 250) == 250
