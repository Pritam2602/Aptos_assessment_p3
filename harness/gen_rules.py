"""Generate synthetic promotion rules (default 500 rules) for load & harness testing."""

from __future__ import annotations

import random
from typing import Any


def generate_rules(n_rules: int = 500, seed: int = 42, version: int = 1) -> list[dict[str, Any]]:
    """Generate `n_rules` realistic promotion rules across 100 SKUs and 10 categories."""
    rng = random.Random(seed + version * 1000)
    skus = [f"SKU-{i:03d}" for i in range(100)]
    cats = [f"cat-{i:02d}" for i in range(10)]
    branches = ["*", "B1", "B2", "B3"]
    rules: list[dict[str, Any]] = []

    for idx in range(n_rules):
        rule_id = f"R-V{version}-{idx:04d}"
        prio = rng.randint(1, 50)
        branch = rng.choice(branches)
        group = f"G-{rng.randint(1, 25)}" if rng.random() < 0.35 else None
        limit = {"per_customer_days": 30} if rng.random() < 0.08 else {}
        cond = {"branches": [branch]}

        roll = rng.random()
        if roll < 0.40:
            target = {"skus": [rng.choice(skus)]} if rng.random() < 0.6 else {"categories": [rng.choice(cats)]}
            rules.append({
                "id": rule_id,
                "type": "percent_off",
                "target": target,
                "params": {"percent_bp": rng.choice([500, 1000, 1500, 2000, 2500])},
                "priority": prio,
                "group": group,
                "stackable": rng.random() < 0.15,
                "conditions": cond,
                "limit": limit,
            })
        elif roll < 0.75:
            target = {"skus": [rng.choice(skus)]} if rng.random() < 0.6 else {"categories": [rng.choice(cats)]}
            rules.append({
                "id": rule_id,
                "type": "fixed_off",
                "target": target,
                "params": {"off_minor": rng.choice([100, 200, 350, 500])},
                "priority": prio,
                "group": group,
                "stackable": rng.random() < 0.15,
                "conditions": cond,
                "limit": limit,
            })
        elif roll < 0.88:
            b_sku = rng.choice(skus)
            g_sku = rng.choice(skus)
            rules.append({
                "id": rule_id,
                "type": "bxgy",
                "params": {
                    "buy": {"target": {"skus": [b_sku]}, "qty": rng.randint(1, 2)},
                    "get": {"target": {"skus": [g_sku]}, "qty": 1},
                    "max_applications": 2,
                },
                "priority": prio,
                "group": group,
                "conditions": cond,
                "limit": limit,
            })
        elif roll < 0.96:
            s1, s2 = rng.sample(skus, 2)
            rules.append({
                "id": rule_id,
                "type": "bundle",
                "params": {
                    "components": [{"target": {"skus": [s1]}, "qty": 1}, {"target": {"skus": [s2]}, "qty": 1}],
                    "price_minor": rng.choice([1500, 2200, 3000]),
                    "max_applications": 2,
                },
                "priority": prio,
                "group": group,
                "conditions": cond,
                "limit": limit,
            })
        else:
            rules.append({
                "id": rule_id,
                "type": "order_threshold",
                "params": {
                    "min_spend_minor": rng.choice([15000, 25000, 40000]),
                    "off_minor": rng.choice([500, 1000, 2000]),
                },
                "priority": prio,
                "group": group,
                "stackable": False,
                "conditions": cond,
                "limit": limit,
            })

    return rules


if __name__ == "__main__":
    import orjson

    print(orjson.dumps(generate_rules(10)).decode())
