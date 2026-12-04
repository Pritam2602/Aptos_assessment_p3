# Design Document — Promotion & Pricing Engine (P3)

**Author:** Swastik Dasgupta | **Target:** Sub-50 ms p95 at 200 rps with exact minor-unit money, deterministic replay, and cross-replica 30-day claim safety.

## 1. Component Architecture

```mermaid
flowchart TB
    C["Till / App / Harness (k6)"] --> N["nginx :8000 (round-robin)"]
    N --> A1["api1 (FastAPI × 4 workers)"]
    N --> A2["api2 (FastAPI × 4 workers)"]
    subgraph Worker["Stateless Worker"]
        R["Routes (Pydantic v2 boundary, ORJSON)"]
        E["Pure Engine (no I/O, no clock, no randomness)"]
        V["VersionCache: immutable (version, compiled)"]
    end
    A1 -.-> Worker
    A2 -.-> Worker
    A1 -- "quote INSERT · claim tx" --> PG["Postgres 16 (sole datastore)"]
    A2 -- "quote INSERT · claim tx" --> PG
    PG -. "NOTIFY ruleset + 500 ms poll" .-> A1
    PG -. "NOTIFY ruleset + 500 ms poll" .-> A2
```

* **Why Postgres is the sole datastore (no Redis):** Pricing runs entirely in worker memory (`price_cart`). The only shared mutable state is `active_version` (1 row) and `promo_claims` (`PK(customer_id, rule_id)`). Avoiding a second store eliminates dual-write drift while Postgres row locks and `LISTEN/NOTIFY` handle concurrency and invalidation atomically.
* **Why 4 `uvicorn` workers per replica:** Pricing is synchronous Python CPU (~4–8 ms). With 12 host cores, 4 workers per container (8 total) prevent event-loop starvation at 200 rps while capping total DB connections (`8 × 8 = 64 < 100`).

## 2. The Hard Core — Design Choices & Rationale

### 2.1 Best-Price Combinatorial Search (`app/engine/search.py`)
* **Why not greedy:** Locally maximal promotions lock units needed by better combinations or drop subtotal below an order spend threshold (e.g., 2 shirts @ 2,000 + cap @ 1,000: `bxgy` saves 1,000 → 4,000; `40% off shirts` saves 1,600 → **3,400**).
* **Why Branch-and-Bound + Connected Components (over DP / ILP):** Arbitrary overlap across `bxgy`, `bundle`, and exclusivity groups explodes bitmask DP states and external ILP solvers add FFI/container overhead. Partitioning `(SKUs, groups)` into independent connected components shrinks 30-line carts into small subproblems (`3.7–7.9 ms` across 500 rules), and merging identical units into `(sku, price_minor, count)` removes symmetric unit permutations.
* **Why dynamic `bxgy` generation & order-rule dominance filtering:** `bxgy` "cheapest free" depends on *remaining* cart units after earlier applications, so `bxgy` options regenerate dynamically per state (`price(get) ≤ min_price(buy)`). Ungrouped non-stackable fixed order rules always reachable at `min_possible_subtotal` prune dominated grouped order rules upfront, keeping connected components decoupled.
* **Why the Leaf Threshold-Trap Solver:** Greedily maximizing item discounts at a leaf can drop subtotal just under an `order_threshold.min_spend`. Whenever `sub_after_max < T.min_spend ≤ sub_before_item`, a bounded cap solver (`item_saving ≤ sub_before_item - T.min_spend`) evaluates skipping/downgrading item discounts to unlock `T`.
* **Why a Deterministic 1,000-Node Cap (No Wall-Clock Check):** Early testing with a 25 ms wall-clock cap caused replay mismatches (`162/200`) when CPU jitter changed where truncation occurred. Using a pure **1,000-node cap** makes even `trace.search = "truncated"` quotes 100% deterministic across replicas and months-later replays while bounding worst-case latency (~26 ms).

