# Design Document — Promotion & Pricing Engine (P3)

**Author:** Swastik Dasgupta | **Target:** Sub-50 ms p95 pricing at 200 rps with exact money, deterministic replay, and cross-replica 30-day claim safety.

## 1. Component Architecture

```mermaid
flowchart TB
    C["Till / App / Harness"] --> N["nginx :8000 (round-robin)"]
    N --> A1["api1 (2 uvicorn workers)"]
    N --> A2["api2 (2 uvicorn workers)"]
    subgraph Worker["Each stateless worker"]
        R["Routes (schemas, ORJSON)"]
        E["Pure Engine (no I/O, no clock)"]
        V["VersionCache: immutable (version, compiled)"]
    end
    A1 -.-> Worker
    A2 -.-> Worker
    A1 -- "quote INSERT · claim tx" --> PG["Postgres 16 (single datastore)"]
    A2 -- "quote INSERT · claim tx" --> PG
    PG -. "NOTIFY ruleset + 500 ms poll" .-> A1
    PG -. "NOTIFY ruleset + 500 ms poll" .-> A2
```

Pricing runs purely in worker memory (`price_cart(cart, context, compiled_ruleset, excluded_rules)`). Postgres is hit once after pricing to persist the quote, and transactionally at order redemption to claim limited offers.

## 2. The Hard Core & Key Design Decisions

### 2.1 Best-Price Combinatorial Search (`app/engine/search.py`)
Greedy fails whenever a locally large promotion consumes units needed by a higher-total combination or pushes subtotal below an order threshold (e.g., 2 shirts at 2,000 + 1 cap at 1,000: `buy 2 shirts get cap free` saves 1,000 → total 4,000; `40% off shirts` saves 1,600 → total **3,400**).

1. **Candidate filtering & connected components:** Lookup matching rules via pre-built `by_sku` and `by_category` indexes, filter by `at`, `branch_id`, and `visit_in_month`. Merge identical units into `(sku, price_minor, count)` so symmetric unit permutations are never explored. Partition `(SKUs, exclusivity groups)` into independent connected components when no `order_threshold` couples them.
2. **Branch-and-bound over groups and multi-unit rules:** Branch only on (a) exclusivity groups with ≥ 2 active candidate rules (governing per-unit, multi-unit, and order-level rules in that group) and (b) application counts/SKU picks of `bxgy` and `bundle` rules.
3. **Exact leaf evaluation + threshold-trap solver:** Once group choices and multi-unit allocations are fixed, per-unit rules (`percent_off`, `fixed_off`) are independent per remaining unit. If an eligible `order_threshold` `T` has `subtotal_before_per_unit >= T.min_spend` but `best_per_unit` drops the subtotal below `T.min_spend`, the leaf also solves the bounded cap `item_saving <= subtotal_before_per_unit - T.min_spend` so the engine can deliberately skip/downgrade item discounts to unlock `T`.
4. **Admissible upper bound & search budget:** `bound = savings_so_far + sum(max_possible_unit_saving) + max_possible_order_saving`. Prune only with strict `<` against `best`. Hard cap of **20,000 nodes or 25 ms** returns the best valid total found so far and marks `trace.search = "truncated"`.

### 2.2 Deterministic Tie-Break
Candidate solutions are ordered by `(-total_saving, sorted_applied_keys)` where each applied rule key is `(-priority, rule_id, sorted_unit_ids)`. Strict `<` pruning ensures equal-total branches with better tie-break keys are never discarded. All internal dicts/lists are sorted before trace serialization and hashing—never iterating Python `set`s—giving identical SHA-256 `trace_hash` across replicas and `PYTHONHASHSEED` values.

### 2.3 Exact Integer Money & Spread (`app/engine/money.py`)
All money uses `bigint` minor units; percentages use integer basis points (`price * bp // 10_000`, floored). `fixed_off` is capped at `unit_price`. Both **multi-line `bundle` savings** and **order-level threshold savings** are allocated across participating lines via largest-remainder `spread(D, weights)`: `base_i = (D * w_i) // W`, then `+1` to the `D - sum(base_i)` lines with largest `(D * w_i) % W` (ties broken to the **later line**). Thus `sum(line_discounts) == total_discount` holds universally, and partial return refund for line `L` is `line_raw - line_total_discount`.

