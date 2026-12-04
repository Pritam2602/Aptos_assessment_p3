"""Chaos checks: (1) abandoned-order hold expiry with HOLD_SECONDS=2 and (2) SIGKILL api1 mid-race."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
import uuid
import asyncpg
import httpx

NGINX_URL = os.environ.get("BASE_URL", "http://localhost:8000")
API1_URL = os.environ.get("API1_URL", "http://localhost:8001")
API2_URL = os.environ.get("API2_URL", "http://localhost:8002")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://pricing:pricing@localhost:5433/pricing")


def _compose_up_with_hold(hold_seconds: int) -> None:
    env = dict(os.environ, HOLD_SECONDS=str(hold_seconds))
    subprocess.run(["docker", "compose", "up", "-d", "api1", "api2"], env=env, check=True)
    subprocess.run(["docker", "compose", "up", "-d", "--force-recreate", "nginx"], env=env, check=True)
    # Wait until both api1 and api2 are healthy
    deadline = time.monotonic() + 30.0
    with httpx.Client(timeout=2.0) as client:
        while time.monotonic() < deadline:
            try:
                r1 = client.get(f"{API1_URL}/health")
                r2 = client.get(f"{API2_URL}/health")
                if r1.status_code == 200 and r2.status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.3)
    raise RuntimeError("Replicas did not become healthy")


async def check_abandoned_order_expiry() -> dict:
    cust = f"abandon-{uuid.uuid4().hex[:8]}"
    rules = [
        {
            "id": "R-ABANDON30",
            "type": "order_threshold",
            "params": {"min_spend_minor": 1000, "off_minor": 1000},
            "limit": {"per_customer_days": 30},
            "priority": 10,
        },
        {
            "id": "R-BASE",
            "type": "fixed_off",
            "target": {"skus": ["SKU-A"]},
            "params": {"off_minor": 100},
            "priority": 1,
        },
    ]
    cart_req = {
        "customer_id": cust,
        "branch_id": "B1",
        "visit_in_month": 1,
        "lines": [{"line_id": "L1", "sku": "SKU-A", "category": "c", "unit_price_minor": 2000, "qty": 1}],
    }

    async with httpx.Client(base_url=NGINX_URL, timeout=5.0) if False else httpx.AsyncClient(base_url=NGINX_URL, timeout=10.0) as client:
        ver = (await client.post("/rulesets", json={"rules": rules})).json()["version"]
        (await client.post(f"/rulesets/{ver}/publish")).raise_for_status()
        # Wait for all workers to converge
        await asyncio.sleep(0.7)

        q1 = (await client.post("/quotes", json=cart_req)).json()["quote_id"]
        q_mid = (await client.post("/quotes", json=cart_req)).json()["quote_id"]
        q2 = (await client.post("/quotes", json=cart_req)).json()["quote_id"]

        # O1 reserves claim (hold_until = now + 2s): R-BASE(100) + R-ABANDON30(1000) -> 900
        o1 = (await client.post("/orders", json={"quote_id": q1})).json()
        assert o1["total_minor"] == 900, f"Expected 900, got {o1}"

        # Immediate O_mid loses claim
        o_mid = (await client.post("/orders", json={"quote_id": q_mid})).json()
        assert o_mid["total_minor"] == 1900, f"Expected 1900, got {o_mid}"

        # Abandon O1 and wait > HOLD_SECONDS=2
        await asyncio.sleep(3.0)

        # O2 steals expired claim
        o2 = (await client.post("/orders", json={"quote_id": q2})).json()
        assert o2["total_minor"] == 900, f"Expected 900, got {o2}"

        # Late confirm on abandoned O1 must be rejected with 409 (order_id guard)
        late_confirm = await client.post(f"/orders/{o1['order_id']}/confirm")
        # Confirm O2 succeeds
        ok_confirm = await client.post(f"/orders/{o2['order_id']}/confirm")

    passed = (
        o1["total_minor"] == 900
        and o_mid["total_minor"] == 1900
        and o2["total_minor"] == 900
        and late_confirm.status_code == 409
        and ok_confirm.status_code == 200
    )
    return {
        "o1_total": o1["total_minor"],
        "o_mid_total": o_mid["total_minor"],
        "o2_total": o2["total_minor"],
        "late_o1_confirm_status": late_confirm.status_code,
        "o2_confirm_status": ok_confirm.status_code,
        "passed": passed,
    }


async def check_kill_replica_mid_race(n_requests: int = 120) -> dict:
    cust = f"killrace-{uuid.uuid4().hex[:8]}"
    rules = [
        {
            "id": "R-KILL30",
            "type": "order_threshold",
            "params": {"min_spend_minor": 3000, "off_minor": 1000},
            "limit": {"per_customer_days": 30},
            "priority": 10,
        },
        {
            "id": "R-FALL",
            "type": "fixed_off",
            "target": {"skus": ["SKU-1"]},
            "params": {"off_minor": 100},
            "priority": 1,
        },
    ]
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

    async with httpx.AsyncClient(timeout=10.0) as client:
        ver = (await client.post(f"{NGINX_URL}/rulesets", json={"rules": rules})).json()["version"]
        (await client.post(f"{NGINX_URL}/rulesets/{ver}/publish")).raise_for_status()
        await asyncio.sleep(0.7)

        quote_ids = []
        for i in range(n_requests):
            target = API1_URL if i % 2 == 0 else API2_URL
            r = await client.post(f"{target}/quotes", json=cart_req)
            r.raise_for_status()
            quote_ids.append(r.json()["quote_id"])

        barrier = asyncio.Event()
        succeeded: list[dict] = []
        dropped = 0

        async def redeem(i: int, qid: str) -> None:
            nonlocal dropped
            target = API1_URL if i % 2 == 0 else API2_URL
            await barrier.wait()
            if i >= n_requests // 2:
                await asyncio.sleep(0.01)
            try:
                resp = await client.post(f"{target}/orders", json={"quote_id": qid})
                if resp.status_code == 201:
                    succeeded.append(resp.json())
                else:
                    dropped += 1
            except httpx.HTTPError:
                dropped += 1

        tasks = [asyncio.create_task(redeem(i, qid)) for i, qid in enumerate(quote_ids)]
        await asyncio.sleep(0.05)
        barrier.set()
        await asyncio.sleep(0.02)
        subprocess.run(["docker", "kill", "-s", "KILL", "aptos_assessment_p3-api1-1"], check=True, stdout=subprocess.DEVNULL)
        await asyncio.gather(*tasks)

    # Restore api1 + nginx
    subprocess.run(["docker", "compose", "up", "-d", "api1"], check=True)
    subprocess.run(["docker", "compose", "up", "-d", "--force-recreate", "nginx"], check=True)

    # Verify DB state directly: at most/exactly 1 winner in orders + promo_claims for this customer!
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        db_orders = await conn.fetch(
            "SELECT id, total_minor, result FROM orders WHERE customer_id = $1",
            cust,
        )
        claim_row = await conn.fetchrow(
            "SELECT status, order_id FROM promo_claims WHERE customer_id = $1 AND rule_id = 'R-KILL30'",
            cust,
        )
    finally:
        await conn.close()

    winners = [r for r in db_orders if int(r["total_minor"]) == 2000]
    passed = len(winners) == 1 and claim_row is not None and claim_row["order_id"] == winners[0]["id"]
    return {
        "requests_fired": n_requests,
        "http_201": len(succeeded),
        "dropped_on_killed_api1": dropped,
        "db_orders_total": len(db_orders),
        "db_winners": len(winners),
        "claim_order_matches_winner": claim_row is not None and claim_row["order_id"] == winners[0]["id"],
        "passed": passed,
    }


def main() -> None:
    print("Setting HOLD_SECONDS=2 for abandoned-order expiry test...")
    _compose_up_with_hold(2)
    try:
        abandon_res = asyncio.run(check_abandoned_order_expiry())
        print("Abandoned order check:", json.dumps(abandon_res, indent=2))
        kill_res = asyncio.run(check_kill_replica_mid_race(120))
        print("Kill api1 mid-race check:", json.dumps(kill_res, indent=2))
    finally:
        print("Restoring HOLD_SECONDS=900...")
        _compose_up_with_hold(900)

    ok = abandon_res["passed"] and kill_res["passed"]
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
