"""Race test: 200 concurrent once-per-30-days redemptions across api1:8001 and api2:8002."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
import httpx

API1_URL = os.environ.get("API1_URL", "http://localhost:8001")
API2_URL = os.environ.get("API2_URL", "http://localhost:8002")
NGINX_URL = os.environ.get("BASE_URL", "http://localhost:8000")


async def run_race(n_requests: int = 200) -> dict:
    cust = f"race-cust-{uuid.uuid4().hex[:10]}"
    rules = [
        {
            "id": "R-RACE30",
            "type": "order_threshold",
            "params": {"min_spend_minor": 3000, "off_minor": 1000},
            "limit": {"per_customer_days": 30},
            "priority": 10,
        },
        {
            "id": "R-REG",
            "type": "fixed_off",
            "target": {"skus": ["SKU-1"]},
            "params": {"off_minor": 100},
            "priority": 1,
        },
    ]

    async with httpx.AsyncClient(timeout=15.0) as client:
        draft = await client.post(f"{NGINX_URL}/rulesets", json={"rules": rules})
        draft.raise_for_status()
        ver = draft.json()["version"]
        pub = await client.post(f"{NGINX_URL}/rulesets/{ver}/publish")
        pub.raise_for_status()

        # Wait until all uvicorn workers across both replicas serve `ver`
        deadline = time.monotonic() + 5.0
        consecutive_ok = 0
        while time.monotonic() < deadline and consecutive_ok < 12:
            r1 = (await client.get(f"{API1_URL}/health")).json()
            r2 = (await client.get(f"{API2_URL}/health")).json()
            if r1["active_version"] == ver and r2["active_version"] == ver:
                consecutive_ok += 1
            else:
                consecutive_ok = 0
                await asyncio.sleep(0.05)

        cart_req = {
            "customer_id": cust,
            "branch_id": "B1",
            "visit_in_month": 1,
            "lines": [
                {"line_id": "L1", "sku": "SKU-1", "category": "c", "unit_price_minor": 1000, "qty": 1},
                {"line_id": "L2", "sku": "SKU-2", "category": "c", "unit_price_minor": 1000, "qty": 1},
                {"line_id": "L3", "sku": "SKU-3", "category": "c", "unit_price_minor": 1000, "qty": 1},
            ],
        }

        async def make_quote(i: int) -> str:
            target = API1_URL if i % 2 == 0 else API2_URL
            for _ in range(10):
                resp = await client.post(f"{target}/quotes", json=cart_req)
                resp.raise_for_status()
                data = resp.json()
                if data["version"] == ver:
                    return data["quote_id"]
                await asyncio.sleep(0.05)
            raise RuntimeError(f"Worker on {target} stayed on old version after publish of v{ver}")

        quote_ids = await asyncio.gather(*(make_quote(i) for i in range(n_requests)))

        barrier = asyncio.Event()

        async def redeem_one(i: int, qid: str) -> dict:
            target = API1_URL if i % 2 == 0 else API2_URL
            await barrier.wait()
            resp = await client.post(f"{target}/orders", json={"quote_id": qid})
            resp.raise_for_status()
            return resp.json()

        tasks = [asyncio.create_task(redeem_one(i, qid)) for i, qid in enumerate(quote_ids)]
        await asyncio.sleep(0.05)
        barrier.set()
        orders = await asyncio.gather(*tasks)

    winners = [o for o in orders if any(a["rule"] == "R-RACE30" for a in o["trace"]["applied"])]
    losers = [
        o for o in orders
        if {"rule": "R-RACE30", "reason": "customer_limit_used"} in o["trace"]["rejected"]
    ]
    line_sum_ok = all(
        sum(l["total_discount_minor"] for l in o["lines"]) == o["total_discount_minor"]
        for o in orders
    )

    passed = (
        len(orders) == n_requests
        and len(winners) == 1
        and len(losers) == n_requests - 1
        and winners[0]["total_minor"] == 2000
        and all(o["total_minor"] == 2900 for o in losers)
        and line_sum_ok
    )
    return {
        "total_requests": n_requests,
        "winners": len(winners),
        "losers_with_reason": len(losers),
        "line_sum_ok": line_sum_ok,
        "passed": passed,
    }


if __name__ == "__main__":
    import json

    res = asyncio.run(run_race())
    print(json.dumps(res, indent=2))
    raise SystemExit(0 if res["passed"] else 1)
