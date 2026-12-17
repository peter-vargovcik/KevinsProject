#!/bin/bash
# Smoke-test Indicators UART + dashboard APIs (run on the Pi).
set -e
BASE=http://127.0.0.1:8088
for i in 1 2 3 4 5 6 7 8 9 10; do
  if curl -sf "$BASE/api/health" >/dev/null; then break; fi
  sleep 1
done
curl -sf "$BASE/api/health"; echo

python3 - <<'PY'
import json, time, urllib.request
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
print("board_mode", s.get("mode"), "uart", s.get("uart_ready"))
print("indicator_before", s.get("indicator"))

for path in ("/api/indicator/left", "/api/indicator/right", "/api/indicator/hazard", "/api/indicator/off"):
    s = post(path, {})
    ind = s.get("indicator") or {}
    print(path, ind.get("mode"), ind.get("source"), s.get("last_event"))
    time.sleep(0.3)

s = post("/api/indicator/cfg", {"hold": 2000, "stopped_hold": 500, "blink": 400, "auto": 1})
ind = s.get("indicator") or {}
print("cfg", ind.get("hold"), ind.get("stopped_hold"), ind.get("blink"), ind.get("auto"))

s = post("/api/indicator/cfg/reload", {})
ind = s.get("indicator") or {}
print("reload", ind.get("hold"), ind.get("auto"), ind.get("mode"))

s = post(
    "/api/detection/cfg",
    {"emergency_indicators": "HAZARD", "emergency_mode": "GRADUAL_STOP"},
)
c = s.get("detection_cfg") or {}
print("emerg_ind", c.get("emergency_indicators"), "emerg_mode", c.get("emergency_mode"))

print("INDICATORS_SMOKE_DONE")
PY
