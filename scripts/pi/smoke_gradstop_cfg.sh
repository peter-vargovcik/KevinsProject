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
BASE = "http://127.0.0.1:8088"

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

s = post("/api/gradstop/cfg", {"duration_ms": 1800})
print(
    "cfg",
    (s.get("gradual_stop") or {}).get("duration_ms"),
    (s.get("detection_cfg") or {}).get("gradual_stop_ms"),
)
s = post("/api/gradstop/cfg/reload", {})
print("reload", (s.get("gradual_stop") or {}).get("duration_ms"))
print("GRADSTOP_UI_OK")
PY