### 2.4 Data Model & Consistency Model
| Table | Purpose | Key Invariant |
| --- | --- | --- |
| `rule_sets` | Immutable versioned JSON rules + checksum | Published rows are never mutated |
| `active_version` | Single-row (`id=1`) FK pointer | Atomic publish flip in one transaction |
| `quotes` | Stored request (incl. `at`), `version`, `result`, `trace_hash` | Exact historical replay |
| `orders` | `UNIQUE(quote_id)`, `version`, `status`, `result` | Repriced under `quote.version` if claim lost |
| `promo_claims` | `PK(customer_id, rule_id)`, `status`, `order_id`, `hold_until` | Postgres row lock serializes racing replicas |

* **Intra-quote consistency:** Each request reads `VersionManager.active` **once** at entry; a quote can never mix rules from two versions.
* **Cross-replica publish consistency:** `POST /rulesets/{v}/publish` updates `active_version` and emits `NOTIFY ruleset`. Each uvicorn worker runs `LISTEN ruleset` (~1–5 ms convergence) plus a 500 ms fallback poll. **Honest trade-off:** during that short window after publish, replicas can serve `v` vs `v+1`, though every quote is internally consistent and tagged with its version.
* **Once-per-30-days claims:** Quoting is read-only. At `POST /orders`, limited rules in the chosen solution are sorted by `rule_id` (preventing deadlocks) and reserved inside **one transaction** via `INSERT ... ON CONFLICT (customer_id, rule_id) DO UPDATE ... WHERE status = 'released' OR (status = 'reserved' AND hold_until < now()) OR (status = 'consumed' AND claimed_at < now() - interval '30 days')`. If any claim fails, the transaction rolls back (releasing partial claims), excludes the lost rule, reprices under `quote.version`, and retries. `/confirm` and `/cancel` guard updates with `AND order_id = $3 AND status = 'reserved'`, rejecting stale expired holds with `409`.

## 3. Assumptions
* **Overlapping `bxgy` pools:** Within one `bxgy` application, matched `get` units must satisfy `price(get) <= min_price(buy)` so the cheapest units in the matched set are free.
* **`stackable: true` rules:** A unit takes at most one `stackable: false` rule plus all eligible `stackable: true` rules (additive on original unit price, total capped at unit price).
* **`nth_visit_in_month`:** Modifier on any rule (`conditions.nth_visit_in_month`); matches `visit_in_month == n`.
* **Partial returns:** `GET /orders/{id}/refund?lines=...` operates at line granularity.

## 4. Failure Modes & Handling
| Failure Mode | Impact | Handling |
| --- | --- | --- |
| Combinatorial explosion (500 rules) | Latency spike > 50 ms | SKU/category index + connected components + 20k node / 25 ms cap (`truncated`) |
| Missed `NOTIFY` across workers | Stale ruleset cache | 500 ms polling fallback per worker; each quote records exact `version` |
| Abandoned checkout / `kill -9` | Locked 30-day promo | Lazy expiry after `HOLD_SECONDS` (15 min) via DB `now()`; `order_id` guard on confirm |
| Multi-claim partial conflict | Deadlock or leaked claim | Sorted `rule_id` lock order + tx rollback + reprice under `quote.version` |
| WSL2 Postgres `fsync` bottleneck | `POST /quotes` p95 > 50 ms | `orjson` codecs + tuned pool; fallback `SET LOCAL synchronous_commit = off` on quote insert only |

## 5. Deliberately Left Out
* Authentication/RBAC, marketing admin UI, tax calculation, multi-currency conversion, full payment/refund ledger workflow, server-side visit-count tracking (trusts caller `visit_in_month`), cloud deployment, and CI pipeline.
