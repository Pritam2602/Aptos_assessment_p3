# Aptos P3 — Promotion and Pricing Engine

Deterministic promotion and pricing engine supporting item/category percentage & fixed discounts, `bxgy` (cheapest free), bundles, order-level spend thresholds, Nth-visit-in-month offers, and once-per-30-days customer limits across two stateless FastAPI replicas behind nginx with PostgreSQL.

## Run

Prerequisites: Docker and Docker Compose (Python 3.10+ with `httpx`, `asyncpg`, `pytest` on host if running harness/integration scripts from the host).

```bash
docker compose up --build -d
curl http://localhost:8000/health
```

Exposed ports (configurable via `NGINX_PORT` / `PG_PORT`):
* `http://localhost:8000` — nginx round-robin load balancer across `api1` and `api2`
* `http://localhost:8001` / `http://localhost:8002` — `api1` and `api2` direct ports (used by cross-replica race harness)
* `localhost:5433` — PostgreSQL 16 (avoids colliding with any local Postgres on `5432`)

### Sample End-to-End `curl` Flow

```bash
# 1. Create and publish a rule set
curl -s -X POST http://localhost:8000/rulesets \
  -H "Content-Type: application/json" \
  -d '{"rules":[{"id":"R-SHIRT40","type":"percent_off","target":{"categories":["shirts"]},"params":{"percent_bp":4000},"priority":5},{"id":"R-BXGY","type":"bxgy","params":{"buy":{"target":{"categories":["shirts"]},"qty":2},"get":{"target":{"categories":["caps"]},"qty":1}},"priority":10}]}'

curl -s -X POST http://localhost:8000/rulesets/2/publish

# 2. Price a cart (returns $34.00 = 3400 minor units, beating greedy $40.00)
curl -s -X POST http://localhost:8000/quotes \
  -H "Content-Type: application/json" \
  -d '{"customer_id":"C1","branch_id":"B1","visit_in_month":1,"lines":[{"line_id":"shirt","sku":"SHIRT-1","category":"shirts","unit_price_minor":2000,"qty":2},{"line_id":"cap","sku":"CAP-1","category":"caps","unit_price_minor":1000,"qty":1}]}'

# 3. Inspect or replay a stored quote under its recorded rule-set version
curl -s http://localhost:8000/quotes/<QUOTE_ID>
curl -s http://localhost:8000/quotes/<QUOTE_ID>/replay

# 4. Redeem quote -> inspect -> confirm/cancel -> partial-return refund -> simulate draft
curl -s -X POST http://localhost:8000/orders -H "Content-Type: application/json" -d '{"quote_id":"<QUOTE_ID>"}'
curl -s http://localhost:8000/orders/<ORDER_ID>
curl -s -X POST http://localhost:8000/orders/<ORDER_ID>/confirm
curl -s "http://localhost:8000/orders/<ORDER_ID>/refund?lines=shirt"
curl -s -X POST http://localhost:8000/simulate -H "Content-Type: application/json" -d '{"draft_version":2,"days":7,"limit":100}'
```

## Test

Pure engine, 40-cart golden pack (including 8 adversarial carts where greedy loses), Hypothesis oracle & spread property tests, and `PYTHONHASHSEED` determinism tests (runs in ~8 s with zero database required):

```bash
docker compose run --rm --no-deps -e SKIP_DB=1 api1 pytest -m "not integration" -v
```
*(Or locally if `hypothesis` is installed: `pytest -m "not integration" -v`)*

End-to-end integration tests against the running stack:

```bash
pytest tests/test_integration.py -v
```

## Harness

Run all invariant checks (pure engine + 40 golden + Hypothesis + determinism, 200 concurrent redemptions across both replicas, mid-load version publish + 200 historical replays, DB-wide quote/order exact line-sum scan, and worst-case 30-line/500-rule cart):

```bash
python -m harness.check_invariants
```

Run the chaos verification checks (`HOLD_SECONDS=2` abandoned-order expiry + `409` stale confirm guard, and `SIGKILL` of `api1` mid-race across `120` concurrent redemptions):

```bash
python -m harness.chaos_checks
```

Run the 2-minute k6 load test (30-line carts, 500 active rules, 200 rps):

```bash
docker compose --profile harness run --rm k6
```

### Measured Harness & Load Results

From `python -m harness.check_invariants` (against the running stack after the 24,000-quote load run):

```text
=== Aptos P3 Invariant Check Summary ===
Check                                                | Status | Detail
------------------------------------------------------------------------------------------------
Pure engine + 40 golden + Hypothesis + determinism   | PASS   | 57 passed, 1 deselected, 1 warning in 7.90s
200 concurrent redemptions (2 replicas, 1 customer)  | PASS   | winners=1, losers=199
Publish mid-load + 200 historical replays            | PASS   | mixed=0, replays=200/200
All stored quotes/orders exact line-sum              | PASS   | checked=39249, violations=0
Worst-case 30-line / 500-rule cart                   | PASS   | search=truncated, nodes=1001, time=25.62ms
------------------------------------------------------------------------------------------------
```

From `docker compose --profile harness run --rm k6` (2 minutes @ 200 rps, 30-line carts, 500 active rules):

```text
http_req_duration..............: avg=16.53ms min=8.25ms med=13.58ms max=528.93ms p(90)=24.04ms p(95)=30.99ms
http_req_failed................: 0.00%  0 out of 24003
http_reqs......................: 24003  198.567346/s
checks_succeeded...............: 100.00% 96004 out of 96004 (status 201, exact version, 30 lines, exact search)
```

## Design

See [docs/design.md](docs/design.md) (and [docs/design.pdf](docs/design.pdf)) for the component architecture, branch-and-bound + connected-components solver, threshold-trap handling, deterministic tie-breaking, consistency model, failure modes, and deliberate scope cuts. The 8 hand-worked greedy-loser cases are documented in [docs/greedy_cases.md](docs/greedy_cases.md).

## Known limits

* **Publish propagation window (~1–5 ms via `LISTEN`, ≤ 500 ms worst-case):** Replicas can temporarily serve `v` vs `v+1` right after `POST /rulesets/{v}/publish` returns; every quote records its own immutable version and never mixes rules across versions.
* **Deterministic 1,000-node cap:** Dense overlapping 30-line carts with coupled multi-unit and order-threshold groups stop deterministically at 1,000 nodes (`trace.search = "truncated"`), guaranteeing < 30 ms worst-case CPU and identical replay while trading optimality on extreme combinatorial inputs.
* **Quote log durability (`SET LOCAL synchronous_commit = off`):** `POST /quotes` skips waiting for disk `fsync` on the quote audit row so WSL2 Postgres stays well below 50 ms p95 at 200 rps; a sudden Postgres power loss could drop the last few milliseconds of unredeemed quotes, while `orders` and `promo_claims` remain strictly `synchronous_commit = on`.
* **Caller-trusted `visit_in_month` & line-level returns:** No server-side visit ledger, auth/RBAC, tax, or multi-currency support.
* **Commit cadence note:** The overnight sleep gap (~4.5 h) in the 24-hour schedule has no commits.

## Next week

* Scheduled `effective_at = now() + 2s` publish barrier so all replicas switch versions at the exact same timestamp.
* Sub-unit (`line_id:qty`) partial return support and an automated `hold_until` sweeper/metrics dashboard for truncated searches and p99 latency.
* GitHub Actions CI running unit, Hypothesis, and Docker Compose integration checks on every push.
