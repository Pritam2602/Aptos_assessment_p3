"""Generate 30-line carts and random test carts."""

from __future__ import annotations

import random
from typing import Any


def generate_cart(n_lines: int = 30, seed: int = 100, qty_range: tuple[int, int] = (1, 3)) -> dict[str, Any]:
    """Generate a deterministic cart with `n_lines` distinct SKU lines."""
    rng = random.Random(seed)
    skus = [f"SKU-{i:03d}" for i in range(100)]
    chosen_skus = rng.sample(skus, min(n_lines, len(skus)))
    lines = []
    for idx, sku in enumerate(chosen_skus):
        sku_num = int(sku.split("-")[1])
        cat = f"cat-{sku_num % 10:02d}"
        lines.append({
            "line_id": f"L{idx + 1}",
            "sku": sku,
            "category": cat,
            "unit_price_minor": rng.choice([800, 1200, 1500, 2000, 2500, 3200]),
            "qty": rng.randint(qty_range[0], qty_range[1]),
        })
    return {"lines": lines}


if __name__ == "__main__":
    import orjson

    print(orjson.dumps(generate_cart(30)).decode())
