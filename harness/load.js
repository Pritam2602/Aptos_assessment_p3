import http from "k6/http";
import { check } from "k6";

const BASE_URL = __ENV.BASE_URL || "http://nginx:80";

export const options = {
  scenarios: {
    health_smoke: {
      executor: "constant-arrival-rate",
      rate: 20,
      timeUnit: "1s",
      duration: "5s",
      preAllocatedVUs: 10,
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<50"],
  },
};

export default function () {
  const res = http.get(`${BASE_URL}/health`);
  check(res, { "status is 200": (r) => r.status === 200 });
}
