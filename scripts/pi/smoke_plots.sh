#!/bin/bash
# Smoke-test Plots tab APIs and HTML (run on the Pi).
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

orig = (get("/api/state").get("plots") or {})
print("plots_before", orig)

hist = None
for _ in range(12):
    hist = get("/api/plots/history?seconds=10")
    if hist.get("count", 0) > 0:
        break
    time.sleep(0.3)
print("history_count", hist.get("count"), "sample_ms", hist.get("sample_ms"))
if not hist.get("count"):
    raise SystemExit("no plot samples")
sample = hist["samples"][-1]
for key in ("t_ms", "front", "thr_out", "rc_ok", "mode"):
    if key not in sample:
        raise SystemExit("missing sample key " + key)
print("last_sample_mode", sample.get("mode"), "front", sample.get("front"))

html = urllib.request.urlopen(BASE + "/").read().decode("utf-8", "replace")
for needle in ('data-tab="plots"', 'id="tab-plots"', "plotCharts", "btnPlotCsv", "Health check"):
    print("html", needle, needle in html)
    if needle not in html:
        raise SystemExit("html missing " + needle)

s = post("/api/plots/cfg", {
    "preset": "health",
    "window_s": 60,
    "layout": "split",
    "y_mode": "manual",
    "y_min": -1,
    "y_max": 10,
    "series": ["front", "left", "right", "uart_ready", "rc_ok", "pred_conf", "wrong_streak"],
})
plots = s.get("plots") or {}
print("cfg", plots.get("preset"), plots.get("window_s"), plots.get("layout"), plots.get("y_mode"), plots.get("series"))
if plots.get("layout") != "split" or plots.get("window_s") != 60:
    raise SystemExit("cfg round-trip failed")

state = get("/api/state").get("plots") or {}
print("state_cfg", state.get("layout"), state.get("window_s"))

# restore previous view
restore = orig or {
    "preset": "monitoring",
    "window_s": 30,
    "layout": "overlay",
    "y_mode": "auto",
    "y_min": 0,
    "y_max": 100,
    "series": ["front", "left", "right", "thr_out", "rc_ok"],
}
s = post("/api/plots/cfg", restore)
print("restored", (s.get("plots") or {}).get("preset"), (s.get("plots") or {}).get("layout"))

clr = post("/api/plots/clear", {})
print("clear", clr)
time.sleep(0.5)
hist2 = get("/api/plots/history?seconds=10")
print("history_after_clear", hist2.get("count"))
if hist2.get("count", 0) <= 0:
    raise SystemExit("sampler did not resume after clear")

print("PLOTS_SMOKE_DONE")
PY
