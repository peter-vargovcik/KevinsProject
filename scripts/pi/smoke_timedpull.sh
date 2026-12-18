#!/bin/bash
# Smoke-test Timed pull UART + dashboard APIs (run on the Pi).
set -e
BASE=http://127.0.0.1:8088
for i in 1 2 3 4 5 6 7 8 9 10; do
  if curl -sf "$BASE/api/health" >/dev/null; then break; fi
  sleep 1
done
curl -sf "$BASE/api/health"; echo

python3 - <<'PY'
import json, urllib.request
BASE = "http://127.0.0.1:8088"

def get(path):
    with urllib.request.urlopen(BASE + path) as r:
        return json.load(r)

def post(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    with urllib.request.urlopen(req) as r:
        return json.load(r)

s = get("/api/state")
print("uart", s.get("uart_ready"), "mode", s.get("mode"))
print("timed_pull_before", s.get("timed_pull"))

s = post("/api/timedpull/cfg", {
    "creep_pct": 12,
    "creep_ms": 800,
    "steer_pct": 35,
    "turn_thr_pct": 10,
    "turn_ms": 1500,
    "straight_thr_pct": 0,
    "straight_ms": 400,
    "sonar_interrupt": True,
    "interrupt_cm": 10,
})
tp = s.get("timed_pull") or {}
print("cfg", tp.get("creep_pct"), tp.get("turn_ms"), tp.get("sonar_interrupt"), tp.get("interrupt_cm"))

s = post("/api/timedpull/cfg/reload", {})
tp = s.get("timed_pull") or {}
print("reload", tp.get("steer_pct"), tp.get("sonar_interrupt"))

s = post("/api/detection/cfg", {
    "emergency_mode": "TIMED_PULL",
    "emergency_indicators": "HAZARD",
    "pullover_side": "RIGHT",
})
c = s.get("detection_cfg") or {}
print("emerg", c.get("emergency_mode"), c.get("emergency_indicators"))

print("TIMEDPULL_SMOKE_DONE")
PY
