# Design Document — Promotion & Pricing Engine (P3)

> Draft before engine implementation (Phase 1). Fill in your own reasoning, verify the diagram matches the final build, and export to `docs/design.pdf` before submission.

## 1. Hard-Core Decisions

### 1.1 Best-Price Combinatorial Search (Branch-and-Bound)
- **Why greedy fails:** ...
- **State & pruning:** Remaining counts per SKU, exclusivity group choices (including multi-unit and order-level rules in the group), connected components, admissible upper bound, strict `<` pruning with explicit deterministic tie-break comparator.
- **Order-threshold trap at leaf:** When `best_per_unit` drops subtotal below an eligible `order_threshold.min_spend`, solve the bounded cap `item_saving <= subtotal_before_per_unit - T.min_spend`.
- **Latency budget:** Indexed lookup + connected components + 20,000-node / 25 ms hard cap (`trace.search = "truncated"`).

### 1.2 Deterministic Tie-Break
- Total order comparator: `(-total_saving, sorted_applied_rule_keys)` (`-priority`, `rule_id`, `unit_ids`).
- Zero hash-order dependence (no Python `set` iteration in output/trace construction; verified across `PYTHONHASHSEED`).

### 1.3 In-Memory Rule Indexing (No DB on Pricing Path)
- ...

### 1.4 Versioning, Atomic Publish, and Replay
- Immutable `rule_sets`, single-row `active_version`, `NOTIFY ruleset` + 500 ms fallback poll per uvicorn worker, read `(version, compiled)` once per request.
- Consistency model & stale-window trade-off (~1–5 ms typical via `LISTEN`, up to ~500 ms worst-case across replicas; monotonic per-quote snapshot).

### 1.5 Once-Per-30-Days Claims (`promo_claims`)
- Read-only quote, atomic upsert on `PK (customer_id, rule_id)` inside transaction at `POST /orders` (sorted `rule_id` lock order, rollback + reprice under `quote.version` on lost claim).
- `order_id` + `status = 'reserved'` guard on `/confirm` and `/cancel`; lazy 15-minute `hold_until` expiry.

### 1.6 Exact Integer Money & Largest-Remainder Spread
- All amounts in `bigint` minor units; percentages in basis points (`price * bp // 10000`).
- `spread()` (largest remainder, ties to last line) used for both **bundle** component allocation and **order-level** discount allocation; `fixed_off` capped at unit price.

## 2. Assumptions
- `bxgy` with overlapping `buy`/`get` pools: ...
- `stackable: true` stacking order / base: ...
- `nth_visit_in_month` semantics: ...
- Partial returns granularity: ...

## 3. Component Diagram
```mermaid
flowchart TB
    C["Client / Harness"] --> N["nginx :8000 (round-robin)"]
    N --> A1["api1 (FastAPI + pure engine)"]
    N --> A2["api2 (FastAPI + pure engine)"]
    A1 --> PG["Postgres 16"]
    A2 --> PG
```

## 4. Data Model
- `rule_sets`, `active_version`, `quotes`, `orders`, `promo_claims`

## 5. Failure Modes & Handling
| Failure mode | Impact | Handling |
| --- | --- | --- |
| Search exceeds 20k nodes / 25 ms | Sub-optimal quote risk | Return best found so far, flag `trace.search = "truncated"` |
| Replica misses `NOTIFY` | Stale rule version | 500 ms poll fallback; each quote stays internally consistent |
| Replica killed mid-redeem | Unconfirmed hold | 15-min `hold_until` lazy expiry; `order_id`-guarded confirm |
| Abandoned order | Locked 30-day promo | Lazy expiry after `HOLD_SECONDS` |
| Multi-claim partial failure | Deadlock / leaked claim | Sorted `rule_id` order + transaction rollback + reprice |

## 6. Deliberately Left Out
- Auth/RBAC, marketing UI, tax calculation, multi-currency, full refund settlement workflow, server-side visit-count tracking, cloud deploy, CI.
