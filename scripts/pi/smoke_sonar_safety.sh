#!/bin/bash
# Smoke-test sonar-safety UART + dashboard APIs (run on the Pi).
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
print("front_before", (s.get("pullover") or {}).get("front"))
print("safety_before", s.get("sonar_safety"))

s = post("/api/pullover/cfg", {"front": 40})
print("front", (s.get("pullover") or {}).get("front"))

s = post("/api/sonar/safety", {
    "blind_ms": 200,
    "hold_ms": 120,
    "spike_cm": 40,
    "slow_cm": 20,
    "slow_pct": 50,
    "ping_gap_ms": 60,
})
sf = s.get("sonar_safety") or {}
print("safety", sf.get("blind_ms"), sf.get("hold_ms"), sf.get("spike_cm"),
      sf.get("slow_cm"), sf.get("slow_pct"), sf.get("ping_gap_ms"))

s = post("/api/sonar/safety/reload", {})
sf = s.get("sonar_safety") or {}
print("reload", sf.get("blind_ms"), sf.get("ping_gap_ms"))

s = post("/api/timedpull/cfg", {"turn_ms": 1400})
print("turn_ms", (s.get("timed_pull") or {}).get("turn_ms"))
s = post("/api/timedpull/cfg", {"turn_ms": 1500})
print("turn_ms_restored", (s.get("timed_pull") or {}).get("turn_ms"))

html = urllib.request.urlopen(BASE + "/").read().decode("utf-8", "replace")
for needle in ("Blind time", "cfg-card", "btnApplySonarSafety", "ssBlindBox"):
    print("html", needle, needle in html)

print("SONAR_SAFETY_SMOKE_DONE")
PY
