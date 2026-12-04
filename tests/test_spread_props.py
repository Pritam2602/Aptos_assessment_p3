"""Property-based tests for largest-remainder spread (Hypothesis)."""

from hypothesis import given, settings
from hypothesis import strategies as st

from app.engine.money import spread


@settings(max_examples=300)
@given(
    discount=st.integers(min_value=0, max_value=200_000),
    weights=st.lists(st.integers(min_value=0, max_value=50_000), min_size=1, max_size=30),
)
def test_spread_exact_sum_and_bounds(discount: int, weights: list[int]) -> None:
    shares = spread(discount, weights)
    total_weight = sum(weights)
    expected_sum = min(discount, total_weight) if discount > 0 and total_weight > 0 else 0

    assert len(shares) == len(weights)
    assert sum(shares) == expected_sum

    for s, w in zip(shares, weights):
        assert 0 <= s <= w
        if total_weight > 0 and expected_sum > 0:
            exact_floor = (expected_sum * w) // total_weight
            assert s in (exact_floor, exact_floor + 1)