### 2.2 Deterministic Tie-Break & Exact Integer Money (`money.py`, `trace.py`)
* **Why explicit comparator + strict `<` pruning:** Branching multi-unit rules before per-unit rules means visit order alone would let lower-priority `bxgy` beat higher-priority item rules on ties. Comparing `(-total_saving, sorted_applied_keys)` with strict `<` pruning preserves exact `(-priority, rule_id)` ordering. Sorting all outputs and never iterating Python `set`s guarantees identical SHA-256 `trace_hash` across `PYTHONHASHSEED` 1 and 2.
* **Why integer minor units + largest-remainder `spread()` on bundles & orders:** Floats cause cent drift; naive truncation breaks line-sum invariants. All amounts use `bigint` minor units and floored basis points (`price * bp // 10_000`; `fixed_off` capped at unit price). Using `spread(D, weights)` (ties to later line) for both **multi-line bundles** and **order-level discounts** ensures `sum(line_discounts) == total_discount` always holds (1,000 across 3 lines → `333, 333, 334`; returning line 3 refunds `666`).

### 2.3 Versioning, Claims & Latency Trade-offs
| Table | Purpose | Key Invariant |
| --- | --- | --- |
| `rule_sets` | Immutable versioned JSON rules + checksum | Published rows are never mutated |
| `active_version` | Single-row (`id=1`) FK pointer | Atomic publish flip in one transaction |
| `quotes` | Stored request (incl. `at`), `version`, `result`, `trace_hash` | Exact historical replay |
| `orders` | `UNIQUE(quote_id)`, `version`, `status`, `result` | Repriced under `quote.version` if claim lost |
| `promo_claims` | `PK(customer_id, rule_id)`, `status`, `order_id`, `hold_until` | Postgres row lock serializes racing replicas |

* **Snapshot-per-request + eventual replica sync:** Reading `VersionManager.active` **once** at request start guarantees zero mixed-version quotes. `POST /rulesets/{v}/publish` flips `active_version` and emits `NOTIFY ruleset`; each worker runs `LISTEN ruleset` (~1–5 ms convergence) plus a 500 ms fallback poll. *Trade-off:* replicas can briefly serve `v` vs `v+1` (~1–5 ms), avoided only by an `effective_at` barrier (omitted to keep publish instant and clock-independent).
* **Why claim at `POST /orders` (not `POST /quotes`):** Quoting stays read-only so browsing never locks customer promos. At redeem, limited rules are sorted by `rule_id` (deadlock-free) and reserved inside **one transaction** via atomic upsert on `PK(customer_id, rule_id)`. If any claim fails, the transaction rolls back partial claims, excludes the lost rule, reprices under `quote.version`, and retries. `/confirm` and `/cancel` guard with `AND order_id = $3 AND status = 'reserved'`, rejecting expired holds with `409`.
* **Why `SET LOCAL synchronous_commit = off` on quote inserts only:** Under 200 rps on WSL2, synchronous `fsync` on quote audit rows adds tail latency. Deferring WAL flush only on `POST /quotes` (while keeping `orders` and `promo_claims` strictly `synchronous_commit = on`) yields **30.99 ms p95** (`0.00%` failures), trading at most milliseconds of unredeemed quote logs on sudden DB crash.
* **Draft simulation (`POST /simulate`):** Reprices recent stored quotes in memory under a draft version without mutating any persisted quote or order.

## 3. Assumptions, Failure Modes & Deliberate Cuts
* **Assumptions:** Overlapping `bxgy` pools require `price(get) ≤ min_price(buy)`; units take ≤ 1 `stackable:false` rule plus eligible `stackable:true` rules (additive, capped at unit price); `nth_visit_in_month` matches `visit_in_month == n`; partial returns are line-granular.

| Failure Mode | Impact | Handling |
| --- | --- | --- |
| Dense 500-rule search blowup | Latency > 50 ms | SKU/category index + connected components + deterministic 1,000-node cap (`truncated`) |
| Missed `NOTIFY` across workers | Stale cache | 500 ms fallback poll per worker; every quote records exact `version` |
| Abandoned order / `kill -9` | Locked 30-day promo | 15-min lazy `hold_until` expiry via DB `now()`; `order_id` guard prevents stale confirm |
| Multi-claim partial conflict | Deadlock / leaked claim | Sorted `rule_id` lock order + tx rollback + reprice under `quote.version` |

* **Deliberately left out (and remaining risks):** Auth/RBAC and marketing UI (callers are trusted); tax and multi-currency (assumes single-currency minor units); full refund settlement ledger (computes refund amounts only); server-side visit ledger (trusts caller `visit_in_month`); cloud deploy and CI (verified locally via Docker Compose and `check_invariants.py`).
