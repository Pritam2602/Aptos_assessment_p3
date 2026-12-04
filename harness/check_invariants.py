"""Single-command invariant checker printing a PASS/FAIL summary table."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time

import asyncpg

from app.engine.compile import compile_ruleset
from app.engine.search import price_cart
from harness.gen_carts import generate_cart
from harness.gen_rules import generate_rules
from harness.publish_midload import run_midload_publish
from harness.race_claims import run_race

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://pricing:pricing@localhost:5433/pricing")


async def check_db_line_sums() -> tuple[bool, str]:
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        q_rows = await conn.fetch("SELECT id, total_minor, result FROM quotes")
        o_rows = await conn.fetch("SELECT id, total_minor, result FROM orders")
    finally:
        await conn.close()

    bad = 0
    for row in list(q_rows) + list(o_rows):
        res = json.loads(row["result"]) if isinstance(row["result"], str) else row["result"]
        line_sum = sum(l["total_discount_minor"] for l in res["lines"])
        if (
            line_sum != res["total_discount_minor"]
            or res["raw_total_minor"] - line_sum != int(row["total_minor"])
        ):
            bad += 1

    total_checked = len(q_rows) + len(o_rows)
    return bad == 0, f"checked={total_checked}, violations={bad}"


def check_worst_case_search() -> tuple[bool, str]:
    # Worst-case overlapping bxgy + bundle + groups across 30 lines, 500 rules
    rules = generate_rules(500, seed=99, version=1)
    rs = compile_ruleset(1, rules)
    cart = generate_cart(n_lines=30, seed=555)
    t0 = time.perf_counter()
    res = price_cart(cart, {"branch_id": "B1", "at": "2026-12-04T12:00:00Z", "visit_in_month": 1}, rs)
    ms = (time.perf_counter() - t0) * 1000.0
    trace = res["trace"]
    ok = sum(l["total_discount_minor"] for l in res["lines"]) == res["total_discount_minor"]
    return ok, f"search={trace['search']}, nodes={trace['nodes_visited']}, time={ms:.2f}ms"


def main() -> None:
    rows: list[tuple[str, bool, str]] = []

    # 1. Pure engine + golden + Hypothesis + determinism inside container (if docker available) or local pytest
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-m", "not integration", "-q"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 and "No module named 'hypothesis'" in (proc.stdout + proc.stderr):
        proc = subprocess.run(
            ["docker", "compose", "run", "--rm", "--no-deps", "-v", f"{os.getcwd()}:/srv", "-e", "SKIP_DB=1", "api1", "pytest", "-m", "not integration", "-q"],
            capture_output=True,
            text=True,
        )
    last_line = (proc.stdout.strip().splitlines() or ["failed"])[-1]
    rows.append(("Pure engine + 40 golden + Hypothesis + determinism", proc.returncode == 0, last_line))

    # 2. Race claims across 2 replicas
    race_res = asyncio.run(run_race(200))
    rows.append((
        "200 concurrent redemptions (2 replicas, 1 customer)",
        race_res["passed"],
        f"winners={race_res['winners']}, losers={race_res['losers_with_reason']}",
    ))

    # 3. Publish mid-load + 200 replays
    mid_res = asyncio.run(run_midload_publish(320, 200))
    rows.append((
        "Publish mid-load + 200 historical replays",
        mid_res["passed"],
        f"mixed={mid_res['mixed_quotes']}, replays={mid_res['replays_matched']}/{mid_res['replays_checked']}",
    ))

    # 4. DB-wide quote + order exact line sum scan
    db_ok, db_msg = asyncio.run(check_db_line_sums())
    rows.append(("All stored quotes/orders exact line-sum", db_ok, db_msg))

    # 5. Worst-case 30-line / 500-rule search check
    wc_ok, wc_msg = check_worst_case_search()
    rows.append(("Worst-case 30-line / 500-rule cart", wc_ok, wc_msg))

    print("\n=== Aptos P3 Invariant Check Summary ===")
    print(f"{'Check':<52} | {'Status':<6} | Detail")
    print("-" * 96)
    all_ok = True
    for name, ok, detail in rows:
        status = "PASS" if ok else "FAIL"
        all_ok = all_ok and ok
        print(f"{name:<52} | {status:<6} | {detail}")
    print("-" * 96)
    raise SystemExit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
