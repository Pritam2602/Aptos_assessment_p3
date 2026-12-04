import http from "k6/http";
import { check, sleep } from "k6";

const BASE_URL = __ENV.BASE_URL || "http://nginx:80";
const DURATION = __ENV.DURATION || "120s";
const RPS = Number(__ENV.RPS || "200");

function makeRules500() {
  const rules = [];
  for (let i = 0; i < 500; i++) {
    const prio = (i % 40) + 1;
    const grp = i % 3 === 0 ? `G-${i % 60}` : null;
    const branch = i % 5 === 0 ? "B1" : "*";
    const skuIdx = i % 250;
    const catIdx = i % 50;
    const mod = i % 20;
    if (mod < 9) {
      rules.push({
        id: `R-K6-${String(i).padStart(4, "0")}`,
        type: "percent_off",
        target: i % 3 !== 0
          ? { skus: [`SKU-${String(skuIdx).padStart(3, "0")}`] }
          : { categories: [`cat-${String(catIdx).padStart(2, "0")}`] },
        params: { percent_bp: 500 + (i % 4) * 500 },
        priority: prio,
        group: grp,
        stackable: i % 7 === 0,
        conditions: { branches: [branch] },
      });
    } else if (mod < 17) {
      rules.push({
        id: `R-K6-${String(i).padStart(4, "0")}`,
        type: "fixed_off",
        target: i % 3 !== 0
          ? { skus: [`SKU-${String(skuIdx).padStart(3, "0")}`] }
          : { categories: [`cat-${String(catIdx).padStart(2, "0")}`] },
        params: { off_minor: 100 + (i % 4) * 100 },
        priority: prio,
        group: grp,
        stackable: i % 9 === 0,
        conditions: { branches: [branch] },
      });
    } else if (mod === 17) {
      rules.push({
        id: `R-K6-${String(i).padStart(4, "0")}`,
        type: "bxgy",
        params: {
          buy: { target: { skus: [`SKU-${String(skuIdx).padStart(3, "0")}`] }, qty: 2 },
          get: { target: { skus: [`SKU-${String((skuIdx + 1) % 250).padStart(3, "0")}`] }, qty: 1 },
          max_applications: 1,
        },
        priority: prio,
        group: grp,
        conditions: { branches: [branch] },
      });
    } else if (mod === 18) {
      rules.push({
        id: `R-K6-${String(i).padStart(4, "0")}`,
        type: "bundle",
        params: {
          components: [
            { target: { skus: [`SKU-${String(skuIdx).padStart(3, "0")}`] }, qty: 1 },
            { target: { skus: [`SKU-${String((skuIdx + 3) % 250).padStart(3, "0")}`] }, qty: 1 },
          ],
          price_minor: 1800,
          max_applications: 1,
        },
        priority: prio,
        group: grp,
        conditions: { branches: [branch] },
      });
    } else {
      rules.push({
        id: `R-K6-${String(i).padStart(4, "0")}`,
        type: "order_threshold",
        params: { min_spend_minor: 25000 + (i % 3) * 10000, off_minor: 1000 },
        priority: prio,
        group: null,
        conditions: { branches: [branch] },
      });
    }
  }
  return rules;
}

function makeCarts30() {
  const carts = [];
  for (let c = 0; c < 10; c++) {
    const lines = [];
    for (let l = 0; l < 30; l++) {
      const skuNum = (c * 17 + l * 7) % 250;
      lines.push({
        line_id: `L${l + 1}`,
        sku: `SKU-${String(skuNum).padStart(3, "0")}`,
        category: `cat-${String(skuNum % 50).padStart(2, "0")}`,
        unit_price_minor: 1000 + ((skuNum % 5) * 300),
        qty: (l % 3) + 1,
      });
    }
    carts.push(lines);
  }
  return carts;
}

const CARTS = makeCarts30();

export const options = {
  scenarios: {
    quotes_200rps: {
      executor: "constant-arrival-rate",
      rate: RPS,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: 40,
      maxVUs: 120,
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<50"],
    http_req_failed: ["rate<0.001"],
  },
};

export function setup() {
  const headers = { "Content-Type": "application/json" };
  const draftRes = http.post(`${BASE_URL}/rulesets`, JSON.stringify({ rules: makeRules500() }), { headers });
  if (draftRes.status !== 201) {
    throw new Error(`Failed to create ruleset: ${draftRes.status} ${draftRes.body}`);
  }
  const version = draftRes.json("version");
  const pubRes = http.post(`${BASE_URL}/rulesets/${version}/publish`);
  if (pubRes.status !== 200) {
    throw new Error(`Failed to publish ruleset v${version}: ${pubRes.status}`);
  }
  // Wait briefly so all workers refresh active_version
  sleep(0.8);
  return { version };
}

export default function (data) {
  const idx = (__VU + __ITER) % CARTS.length;
  const payload = JSON.stringify({
    customer_id: `k6-cust-${__VU}`,
    branch_id: "B1",
    visit_in_month: 1,
    lines: CARTS[idx],
  });
  const res = http.post(`${BASE_URL}/quotes`, payload, {
    headers: { "Content-Type": "application/json" },
  });
  check(res, {
    "status 201": (r) => r.status === 201,
    "exact version": (r) => r.json("version") === data.version,
    "30 lines": (r) => r.json("lines").length === 30,
    "exact search": (r) => r.json("trace.search") === "exact",
  });
}
