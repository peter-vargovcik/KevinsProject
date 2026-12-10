#!/bin/bash
set -e
BASE=http://127.0.0.1:8088
for i in 1 2 3 4 5 6 7 8 9 10; do
  if curl -sf "$BASE/api/health" >/dev/null; then break; fi
  sleep 1
done
curl -sf "$BASE/api/health"; echo

python3 - <<'PY'
import json, urllib.request
BASE="http://127.0.0.1:8088"

def get(path):
    with urllib.request.urlopen(BASE+path) as r:
        return json.load(r)

def post(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        BASE+path, data=data, method="POST",
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    with urllib.request.urlopen(req) as r:
        return json.load(r)

s = get("/api/state")
c = s.get("detection_cfg") or {}
print("emergency_mode", c.get("emergency_mode"))
print("gradual_stop_ms", c.get("gradual_stop_ms"))
print("board_mode", s.get("mode"))

s = post("/api/detection/cfg", {"emergency_mode": "GRADUAL_STOP", "gradual_stop_ms": 1500})
c = s.get("detection_cfg") or {}
print("cfg_ok", c.get("emergency_mode"), c.get("gradual_stop_ms"))

try:
    s = post("/api/gradstop", {})
    print("gradstop_post", s.get("error") or s.get("last_event"), "mode", s.get("mode"))
except Exception as e:
    print("gradstop_post_err", e)

import time
for i in range(8):
    time.sleep(0.5)
    s = get("/api/state")
    print("t", s.get("mode"), s.get("last_event"))
print("GRADSTOP_SMOKE_DONE")
PY
