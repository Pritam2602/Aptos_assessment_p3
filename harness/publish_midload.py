"""Mid-load publish test: publish v2 during traffic, verify 0 mixed versions and 200/200 replays."""

from __future__ import annotations

import asyncio
import os
import time
import httpx

from harness.gen_carts import generate_cart
from harness.gen_rules import generate_rules

NGINX_URL = os.environ.get("BASE_URL", "http://localhost:8000")
API1_URL = os.environ.get("API1_URL", "http://localhost:8001")
API2_URL = os.environ.get("API2_URL", "http://localhost:8002")


async def run_midload_publish(n_quotes: int = 320, n_replays: int = 200) -> dict:
    rules_a = generate_rules(500, seed=10, version=1)
    rules_b = generate_rules(500, seed=20, version=2)
    ids_a = {r["id"] for r in rules_a}
    ids_b = {r["id"] for r in rules_b}

    cart_payload = generate_cart(n_lines=15, seed=404)

    async with httpx.AsyncClient(timeout=15.0) as client:
        ver_a = (await client.post(f"{NGINX_URL}/rulesets", json={"rules": rules_a})).json()["version"]
        (await client.post(f"{NGINX_URL}/rulesets/{ver_a}/publish")).raise_for_status()

        # Wait for convergence on ver_a
        for _ in range(100):
            r1 = (await client.get(f"{API1_URL}/health")).json()
            r2 = (await client.get(f"{API2_URL}/health")).json()
            if r1["active_version"] == ver_a and r2["active_version"] == ver_a:
                break
            await asyncio.sleep(0.05)

        ver_b = (await client.post(f"{NGINX_URL}/rulesets", json={"rules": rules_b})).json()["version"]

        quotes: list[dict] = []
        stop_event = asyncio.Event()
        sem = asyncio.Semaphore(16)

        async def worker(worker_id: int) -> None:
            idx = 0
            while not stop_event.is_set() and len(quotes) < n_quotes:
                async with sem:
                    req = {
                        "customer_id": f"midload-c-{worker_id}-{idx}",
                        "branch_id": "B1",
                        "visit_in_month": 1,
                        "lines": cart_payload["lines"],
                    }
                    resp = await client.post(f"{NGINX_URL}/quotes", json=req)
                    resp.raise_for_status()
                    quotes.append(resp.json())
                    idx += 1

        async def publisher() -> None:
            while len(quotes) < n_quotes // 3:
                await asyncio.sleep(0.02)
            pub_resp = await client.post(f"{NGINX_URL}/rulesets/{ver_b}/publish")
            pub_resp.raise_for_status()

        workers = [asyncio.create_task(worker(i)) for i in range(8)]
        pub_task = asyncio.create_task(publisher())
        await pub_task
        # Let traffic continue under ver_b until we reach n_quotes
        deadline = time.monotonic() + 15.0
        while len(quotes) < n_quotes and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        stop_event.set()
        await asyncio.gather(*workers)

        # Wait until replicas see ver_b before replaying ver_a quotes
        for _ in range(100):
            r1 = (await client.get(f"{API1_URL}/health")).json()
            r2 = (await client.get(f"{API2_URL}/health")).json()
            if r1["active_version"] == ver_b and r2["active_version"] == ver_b:
                break
            await asyncio.sleep(0.05)

        # Check 1: Zero mixed versions + exact line sum
        mixed_quotes = 0
        line_sum_bad = 0
        seen_versions: set[int] = set()
        for q in quotes:
            ver = q["version"]
            seen_versions.add(ver)
            allowed_ids = ids_a if ver == ver_a else ids_b
            used_ids = {a["rule"] for a in q["trace"]["applied"]} | {r["rule"] for r in q["trace"]["rejected"]}
            if not used_ids.issubset(allowed_ids):
                mixed_quotes += 1
            if sum(l["total_discount_minor"] for l in q["lines"]) != q["total_discount_minor"]:
                line_sum_bad += 1

        # Check 2: Replay 200 quotes (preferring old ver_a quotes)
        ver_a_quotes = [q for q in quotes if q["version"] == ver_a]
        ver_b_quotes = [q for q in quotes if q["version"] == ver_b]
        replay_pool = (ver_a_quotes + ver_b_quotes)[:n_replays]

        async def replay_one(q: dict) -> bool:
            async with sem:
                resp = await client.get(f"{NGINX_URL}/quotes/{q['quote_id']}/replay")
                resp.raise_for_status()
                data = resp.json()
                return bool(data["match"]) and data["version"] == q["version"]

        replay_results = await asyncio.gather(*(replay_one(q) for q in replay_pool))
        replay_matches = sum(1 for ok in replay_results if ok)

    passed = (
        mixed_quotes == 0
        and line_sum_bad == 0
        and len(replay_pool) == n_replays
        and replay_matches == n_replays
        and ver_a in seen_versions
        and ver_b in seen_versions
    )
    return {
        "quotes_priced": len(quotes),
        "ver_a_count": len(ver_a_quotes),
        "ver_b_count": len(ver_b_quotes),
        "mixed_quotes": mixed_quotes,
        "line_sum_violations": line_sum_bad,
        "replays_checked": len(replay_pool),
        "replays_matched": replay_matches,
        "passed": passed,
    }


if __name__ == "__main__":
    import json

    res = asyncio.run(run_midload_publish())
    print(json.dumps(res, indent=2))
    raise SystemExit(0 if res["passed"] else 1)
