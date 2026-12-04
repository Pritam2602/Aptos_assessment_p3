"""Integration tests against the live Docker Compose stack (nginx :8000, api1 :8001, api2 :8002)."""

from __future__ import annotations

import os
import time
import uuid
import httpx
import pytest

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000")
API1_URL = os.environ.get("API1_URL", "http://localhost:8001")
API2_URL = os.environ.get("API2_URL", "http://localhost:8002")

pytestmark = pytest.mark.integration


def _wait_replicas_on_version(version: int, timeout_s: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_s
    with httpx.Client(timeout=5.0) as client:
        while time.monotonic() < deadline:
            r1 = client.get(f"{API1_URL}/health").json()
            r2 = client.get(f"{API2_URL}/health").json()
            if r1["active_version"] == version and r2["active_version"] == version:
                return
            time.sleep(0.05)
    raise AssertionError(f"Replicas did not converge to version {version}")


def test_end_to_end_quote_replay_order_claim_cancel_confirm_refund() -> None:
    cust = f"cust-{uuid.uuid4().hex[:8]}"
    rules_v = [
        {
            "id": "R-LIM10",
            "type": "order_threshold",
            "params": {"min_spend_minor": 3000, "off_minor": 1000},
            "limit": {"per_customer_days": 30},
            "priority": 10,
        },
        {
            "id": "R-FALLBACK",
            "type": "fixed_off",
            "target": {"skus": ["SKU-A"]},
            "params": {"off_minor": 100},
            "priority": 1,
        },
    ]

    with httpx.Client(base_url=BASE_URL, timeout=5.0) as client:
        # 1. Create & publish ruleset
        draft = client.post("/rulesets", json={"rules": rules_v})
        assert draft.status_code == 201
        ver = draft.json()["version"]

        pub = client.post(f"/rulesets/{ver}/publish")
        assert pub.status_code == 200
        _wait_replicas_on_version(ver)

        cart_req = {
            "customer_id": cust,
            "branch_id": "B1",
            "visit_in_month": 1,
            "lines": [
                {"line_id": "L1", "sku": "SKU-A", "category": "c", "unit_price_minor": 1000, "qty": 1},
                {"line_id": "L2", "sku": "SKU-B", "category": "c", "unit_price_minor": 1000, "qty": 1},
                {"line_id": "L3", "sku": "SKU-C", "category": "c", "unit_price_minor": 1000, "qty": 1},
            ],
        }

        # 2. Quote 1 & Quote 2 optimistically include R-LIM10 (3000 - 1000 = 2000)
        q1 = client.post("/quotes", json=cart_req).json()
        q2 = client.post("/quotes", json=cart_req).json()
        assert q1["version"] == ver
        assert q1["total_minor"] == 2000
        assert [l["total_discount_minor"] for l in q1["lines"]] == [333, 333, 334]

        # Publish a new empty version to verify replay + redeem still use `ver`!
        draft_next = client.post("/rulesets", json={"rules": []}).json()
        client.post(f"/rulesets/{draft_next['version']}/publish")
        _wait_replicas_on_version(draft_next["version"])

        replay = client.get(f"/quotes/{q1['quote_id']}/replay").json()
        assert replay["match"] is True
        assert replay["version"] == ver

        # 3. Redeem Q1 -> wins R-LIM10 (total 2000)
        o1 = client.post("/orders", json={"quote_id": q1["quote_id"]})
        assert o1.status_code == 201
        o1_data = o1.json()
        assert o1_data["total_minor"] == 2000
        assert o1_data["version"] == ver

        # Double-redeem same quote -> 409 Conflict; GET /quotes/{id} & GET /orders/{id} succeed
        assert client.post("/orders", json={"quote_id": q1["quote_id"]}).status_code == 409
        assert client.get(f"/quotes/{q1['quote_id']}").json()["total_minor"] == 2000
        assert client.get(f"/orders/{o1_data['order_id']}").json()["status"] == "reserved"

        # Refund check on L3 (666) and multi-line L1,L3 (667 + 666 = 1333)
        refund = client.get(f"/orders/{o1_data['order_id']}/refund", params={"lines": "L3"})
        assert refund.status_code == 200
        assert refund.json()["refund_minor"] == 666
        refund_multi = client.get(f"/orders/{o1_data['order_id']}/refund", params={"lines": "L1,L3"})
        assert refund_multi.status_code == 200
        assert refund_multi.json()["refund_minor"] == 1333

        # 4. Redeem Q2 while O1 holds claim -> loses R-LIM10, repriced under `ver` with R-FALLBACK!
        o2 = client.post("/orders", json={"quote_id": q2["quote_id"]})
        assert o2.status_code == 201
        o2_data = o2.json()
        assert o2_data["version"] == ver
        assert o2_data["total_minor"] == 2900
        assert {"rule": "R-LIM10", "reason": "customer_limit_used"} in o2_data["trace"]["rejected"]

        # 5. Cancel O1 -> releases claim; Quote 3 under `ver` (re-publish `ver`) can claim R-LIM10 again!
        assert client.post(f"/orders/{o1_data['order_id']}/cancel").status_code == 200
        client.post(f"/rulesets/{ver}/publish")
        _wait_replicas_on_version(ver)

        q3 = client.post("/quotes", json=cart_req).json()
        o3 = client.post("/orders", json={"quote_id": q3["quote_id"]})
        assert o3.status_code == 201
        assert o3.json()["total_minor"] == 2000

        # Confirm O3 consumes claim permanently for 30 days
        assert client.post(f"/orders/{o3.json()['order_id']}/confirm").status_code == 200
        q4 = client.post("/quotes", json=cart_req).json()
        o4 = client.post("/orders", json={"quote_id": q4["quote_id"]})
        assert o4.status_code == 201
        assert o4.json()["total_minor"] == 2900

        # 6. Simulate a draft ruleset against recent quotes without mutating state
        sim_draft = client.post(
            "/rulesets",
            json={"rules": [{"id": "R-SIM50", "type": "order_threshold", "params": {"min_spend_minor": 1000, "off_minor": 1500}}]},
        ).json()
        sim = client.post("/simulate", json={"draft_version": sim_draft["version"], "days": 7, "limit": 20})
        assert sim.status_code == 200
        sim_data = sim.json()
        assert sim_data["draft_version"] == sim_draft["version"]
        assert sim_data["quotes_evaluated"] >= 4
