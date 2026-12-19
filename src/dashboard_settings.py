"""Global dashboard settings JSON for the car UI (Pi).

Default path: <project>/data/dashboard_settings.json
Override with env DASHBOARD_SETTINGS_PATH.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = _PROJECT_ROOT / "data" / "dashboard_settings.json"

DEFAULTS: dict[str, Any] = {
    "detection": {
        "wrong_streak_n": 5,
        "confidence_min": 0.60,
        "none_resets_streak": True,
        "correct_resets_streak": True,
        "pullover_side": "RIGHT",
        "emergency_mode": "GRADUAL_STOP",
        "emergency_indicators": "HAZARD",
        "gradual_stop_ms": 2500,
        "auto_pullover_enable": True,
        "cooldown_ms": 15000,
        "disarm_after_pullover": False,
        "process_every_n": 2,
        "preview_enable": True,
        "jpeg_quality": 65,
    },
    "pullover": {
        "side": 10,
        "band": 2,
        "front": 40,
        "creep": 10,
        "steer": 28,
        "stable": 400,
        "timeout": 15000,
    },
    "sonar_safety": {
        "blind_ms": 200,
        "hold_ms": 250,
        "spike_cm": 40,
        "slow_cm": 20,
        "slow_pct": 50,
        "ping_gap_ms": 60,
    },
    "timed_pull": {
        "creep_pct": 12,
        "creep_ms": 800,
        "steer_pct": 35,
        "turn_thr_pct": 10,
        "turn_ms": 1500,
        "straight_thr_pct": 0,
        "straight_ms": 400,
        "sonar_interrupt": True,
        "interrupt_cm": 10,
    },
    "gradual_stop": {
        "duration_ms": 2500,
    },
    "indicator": {
        "hold": 2000,
        "stopped_hold": 500,
        "blink": 400,
        "deadband": 80,
        "thr_deadband": 50,
        "release": 400,
        "auto": True,
    },
    "drive": {
        "forward_cap": 25,
        "reverse_cap": 25,
        "joystick_ms": 280,
    },
    "plots": {
        "preset": "monitoring",
        "window_s": 30,
        "layout": "overlay",
        "y_mode": "auto",
        "y_min": 0,
        "y_max": 100,
        "series": [
            "front",
            "left",
            "right",
            "thr_out",
            "rc_ok",
        ],
    },
}

_lock = threading.Lock()


def settings_path() -> Path:
    env = os.environ.get("DASHBOARD_SETTINGS_PATH", "").strip()
    if env:
        return Path(env)
    return DEFAULT_PATH


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for key, val in (overlay or {}).items():
        if key in out and isinstance(out[key], dict) and isinstance(val, dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = deepcopy(val)
    return out


def load_settings() -> dict[str, Any]:
    path = settings_path()
    with _lock:
        if not path.is_file():
            return deepcopy(DEFAULTS)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return deepcopy(DEFAULTS)
            return _deep_merge(DEFAULTS, data)
        except Exception:
            return deepcopy(DEFAULTS)


def save_settings(data: dict[str, Any]) -> dict[str, Any]:
    """Merge with defaults and atomically write JSON. Returns merged dict."""
    merged = _deep_merge(DEFAULTS, data or {})
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(merged, indent=2, sort_keys=True) + "\n"
    with _lock:
        fd, tmp_name = tempfile.mkstemp(
            dir=str(path.parent), prefix=".dashboard_settings.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    return merged


def update_section(section: str, values: dict[str, Any]) -> dict[str, Any]:
    """Load, update one top-level section, save, return full settings."""
    current = load_settings()
    sec = dict(current.get(section) or {})
    sec.update(values or {})
    current[section] = sec
    return save_settings(current)
