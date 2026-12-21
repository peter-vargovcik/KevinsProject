#!/usr/bin/env python3
"""Comprehensive RP2040 test UI over Wi‑Fi (Flask on the Pi).

Features:
  - Live STATUS + sonar RANGE3
  - Sonar ON/OFF
  - Pull-over LEFT / RIGHT / ABORT + runtime CFG
  - Virtual joystick (MODE,AUTO + CAP + DRIVE pulses)
  - Throttle caps default 25%; joystick pulse ms
  - Status LEDs: green=ready, yellow=detection armed, red=wrong/pullover
  - Armed TFLite detection → consecutive wrong → auto-pullover
  - Armed-only MJPEG preview
  - Train tab: CSI burst capture → Teachable Machine → model zip deploy
  - Plots tab: live traces of sonar, drive, status, detection, indicators

  http://<pi-ip>:8088/
"""

from __future__ import annotations

import atexit
import csv
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from copy import deepcopy
from typing import Any, Deque, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, Response, jsonify, render_template_string, request, send_file

from dashboard_settings import (  # noqa: E402
    DEFAULTS as DASHBOARD_DEFAULTS,
    load_settings,
    save_settings,
)
from detection_worker import DETECTION_DEFAULTS, DetectionWorker  # noqa: E402
from rp2040_uart import Rp2040Client, parse_status  # noqa: E402
from status_leds import get_leds  # noqa: E402
from train_capture import TrainCapture  # noqa: E402

HOST = "0.0.0.0"
PORT = 8088
BANNER_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "dashboard_header_banner.png")
TIMING_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "timing_runs.json")
DEFAULT_CAP = 25
DEFAULT_JOYSTICK_MS = 280
LOG_MAX = 80

PULLOVER_DEFAULTS = {
    "side": 10,
    "band": 2,
    "front": 40,
    "creep": 10,
    "steer": 28,
    "stable": 400,
    "timeout": 15000,
}
PULLOVER_KEYS = ("side", "band", "front", "creep", "steer", "stable", "timeout")
PULLOVER_SET_KEY = {
    "side": "SIDE",
    "band": "BAND",
    "front": "FRONT",
    "creep": "CREEP",
    "steer": "STEER",
    "stable": "STABLE",
    "timeout": "TIMEOUT",
}
PULLOVER_CLAMP = {
    "side": (5, 80),
    "band": (1, 20),
    "front": (10, 100),
    "creep": (5, 40),
    "steer": (5, 50),
    "stable": (100, 3000),
    "timeout": (3000, 60000),
}

INDICATOR_DEFAULTS: dict[str, Any] = {
    "mode": "OFF",
    "source": "AUTO",
    "hold": 2000,
    "stopped_hold": 500,
    "blink": 400,
    "deadband": 80,
    "thr_deadband": 50,
    "release": 400,
    "auto": True,
}
INDICATOR_SET_KEYS = {
    "hold": "HOLD",
    "stopped_hold": "STOPPED_HOLD",
    "blink": "BLINK",
    "deadband": "DEADBAND",
    "thr_deadband": "THR_DEADBAND",
    "release": "RELEASE",
    "auto": "AUTO",
}
INDICATOR_CLAMP = {
    "hold": (500, 10000),
    "stopped_hold": (0, 5000),
    "blink": (100, 1000),
    "deadband": (20, 300),
    "thr_deadband": (10, 200),
    "release": (100, 3000),
}

TIMED_PULL_DEFAULTS: dict[str, Any] = dict(
    DASHBOARD_DEFAULTS.get("timed_pull")
    or {
        "creep_pct": 12,
        "creep_ms": 800,
        "steer_pct": 35,
        "turn_thr_pct": 10,
        "turn_ms": 1500,
        "straight_thr_pct": 0,
        "straight_ms": 400,
        "sonar_interrupt": True,
        "interrupt_cm": 10,
    }
)
TIMED_PULL_SET_KEY = {
    "creep_pct": "CREEP_PCT",
    "creep_ms": "CREEP_MS",
    "steer_pct": "STEER_PCT",
    "turn_thr_pct": "TURN_THR_PCT",
    "turn_ms": "TURN_MS",
    "straight_thr_pct": "STRAIGHT_THR_PCT",
    "straight_ms": "STRAIGHT_MS",
    "sonar_interrupt": "SONAR",
    "interrupt_cm": "INTERRUPT_CM",
}
TIMED_PULL_CLAMP = {
    "creep_pct": (0, 40),
    "creep_ms": (0, 10000),
    "steer_pct": (5, 80),
    "turn_thr_pct": (0, 40),
    "turn_ms": (100, 15000),
    "straight_thr_pct": (0, 40),
    "straight_ms": (0, 10000),
    "interrupt_cm": (3, 80),
}

GRADUAL_STOP_DEFAULTS: dict[str, Any] = dict(
    DASHBOARD_DEFAULTS.get("gradual_stop") or {"duration_ms": 2500}
)
GRADUAL_STOP_CLAMP = {"duration_ms": (500, 10000)}

SONAR_SAFETY_DEFAULTS: dict[str, Any] = dict(
    DASHBOARD_DEFAULTS.get("sonar_safety")
    or {
        "blind_ms": 200,
        "hold_ms": 250,
        "spike_cm": 40,
        "slow_cm": 20,
        "slow_pct": 50,
        "ping_gap_ms": 60,
    }
)
SONAR_SAFETY_KEYS = (
    "blind_ms",
    "hold_ms",
    "spike_cm",
    "slow_cm",
    "slow_pct",
    "ping_gap_ms",
)
SONAR_SAFETY_SET_KEY = {
    "blind_ms": "BLIND_MS",
    "hold_ms": "HOLD_MS",
    "spike_cm": "SPIKE_CM",
    "slow_cm": "SLOW_CM",
    "slow_pct": "SLOW_PCT",
    "ping_gap_ms": "PING_GAP_MS",
}
SONAR_SAFETY_CLAMP = {
    "blind_ms": (50, 1000),
    "hold_ms": (0, 400),
    "spike_cm": (10, 100),
    "slow_cm": (0, 50),
    "slow_pct": (10, 100),
    "ping_gap_ms": (40, 120),
}

PLOT_SAMPLE_MS = 200
PLOT_BUFFER_S = 300
PLOT_MAX_SAMPLES = int(PLOT_BUFFER_S * 1000 / PLOT_SAMPLE_MS) + 5
PLOT_SERIES = (
    "front",
    "left",
    "right",
    "steer_in",
    "steer_out",
    "thr_in",
    "thr_out",
    "forward_cap",
    "reverse_cap",
    "drive_active",
    "pi_control",
    "armed",
    "rc_ok",
    "uart_ready",
    "sonar_active",
    "detection_armed",
    "pred_conf",
    "pred_status",
    "wrong_streak",
    "cooldown_remaining_ms",
    "indicator_mode",
    "mode",
)
PLOT_PRESETS = {
    "monitoring": ["front", "left", "right", "thr_out", "rc_ok"],
    "debugging": [
        "front",
        "left",
        "right",
        "steer_in",
        "steer_out",
        "thr_in",
        "thr_out",
        "mode",
        "drive_active",
    ],
    "health": [
        "front",
        "left",
        "right",
        "uart_ready",
        "rc_ok",
        "pred_conf",
        "wrong_streak",
    ],
}
PLOT_DEFAULTS: dict[str, Any] = deepcopy(
    DASHBOARD_DEFAULTS.get("plots")
    or {
        "preset": "monitoring",
        "window_s": 30,
        "layout": "overlay",
        "y_mode": "auto",
        "y_min": 0,
        "y_max": 100,
        "series": list(PLOT_PRESETS["monitoring"]),
    }
)
MODE_CODES = {
    "MANUAL": 0,
    "AUTO": 1,
    "STOPPED": 2,
    "OVERRIDE": 3,
    "PULLOVER": 4,
    "GRADSTOP": 5,
    "TIMEDPULL": 6,
}
INDICATOR_CODES = {"OFF": 0, "LEFT": 1, "RIGHT": 2, "HAZARD": 3}
PRED_STATUS_CODES = {"correct": 1, "wrong": -1, "none": 0}

_lock = threading.Lock()
_state: dict[str, Any] = {
    "front": -1,
    "left": -1,
    "right": -1,
    "sonar_active": False,
    "updated_ms": 0,
    "error": None,
    "raw": "",
    "mode": "?",
    "armed": False,
    "rc_ok": False,
    "steer_in": 0,
    "thr_in": 0,
    "steer_out": 0,
    "thr_out": 0,
    "forward_cap": DEFAULT_CAP,
    "reverse_cap": DEFAULT_CAP,
    "drive_active": False,
    "uptime_ms": 0,
    "pi_control": False,
    "joystick_ms": DEFAULT_JOYSTICK_MS,
    "pullover": dict(PULLOVER_DEFAULTS),
    "sonar_safety": dict(SONAR_SAFETY_DEFAULTS),
    "timed_pull": dict(TIMED_PULL_DEFAULTS),
    "gradual_stop": dict(GRADUAL_STOP_DEFAULTS),
    "indicator": dict(INDICATOR_DEFAULTS),
    "uart_ready": False,
    "last_event": "",
    "log": [],
    "plots": deepcopy(PLOT_DEFAULTS),
}
_joystick_ms = DEFAULT_JOYSTICK_MS
_log: Deque[str] = deque(maxlen=LOG_MAX)
_client: Optional[Rp2040Client] = None
_client_lock = threading.Lock()
_cmd_lock = threading.Lock()
_pi_control = False
_hb_started = False
_status_thread: Optional[threading.Thread] = None
_status_stop = threading.Event()
_plot_thread: Optional[threading.Thread] = None
_plot_stop = threading.Event()
_plot_lock = threading.Lock()
_plot_buf: Deque[dict[str, Any]] = deque(maxlen=PLOT_MAX_SAMPLES)
_uart_fail_streak = 0
_leds = get_leds()
_detection: Optional[DetectionWorker] = None
_train: Optional[TrainCapture] = None


def _get_detection() -> DetectionWorker:
    global _detection
    if _detection is None:
        _detection = DetectionWorker(
            leds=_leds,
            on_emergency=_auto_emergency,
            on_log=_push_log,
        )
    return _detection


def _camera_free_for_train() -> None:
    """Release CSI from detection before Train preview."""
    det = _get_detection()
    if det.armed:
        det.disarm()


def _get_train() -> TrainCapture:
    global _train
    if _train is None:
        _train = TrainCapture(
            on_log=_push_log,
            ensure_camera_free=_camera_free_for_train,
        )
    return _train


def _refresh_indicator_state(c: Rp2040Client) -> dict[str, Any]:
    """Pull INDICATOR,? (+ optional CFG) into _state['indicator']."""
    st = c.indicator_state()
    with _lock:
        ind = dict(_state.get("indicator") or INDICATOR_DEFAULTS)
        ind["mode"] = st.get("mode", "OFF")
        ind["source"] = st.get("source", "AUTO")
        _state["indicator"] = ind
        return dict(ind)


def _apply_emergency_indicators(
    c: Rp2040Client, manoeuvre: str, side: str
) -> Optional[str]:
    """Apply detection emergency_indicators policy. Returns restore mode or None."""
    policy = str(
        _get_detection().get_cfg().get("emergency_indicators") or "HAZARD"
    ).strip().upper()
    if policy == "KEEP":
        return None
    saved = "OFF"
    try:
        saved = str(c.indicator_state().get("mode") or "OFF").upper()
    except Exception as exc:
        _push_log(f"WARN,INDICATOR,STATE,{exc}")
    try:
        if policy == "HAZARD":
            c.indicator_hazard()
        elif policy == "SIDE":
            if manoeuvre in ("PULLOVER", "TIMEDPULL"):
                if side.upper() == "LEFT":
                    c.indicator_left()
                else:
                    c.indicator_right()
            else:
                c.indicator_hazard()
        elif policy == "OFF":
            c.indicator_off()
            return "OFF"  # leave off — restore is no-op to OFF
        else:
            return None
        _refresh_indicator_state(c)
    except Exception as exc:
        _push_log(f"WARN,INDICATOR,EMERGENCY,{exc}")
        return None
    if policy == "OFF":
        return "OFF"
    return saved


def _restore_emergency_indicators(c: Rp2040Client, saved: Optional[str]) -> None:
    if saved is None:
        return
    mode = str(saved).strip().upper()
    try:
        if mode == "LEFT":
            c.indicator_left()
        elif mode == "RIGHT":
            c.indicator_right()
        elif mode == "HAZARD":
            c.indicator_hazard()
        else:
            c.indicator_off()
        _refresh_indicator_state(c)
    except Exception as exc:
        _push_log(f"WARN,INDICATOR,RESTORE,{exc}")


def _auto_emergency(mode: str, side: str) -> None:
    """Called from detection thread when wrong streak hits threshold."""
    mode_u = (mode or "GRADUAL_STOP").strip().upper()
    side_u = side.strip().upper()
    saved_ind: Optional[str] = None
    try:
        with _cmd_lock:
            c = _get_client()
            try:
                c.sonar_off()
            except Exception:
                pass
            _ensure_heartbeat()
            if mode_u == "PULLOVER":
                manoeuvre = "PULLOVER"
            elif mode_u == "TIMED_PULL":
                manoeuvre = "TIMEDPULL"
            else:
                manoeuvre = "GRADSTOP"
            saved_ind = _apply_emergency_indicators(c, manoeuvre, side_u)
            if _timing_detection_armed():
                _timing_begin_wait(manoeuvre, side_u, "detection")
            if mode_u == "PULLOVER":
                if side_u == "LEFT":
                    msg = c.pullover_left()
                else:
                    msg = c.pullover_right()
                waiter = _wait_auto_pullover_done
            elif mode_u == "TIMED_PULL":
                if side_u == "LEFT":
                    msg = c.timedpull_left()
                else:
                    msg = c.timedpull_right()
                waiter = _wait_auto_timedpull_done
            else:
                try:
                    ms = int(_get_detection().get_cfg().get("gradual_stop_ms", 2500))
                    c.gradstop_set("DURATION", ms)
                except Exception as exc:
                    _push_log(f"WARN,GRADSTOP,SET,{exc}")
                msg = c.gradstop()
                waiter = _wait_auto_gradstop_done
        _push_log(msg)
        _timing_note_ok(msg)
        threading.Thread(
            target=waiter, args=(c, saved_ind), daemon=True, name="emerg-wait"
        ).start()
    except Exception as exc:
        _timing_cancel_wait()
        _push_log(f"ERR,AUTO_EMERGENCY,{exc}")
        _get_detection().set_pullover_busy(False)


def _wait_auto_pullover_done(
    c: Rp2040Client, saved_ind: Optional[str] = None
) -> None:
    try:
        # Do not hold _cmd_lock — wait_line only reads the RX queue.
        line = c.wait_pullover_done(timeout_s=20.0)
        _push_log(line)
    except Exception as exc:
        _push_log(f"ERR,PULLOVER_WAIT,{exc}")
    finally:
        policy = str(
            _get_detection().get_cfg().get("emergency_indicators") or "HAZARD"
        ).upper()
        if policy in ("HAZARD", "SIDE"):
            _restore_emergency_indicators(c, saved_ind)
        _get_detection().mark_pullover_done()


def _wait_auto_gradstop_done(
    c: Rp2040Client, saved_ind: Optional[str] = None
) -> None:
    try:
        cfg = _get_detection().get_cfg()
        # Allow ramp duration + margin
        timeout_s = max(5.0, float(cfg.get("gradual_stop_ms", 2500)) / 1000.0 + 5.0)
        line = c.wait_gradstop_done(timeout_s=timeout_s)
        _push_log(line)
    except Exception as exc:
        _push_log(f"ERR,GRADSTOP_WAIT,{exc}")
    finally:
        policy = str(
            _get_detection().get_cfg().get("emergency_indicators") or "HAZARD"
        ).upper()
        if policy in ("HAZARD", "SIDE"):
            _restore_emergency_indicators(c, saved_ind)
        _get_detection().mark_pullover_done()


def _wait_auto_timedpull_done(
    c: Rp2040Client, saved_ind: Optional[str] = None
) -> None:
    try:
        with _lock:
            tp = dict(_state.get("timed_pull") or TIMED_PULL_DEFAULTS)
        timeout_s = max(
            8.0,
            (
                float(tp.get("creep_ms", 800))
                + float(tp.get("turn_ms", 1500))
                + float(tp.get("straight_ms", 400))
            )
            / 1000.0
            + 5.0,
        )
        line = c.wait_timedpull_done(timeout_s=timeout_s)
        _push_log(line)
    except Exception as exc:
        _push_log(f"ERR,TIMEDPULL_WAIT,{exc}")
    finally:
        policy = str(
            _get_detection().get_cfg().get("emergency_indicators") or "HAZARD"
        ).upper()
        if policy in ("HAZARD", "SIDE"):
            _restore_emergency_indicators(c, saved_ind)
        _get_detection().mark_pullover_done()


def _push_log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    entry = f"{ts} {msg}"
    _log.appendleft(entry)
    with _lock:
        _state["last_event"] = msg
        _state["log"] = list(_log)


def _on_line(line: str) -> None:
    line = line.strip()
    if not line:
        return
    with _lock:
        _state["raw"] = line
        _state["updated_ms"] = int(time.time() * 1000)

    if line.startswith("RANGE3,"):
        parts = line.split(",")
        if len(parts) >= 4:
            try:
                f, l, r = int(parts[1]), int(parts[2]), int(parts[3])
            except ValueError:
                return
            with _lock:
                _state["front"] = f
                _state["left"] = l
                _state["right"] = r
                _state["error"] = None
        return

    if line.startswith("RANGE,"):
        # pullover: RANGE,front,side
        parts = line.split(",")
        if len(parts) >= 3:
            try:
                f, s = int(parts[1]), int(parts[2])
            except ValueError:
                return
            with _lock:
                _state["front"] = f
                # side channel mirrors active manoeuvre; show on both gauges
                _state["left"] = s
                _state["right"] = s
        _push_log(line)
        return

    if line.startswith("STATUS,"):
        try:
            st = parse_status(line)
        except ValueError:
            return
        with _lock:
            _state["mode"] = st.mode
            _state["armed"] = st.armed
            _state["rc_ok"] = st.rc_ok
            _state["steer_in"] = st.rc_steer
            _state["thr_in"] = st.rc_throttle
            _state["steer_out"] = st.steer_out
            _state["thr_out"] = st.throttle_out
            _state["forward_cap"] = st.forward_cap
            _state["reverse_cap"] = st.reverse_cap
            _state["drive_active"] = st.drive_active
            _state["uptime_ms"] = st.uptime_ms
        return

    if line.startswith(
        (
            "DONE,",
            "ERR,",
            "OK,PULLOVER",
            "OK,GRADSTOP",
            "OK,TIMEDPULL",
            "OK,SONAR",
            "OK,DRIVE",
            "OK,AUTO",
            "OK,MANUAL",
            "OK,STOP",
            "OK,RESET",
        )
    ):
        _push_log(line)
        if line.startswith("ERR,PULLOVER,BLIND") or line.startswith("ERR,TIMEDPULL,BLIND"):
            print(line, flush=True)
        _timing_on_line(line)
        if (
            line.startswith("DONE,PULLOVER")
            or line.startswith("ERR,PULLOVER")
            or line.startswith("DONE,GRADSTOP")
            or line.startswith("ERR,GRADSTOP")
            or line.startswith("DONE,TIMEDPULL")
            or line.startswith("ERR,TIMEDPULL")
        ):
            try:
                _get_detection().mark_pullover_done()
            except Exception:
                pass


def _get_client() -> Rp2040Client:
    global _client, _hb_started
    with _client_lock:
        if _client is None:
            _client = Rp2040Client(on_line=_on_line, timeout_s=2.0)
            _client.open()
        return _client


def _ensure_heartbeat() -> None:
    global _hb_started
    c = _get_client()
    if not _hb_started:
        c.start_heartbeat(0.1)
        _hb_started = True


_timing_lock = threading.Lock()
_timing: dict[str, Any] = {
    "state": "idle",
    "manoeuvre": "",
    "side": "",
    "source": "",
    "t0": None,
    "visual_ms": None,
    "board_ms": None,
    "board_result": "",
    "laps": [],
    "expected_ms": None,
    "detection_watch": False,
    "open_trial_id": None,
    "error": "",
}
_trials: list[dict[str, Any]] = []
_trial_seq = 1
_trials_loaded = False


def _timing_expected_ms(manoeuvre: str) -> Optional[int]:
    with _lock:
        if manoeuvre == "GRADSTOP":
            gs = _state.get("gradual_stop") or GRADUAL_STOP_DEFAULTS
            try:
                return int(gs.get("duration_ms", 2500))
            except (TypeError, ValueError):
                return 2500
        if manoeuvre == "TIMEDPULL":
            tp = _state.get("timed_pull") or TIMED_PULL_DEFAULTS
            try:
                return int(tp.get("creep_ms", 0)) + int(tp.get("turn_ms", 0)) + int(tp.get("straight_ms", 0))
            except (TypeError, ValueError):
                return None
    return None


def _timing_elapsed_ms(t0: Optional[float]) -> Optional[int]:
    if t0 is None:
        return None
    return max(0, int((time.monotonic() - float(t0)) * 1000))


def _timing_ok_matches(manoeuvre: str, side: str, line: str) -> bool:
    if manoeuvre == "PULLOVER":
        return line.startswith(f"OK,PULLOVER,{side}")
    if manoeuvre == "TIMEDPULL":
        return line.startswith(f"OK,TIMEDPULL,{side}")
    if manoeuvre == "GRADSTOP":
        return line == "OK,GRADSTOP" or line.startswith("OK,GRADSTOP\n")
    return False


def _timing_board_finish(manoeuvre: str, line: str) -> bool:
    if manoeuvre == "PULLOVER":
        return line.startswith("DONE,PULLOVER") or line.startswith("ERR,PULLOVER")
    if manoeuvre == "TIMEDPULL":
        return line.startswith("DONE,TIMEDPULL") or line.startswith("ERR,TIMEDPULL")
    if manoeuvre == "GRADSTOP":
        return line.startswith("DONE,GRADSTOP") or (
            line.startswith("ERR,GRADSTOP") and not line.startswith("ERR,GRADSTOP,SET")
        )
    return False


def _timing_load() -> None:
    global _trials, _trial_seq, _trials_loaded
    if _trials_loaded:
        return
    rows: list[dict[str, Any]] = []
    try:
        if os.path.isfile(TIMING_PATH):
            with open(TIMING_PATH, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, list):
                rows = [row for row in data if isinstance(row, dict)]
    except Exception:
        rows = []
    seq = 1
    for row in rows:
        try:
            seq = max(seq, int(row.get("id", 0)) + 1)
        except (TypeError, ValueError):
            pass
    with _timing_lock:
        _trials = rows
        _trial_seq = seq
        _trials_loaded = True


def _timing_save_locked() -> None:
    folder = os.path.dirname(TIMING_PATH)
    os.makedirs(folder, exist_ok=True)
    text = json.dumps(_trials, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=folder, prefix=".timing_runs.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, TIMING_PATH)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _timing_public_locked() -> dict[str, Any]:
    state = str(_timing.get("state") or "idle")
    visual = _timing.get("visual_ms")
    board = _timing.get("board_ms")
    if state in ("running", "stopped") and _timing.get("t0") is not None:
        if state == "running":
            visual = _timing_elapsed_ms(_timing.get("t0"))
        if board is None:
            board = _timing_elapsed_ms(_timing.get("t0"))
    gap = None
    if isinstance(visual, int) and isinstance(_timing.get("board_ms"), int):
        gap = int(visual) - int(_timing["board_ms"])
    return {
        "state": state,
        "manoeuvre": _timing.get("manoeuvre") or "",
        "side": _timing.get("side") or "",
        "source": _timing.get("source") or "",
        "visual_ms": visual,
        "board_ms": _timing.get("board_ms") if _timing.get("board_ms") is not None else board,
        "board_frozen": _timing.get("board_ms") is not None,
        "board_result": _timing.get("board_result") or "",
        "laps": list(_timing.get("laps") or []),
        "expected_ms": _timing.get("expected_ms"),
        "detection_watch": bool(_timing.get("detection_watch")),
        "error": _timing.get("error") or "",
        "trials": deepcopy(_trials),
        "gap_ms": gap,
    }


def timing_snapshot() -> dict[str, Any]:
    _timing_load()
    with _timing_lock:
        return _timing_public_locked()


def _timing_detection_armed() -> bool:
    with _timing_lock:
        return bool(_timing.get("detection_watch")) and _timing.get("state") == "idle"


def _timing_begin_wait(manoeuvre: str, side: str, source: str) -> None:
    _timing_load()
    expected = _timing_expected_ms(manoeuvre)
    with _timing_lock:
        if _timing.get("state") not in ("idle", "stopped"):
            raise RuntimeError("Timing watch is already active")
        if _timing.get("open_trial_id") is not None and _timing.get("board_ms") is None:
            raise RuntimeError("Previous trial is still waiting for the board")
        _timing.update(
            {
                "state": "waiting",
                "manoeuvre": manoeuvre,
                "side": side,
                "source": source,
                "t0": None,
                "visual_ms": None,
                "board_ms": None,
                "board_result": "",
                "laps": [],
                "expected_ms": expected,
                "open_trial_id": None,
                "error": "",
                "detection_watch": False if source == "detection" else bool(_timing.get("detection_watch")),
            }
        )


def _timing_start_clock_locked() -> None:
    if _timing.get("state") != "waiting":
        return
    _timing["state"] = "running"
    _timing["t0"] = time.monotonic()
    _timing["visual_ms"] = 0
    _timing["error"] = ""


def _timing_note_ok(line: str) -> None:
    with _timing_lock:
        if _timing.get("state") == "waiting" and _timing_ok_matches(
            str(_timing.get("manoeuvre") or ""),
            str(_timing.get("side") or ""),
            line or "",
        ):
            _timing_start_clock_locked()


def _timing_cancel_wait() -> None:
    with _timing_lock:
        if _timing.get("state") != "waiting":
            return
        _timing["state"] = "idle"
        _timing["error"] = _timing.get("error") or "Manoeuvre was not confirmed"
        _timing["t0"] = None


def _timing_apply_board_locked(line: str) -> None:
    if _timing.get("board_ms") is not None:
        return
    if _timing.get("t0") is None:
        return
    _timing["board_ms"] = _timing_elapsed_ms(_timing.get("t0"))
    _timing["board_result"] = line
    trial_id = _timing.get("open_trial_id")
    if trial_id is None:
        return
    for row in _trials:
        if row.get("id") == trial_id:
            row["board_ms"] = _timing["board_ms"]
            row["result"] = line
            if isinstance(row.get("visual_ms"), int):
                row["gap_ms"] = int(row["visual_ms"]) - int(row["board_ms"])
            break
    _timing["open_trial_id"] = None
    _timing_save_locked()


def _timing_on_line(line: str) -> None:
    text = (line or "").strip()
    if not text:
        return
    _timing_load()
    with _timing_lock:
        state = _timing.get("state")
        manoeuvre = str(_timing.get("manoeuvre") or "")
        side = str(_timing.get("side") or "")
        if state == "waiting":
            if _timing_ok_matches(manoeuvre, side, text):
                _timing_start_clock_locked()
            elif text.startswith("ERR,"):
                _timing["state"] = "idle"
                _timing["error"] = text
                _timing["t0"] = None
            return
        if (
            state in ("running", "stopped", "idle")
            and _timing.get("t0") is not None
            and _timing.get("board_ms") is None
            and _timing_board_finish(manoeuvre, text)
        ):
            _timing_apply_board_locked(text)


def _timing_start_free() -> None:
    _timing_load()
    with _timing_lock:
        if _timing.get("state") not in ("idle", "stopped"):
            raise RuntimeError("Timing watch is already active")
        _timing.update(
            {
                "state": "running",
                "manoeuvre": "FREE",
                "side": "",
                "source": "free",
                "t0": time.monotonic(),
                "visual_ms": 0,
                "board_ms": None,
                "board_result": "",
                "laps": [],
                "expected_ms": None,
                "open_trial_id": None,
                "error": "",
            }
        )


def _timing_lap() -> None:
    with _timing_lock:
        if _timing.get("state") != "running":
            raise RuntimeError("Lap needs a running watch")
        laps = list(_timing.get("laps") or [])
        laps.append(_timing_elapsed_ms(_timing.get("t0")))
        _timing["laps"] = laps


def _timing_stop() -> None:
    global _trial_seq
    _timing_load()
    with _timing_lock:
        if _timing.get("state") != "running":
            raise RuntimeError("Stop watch needs a running watch")
        visual = _timing_elapsed_ms(_timing.get("t0"))
        _timing["visual_ms"] = visual
        _timing["state"] = "stopped"
        board = _timing.get("board_ms")
        source = str(_timing.get("source") or "")
        result = str(_timing.get("board_result") or "")
        if source == "free":
            result = "FREE"
            board = None
        gap = None
        if isinstance(visual, int) and isinstance(board, int):
            gap = visual - board
        row = {
            "id": _trial_seq,
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "manoeuvre": _timing.get("manoeuvre") or "",
            "side": _timing.get("side") or "",
            "source": source,
            "visual_ms": visual,
            "board_ms": board,
            "gap_ms": gap,
            "expected_ms": _timing.get("expected_ms"),
            "result": result or ("WAITING" if source != "free" else "FREE"),
            "verdict": "",
            "note": "",
            "laps": list(_timing.get("laps") or []),
        }
        _trial_seq += 1
        _trials.append(row)
        if source != "free" and board is None:
            _timing["open_trial_id"] = row["id"]
        else:
            _timing["open_trial_id"] = None
        _timing_save_locked()


def _timing_reset() -> None:
    with _timing_lock:
        if _timing.get("state") in ("waiting", "running"):
            raise RuntimeError("Stop the watch before reset")
        watch = bool(_timing.get("detection_watch"))
        open_id = _timing.get("open_trial_id")
        board_ms = _timing.get("board_ms")
        board_result = _timing.get("board_result")
        manoeuvre = _timing.get("manoeuvre")
        t0 = _timing.get("t0")
        _timing.update(
            {
                "state": "idle",
                "manoeuvre": manoeuvre if open_id is not None else "",
                "side": _timing.get("side") if open_id is not None else "",
                "source": _timing.get("source") if open_id is not None else "",
                "t0": t0 if open_id is not None else None,
                "visual_ms": None,
                "board_ms": board_ms if open_id is not None else None,
                "board_result": board_result if open_id is not None else "",
                "laps": [],
                "expected_ms": None,
                "detection_watch": watch,
                "open_trial_id": open_id,
                "error": "",
            }
        )
        if open_id is None:
            _timing["manoeuvre"] = ""
            _timing["side"] = ""
            _timing["source"] = ""
            _timing["t0"] = None


def _timing_set_detection_watch(armed: bool) -> None:
    with _timing_lock:
        if armed and _timing.get("state") not in ("idle", "stopped"):
            raise RuntimeError("Finish the current watch before arming detection timing")
        _timing["detection_watch"] = bool(armed)
        if armed:
            _timing["error"] = ""


def _timing_update_trial(trial_id: int, note: Optional[str], verdict: Optional[str]) -> None:
    _timing_load()
    with _timing_lock:
        for row in _trials:
            if int(row.get("id", -1)) != int(trial_id):
                continue
            if note is not None:
                row["note"] = str(note)[:240]
            if verdict is not None:
                verdict_u = str(verdict).strip().lower()
                if verdict_u not in ("", "pass", "fail"):
                    raise RuntimeError("Verdict must be pass or fail")
                row["verdict"] = verdict_u
            _timing_save_locked()
            return
    raise RuntimeError("Trial not found")


def _timing_delete_trial(trial_id: int) -> None:
    _timing_load()
    with _timing_lock:
        kept = [row for row in _trials if int(row.get("id", -1)) != int(trial_id)]
        if len(kept) == len(_trials):
            raise RuntimeError("Trial not found")
        _trials[:] = kept
        if _timing.get("open_trial_id") == trial_id:
            _timing["open_trial_id"] = None
        _timing_save_locked()


def _timing_clear_trials() -> None:
    _timing_load()
    with _timing_lock:
        _trials.clear()
        _timing["open_trial_id"] = None
        _timing_save_locked()


def _timing_csv() -> str:
    _timing_load()
    with _timing_lock:
        rows = deepcopy(_trials)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "saved_at",
            "manoeuvre",
            "side",
            "source",
            "visual_ms",
            "board_ms",
            "gap_ms",
            "expected_ms",
            "result",
            "verdict",
            "note",
            "laps",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row.get("id", ""),
                row.get("saved_at", ""),
                row.get("manoeuvre", ""),
                row.get("side", ""),
                row.get("source", ""),
                row.get("visual_ms", ""),
                row.get("board_ms", ""),
                row.get("gap_ms", ""),
                row.get("expected_ms", ""),
                row.get("result", ""),
                row.get("verdict", ""),
                row.get("note", ""),
                " ".join(str(x) for x in (row.get("laps") or [])),
            ]
        )
    return buf.getvalue()


def _snapshot() -> dict[str, Any]:
    with _lock:
        snap = dict(_state)
        snap["pi_control"] = _pi_control
        snap["joystick_ms"] = _joystick_ms
        snap["pullover"] = dict(_state.get("pullover") or PULLOVER_DEFAULTS)
        snap["sonar_safety"] = dict(_state.get("sonar_safety") or SONAR_SAFETY_DEFAULTS)
        snap["timed_pull"] = dict(_state.get("timed_pull") or TIMED_PULL_DEFAULTS)
        snap["gradual_stop"] = dict(_state.get("gradual_stop") or GRADUAL_STOP_DEFAULTS)
        snap["indicator"] = dict(_state.get("indicator") or INDICATOR_DEFAULTS)
        snap["plots"] = deepcopy(_state.get("plots") or PLOT_DEFAULTS)
        snap["log"] = list(_log)
    snap.update(_get_detection().snapshot())
    snap.update(_get_train().snapshot())
    snap["timing"] = timing_snapshot()
    return snap


def _persist_dashboard_settings() -> None:
    """Write current in-memory configurables to global dashboard JSON."""
    det = _get_detection().get_cfg()
    with _lock:
        payload = {
            "detection": {
                k: det.get(k)
                for k in (
                    "wrong_streak_n",
                    "confidence_min",
                    "none_resets_streak",
                    "correct_resets_streak",
                    "pullover_side",
                    "emergency_mode",
                    "emergency_indicators",
                    "gradual_stop_ms",
                    "auto_pullover_enable",
                    "cooldown_ms",
                    "disarm_after_pullover",
                    "process_every_n",
                    "preview_enable",
                    "jpeg_quality",
                )
            },
            "pullover": dict(_state.get("pullover") or PULLOVER_DEFAULTS),
            "sonar_safety": dict(_state.get("sonar_safety") or SONAR_SAFETY_DEFAULTS),
            "timed_pull": dict(_state.get("timed_pull") or TIMED_PULL_DEFAULTS),
            "gradual_stop": dict(_state.get("gradual_stop") or GRADUAL_STOP_DEFAULTS),
            "indicator": {
                k: (_state.get("indicator") or INDICATOR_DEFAULTS).get(k)
                for k in (
                    "hold",
                    "stopped_hold",
                    "blink",
                    "deadband",
                    "thr_deadband",
                    "release",
                    "auto",
                )
            },
            "drive": {
                "forward_cap": int(_state.get("forward_cap", DEFAULT_CAP)),
                "reverse_cap": int(_state.get("reverse_cap", DEFAULT_CAP)),
                "joystick_ms": int(_joystick_ms),
            },
            "plots": deepcopy(_state.get("plots") or PLOT_DEFAULTS),
        }
    try:
        save_settings(payload)
    except Exception as exc:
        _push_log(f"WARN,SETTINGS,SAVE,{exc}")


def _apply_saved_settings_to_memory(cfg: dict[str, Any]) -> None:
    global _joystick_ms
    det = cfg.get("detection") or {}
    if det:
        _get_detection().update_cfg(det)
    with _lock:
        if cfg.get("pullover"):
            _state["pullover"] = dict(PULLOVER_DEFAULTS)
            _state["pullover"].update(cfg["pullover"])
        if cfg.get("sonar_safety"):
            _state["sonar_safety"] = dict(SONAR_SAFETY_DEFAULTS)
            _state["sonar_safety"].update(cfg["sonar_safety"])
        if cfg.get("timed_pull"):
            _state["timed_pull"] = dict(TIMED_PULL_DEFAULTS)
            _state["timed_pull"].update(cfg["timed_pull"])
        if cfg.get("gradual_stop"):
            _state["gradual_stop"] = dict(GRADUAL_STOP_DEFAULTS)
            _state["gradual_stop"].update(cfg["gradual_stop"])
        if cfg.get("indicator"):
            ind = dict(INDICATOR_DEFAULTS)
            ind.update(cfg["indicator"])
            _state["indicator"] = ind
        drive = cfg.get("drive") or {}
        if "forward_cap" in drive:
            _state["forward_cap"] = int(drive["forward_cap"])
        if "reverse_cap" in drive:
            _state["reverse_cap"] = int(drive["reverse_cap"])
        if "joystick_ms" in drive:
            _joystick_ms = int(drive["joystick_ms"])
            _state["joystick_ms"] = _joystick_ms
        if cfg.get("plots"):
            plots = dict(PLOT_DEFAULTS)
            plots.update(cfg["plots"])
            _state["plots"] = _normalize_plots_cfg(plots)
    # Keep detection gradual_stop_ms aligned with gradual_stop section
    gs = (cfg.get("gradual_stop") or {}).get("duration_ms")
    if gs is not None:
        _get_detection().update_cfg({"gradual_stop_ms": int(gs)})
    elif (cfg.get("detection") or {}).get("gradual_stop_ms") is not None:
        with _lock:
            _state["gradual_stop"] = {
                "duration_ms": int(cfg["detection"]["gradual_stop_ms"])
            }


def _push_settings_to_board(c: Rp2040Client) -> None:
    """Best-effort push saved CFG to RP2040."""
    with _lock:
        pull = dict(_state.get("pullover") or PULLOVER_DEFAULTS)
        safety = dict(_state.get("sonar_safety") or SONAR_SAFETY_DEFAULTS)
        tp = dict(_state.get("timed_pull") or TIMED_PULL_DEFAULTS)
        ind = dict(_state.get("indicator") or INDICATOR_DEFAULTS)
        fwd = int(_state.get("forward_cap", DEFAULT_CAP))
        rev = int(_state.get("reverse_cap", DEFAULT_CAP))
    det = _get_detection().get_cfg()
    try:
        c.set_cap("FORWARD", fwd)
        c.set_cap("REVERSE", rev)
    except Exception as exc:
        _push_log(f"WARN,CAP,PUSH,{exc}")
    try:
        with _lock:
            gs_ms = int(
                (_state.get("gradual_stop") or GRADUAL_STOP_DEFAULTS).get(
                    "duration_ms", det.get("gradual_stop_ms", 2500)
                )
            )
        c.gradstop_set("DURATION", gs_ms)
    except Exception as exc:
        _push_log(f"WARN,GRADSTOP,PUSH,{exc}")
    for key, uart_key in PULLOVER_SET_KEY.items():
        if key in pull:
            try:
                c.pullover_set(uart_key, int(pull[key]))
            except Exception as exc:
                _push_log(f"WARN,PULLOVER,PUSH,{key},{exc}")
    for key, uart_key in SONAR_SAFETY_SET_KEY.items():
        if key in safety:
            try:
                c.pullover_set(uart_key, int(safety[key]))
            except Exception as exc:
                _push_log(f"WARN,SONAR,PUSH,{key},{exc}")
    for key, uart_key in TIMED_PULL_SET_KEY.items():
        if key not in tp:
            continue
        try:
            val = tp[key]
            if key == "sonar_interrupt":
                val = 1 if bool(val) else 0
            c.timedpull_set(uart_key, int(val))
        except Exception as exc:
            _push_log(f"WARN,TIMEDPULL,PUSH,{key},{exc}")
    for key, uart_key in INDICATOR_SET_KEYS.items():
        if key not in ind:
            continue
        try:
            val = ind[key]
            if key == "auto":
                val = 1 if bool(val) else 0
            c.indicator_set(uart_key, int(val))
        except Exception as exc:
            _push_log(f"WARN,INDICATOR,PUSH,{key},{exc}")


def _set_uart_ready(ok: bool) -> None:
    global _uart_fail_streak
    with _lock:
        _state["uart_ready"] = ok
    if ok:
        _uart_fail_streak = 0
        _leds.set_ready(True)
    else:
        _uart_fail_streak += 1
        if _uart_fail_streak >= 3:
            _leds.set_ready(False)


def _status_loop() -> None:
    global _uart_fail_streak
    tick = 0
    while not _status_stop.wait(0.5):
        try:
            with _cmd_lock:
                c = _get_client()
                c.status()
                tick += 1
                if tick % 2 == 0:
                    try:
                        _refresh_indicator_state(c)
                    except Exception:
                        pass
            _set_uart_ready(True)
        except Exception:
            _set_uart_ready(False)


def _start_status_poller() -> None:
    global _status_thread
    if _status_thread and _status_thread.is_alive():
        return
    _status_stop.clear()
    _status_thread = threading.Thread(target=_status_loop, name="status-poll", daemon=True)
    _status_thread.start()


def _normalize_plots_cfg(data: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(PLOT_DEFAULTS)
    out.update(data or {})
    preset = str(out.get("preset") or "monitoring").strip().lower()
    if preset not in PLOT_PRESETS and preset != "custom":
        preset = "monitoring"
    try:
        window_s = int(out.get("window_s", 30))
    except (TypeError, ValueError):
        window_s = 30
    if window_s not in (10, 30, 60, 300):
        window_s = 30
    out["window_s"] = window_s
    layout = str(out.get("layout") or "overlay").strip().lower()
    out["layout"] = layout if layout in ("overlay", "split") else "overlay"
    y_mode = str(out.get("y_mode") or "auto").strip().lower()
    out["y_mode"] = y_mode if y_mode in ("auto", "manual") else "auto"
    try:
        out["y_min"] = float(out.get("y_min", 0))
        out["y_max"] = float(out.get("y_max", 100))
    except (TypeError, ValueError):
        out["y_min"] = 0.0
        out["y_max"] = 100.0
    if out["y_max"] <= out["y_min"]:
        out["y_min"] = 0.0
        out["y_max"] = 100.0
    series_in = out.get("series") or []
    if isinstance(series_in, str):
        series_in = [s.strip() for s in series_in.split(",") if s.strip()]
    series = [s for s in series_in if s in PLOT_SERIES]
    if not series:
        series = list(PLOT_PRESETS.get(preset, PLOT_PRESETS["monitoring"]))
    out["series"] = series
    matched = next(
        (name for name, keys in PLOT_PRESETS.items() if list(keys) == series),
        None,
    )
    out["preset"] = matched or "custom"
    return out


def _sonar_or_gap(val: Any) -> Optional[float]:
    try:
        n = float(val)
    except (TypeError, ValueError):
        return None
    if n < 0:
        return None
    return n


def _num_or_none(val: Any) -> Optional[float]:
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _plot_sample_from_snap(snap: dict[str, Any]) -> dict[str, Any]:
    ind = snap.get("indicator") or {}
    mode = str(snap.get("mode") or "?").upper()
    pred = str(snap.get("pred_status") or "none").lower()
    return {
        "t_ms": int(time.time() * 1000),
        "front": _sonar_or_gap(snap.get("front")),
        "left": _sonar_or_gap(snap.get("left")),
        "right": _sonar_or_gap(snap.get("right")),
        "steer_in": _num_or_none(snap.get("steer_in")),
        "steer_out": _num_or_none(snap.get("steer_out")),
        "thr_in": _num_or_none(snap.get("thr_in")),
        "thr_out": _num_or_none(snap.get("thr_out")),
        "forward_cap": _num_or_none(snap.get("forward_cap")),
        "reverse_cap": _num_or_none(snap.get("reverse_cap")),
        "drive_active": 1 if snap.get("drive_active") else 0,
        "pi_control": 1 if snap.get("pi_control") else 0,
        "armed": 1 if snap.get("armed") else 0,
        "rc_ok": 1 if snap.get("rc_ok") else 0,
        "uart_ready": 1 if snap.get("uart_ready") else 0,
        "sonar_active": 1 if snap.get("sonar_active") else 0,
        "detection_armed": 1 if snap.get("detection_armed") else 0,
        "pred_conf": float(snap.get("pred_conf") or 0.0),
        "pred_status": PRED_STATUS_CODES.get(pred, 0),
        "wrong_streak": int(snap.get("wrong_streak") or 0),
        "cooldown_remaining_ms": int(snap.get("cooldown_remaining_ms") or 0),
        "indicator_mode": INDICATOR_CODES.get(str(ind.get("mode") or "OFF").upper(), 0),
        "mode": MODE_CODES.get(mode, -1),
    }


def _plot_loop() -> None:
    while not _plot_stop.is_set():
        try:
            sample = _plot_sample_from_snap(_snapshot())
            with _plot_lock:
                _plot_buf.append(sample)
        except Exception:
            pass
        _plot_stop.wait(PLOT_SAMPLE_MS / 1000.0)


def _start_plot_sampler() -> None:
    global _plot_thread
    if _plot_thread and _plot_thread.is_alive():
        return
    _plot_stop.clear()
    _plot_thread = threading.Thread(target=_plot_loop, name="plot-sample", daemon=True)
    _plot_thread.start()


def _plot_history(seconds: float) -> list[dict[str, Any]]:
    cutoff = int(time.time() * 1000) - int(max(1.0, seconds) * 1000)
    with _plot_lock:
        return [dict(s) for s in _plot_buf if int(s.get("t_ms") or 0) >= cutoff]


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no"/>
<title>Wrong-Way Arrow RC Car dashboard</title>
<style>
  :root {
    --bg: #0c0f12;
    --panel: #151a1f;
    --ink: #e7ecef;
    --muted: #8b959e;
    --ok: #3dbe7f;
    --bad: #d4574a;
    --accent: #c4a35a;
    --line: #2a3138;
    --joy: #1c242c;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100vh;
    font-family: "IBM Plex Sans", "Segoe UI", sans-serif;
    background:
      radial-gradient(900px 500px at 0% 0%, #1a2229 0%, transparent 55%),
      radial-gradient(700px 400px at 100% 10%, #1c1810 0%, transparent 45%),
      var(--bg);
    color: var(--ink);
  }
  header {
    position: sticky; top: 0; z-index: 20;
    padding: .55rem 1.25rem;
    display: flex; flex-wrap: wrap; gap: .65rem 1rem;
    align-items: center;
    border-bottom: 1px solid var(--line);
    background: rgba(12, 15, 18, 0.94);
  }
  .dash-banner {
    display: block; flex: 1 1 18rem; min-width: 0;
    width: 100%; height: 72px; max-height: 80px;
    object-fit: contain; object-position: center;
  }
  .header-actions { flex: 0 1 auto; min-width: 0; max-width: 100%; }
  header .uart-pill { flex: 0 0 auto; }
  @media (max-width: 820px) {
    header .uart-pill { order: 1; }
    .dash-banner { order: 2; flex-basis: 100%; }
    .header-actions { order: 3; }
  }
  h1 { margin: 0; font-size: 1.45rem; font-weight: 600; letter-spacing: .02em; }
  .upload-status { min-height: 1.2em; margin: .45rem 0 0; font-size: .85rem; color: var(--muted); }
  .upload-status.busy { color: var(--accent); }
  .upload-status.ok { color: var(--ok); }
  .upload-status.bad { color: var(--bad); }
  .sub { color: var(--muted); font-size: .9rem; }
  .shell { padding: 0.75rem 1.25rem 1.5rem; max-width: 100%; min-width: 0; }
  .tab-panel, .grid, .panel { min-width: 0; max-width: 100%; }
  .status-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(12rem, 16rem);
    gap: .75rem;
    margin-bottom: .75rem;
    align-items: stretch;
  }
  @media (max-width: 900px) {
    .status-row { grid-template-columns: 1fr; }
  }
  .status-strip {
    background: var(--panel);
    border: 1px solid var(--line);
    padding: .65rem .9rem;
    min-width: 0;
  }
  .status-kv {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: .4rem .9rem;
    font-family: "IBM Plex Mono", ui-monospace, monospace;
    font-size: .82rem;
  }
  @media (max-width: 700px) {
    .status-kv { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  .stat {
    display: flex; flex-direction: column; gap: .12rem;
    min-width: 0;
  }
  .stat .k { color: var(--muted); font-size: .68rem; letter-spacing: .04em; text-transform: uppercase; }
  .stat .v { color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .quick-actions {
    background: var(--panel);
    border: 1px solid var(--line);
    padding: .65rem .75rem;
    display: flex; flex-direction: column; gap: .45rem;
    justify-content: flex-start;
  }
  .quick-actions h2 { margin: 0 0 .15rem; }
  .quick-actions .row { margin-top: 0; }
  .quick-actions button { width: 100%; text-align: center; }
  .tabs {
    display: flex; flex-wrap: wrap; gap: .35rem;
    border-bottom: 1px solid var(--line);
    margin-bottom: .85rem; padding-bottom: .35rem;
  }
  .tabs button.tab {
    border: 1px solid transparent; background: transparent;
    color: var(--muted); padding: .45rem .85rem; font-weight: 600;
  }
  .tabs button.tab:hover { color: var(--ink); border-color: var(--line); }
  .tabs button.tab.active {
    color: var(--accent); border-color: var(--accent); background: #12171c;
  }
  .tab-panel { display: none; }
  .tab-panel.active { display: block; }
  .plot-health {
    display: flex; flex-wrap: wrap; gap: .45rem;
    margin: 0 0 .75rem;
  }
  .plot-health .stat {
    border: 1px solid var(--line);
    background: #12171c;
    padding: .35rem .6rem;
    font-family: "IBM Plex Mono", ui-monospace, monospace;
    font-size: .78rem;
  }
  .plot-health .stat .k { color: var(--muted); margin-right: .4rem; }
  .plot-health .stat.ok .v { color: var(--ok); }
  .plot-health .stat.bad .v { color: var(--bad); }
  .plot-series-groups {
    display: grid; gap: .65rem;
    grid-template-columns: 1fr;
    margin: .55rem 0 .85rem;
  }
  @media (min-width: 720px) {
    .plot-series-groups { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (min-width: 1100px) {
    .plot-series-groups { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  }
  .plot-group {
    border: 1px solid var(--line);
    background: var(--panel);
    padding: .6rem .75rem .7rem;
  }
  .plot-group h3 {
    margin: 0 0 .4rem;
    font-size: .78rem;
    letter-spacing: .08em;
    text-transform: uppercase;
    color: var(--accent);
  }
  .plot-group label {
    display: inline-flex; align-items: center; gap: .35rem;
    margin: .12rem .7rem .12rem 0;
    font-size: .82rem; color: var(--ink);
  }
  .plot-charts { display: flex; flex-direction: column; gap: .75rem; width: 100%; }
  .plot-chart {
    width: 100%;
    background: #0e1317;
    border: 1px solid var(--line);
    padding: .45rem .5rem .55rem;
  }
  .plot-chart h3 {
    margin: 0 0 .3rem;
    font-size: .82rem;
    color: var(--muted);
    font-weight: 600;
  }
  .plot-chart canvas {
    display: block; width: 100%; height: 220px;
    background: #0a0e12;
  }
  .plot-legend {
    display: flex; flex-wrap: wrap; gap: .3rem .85rem;
    margin-top: .35rem;
    font-family: "IBM Plex Mono", ui-monospace, monospace;
    font-size: .75rem; color: var(--muted);
  }
  .plot-legend .swatch {
    display: inline-block; width: .7rem; height: .7rem;
    margin-right: .3rem; vertical-align: -1px;
  }
  .train-grid {
    display: grid;
    gap: 1rem;
    grid-template-columns: 1.15fr 0.85fr;
  }
  @media (max-width: 980px) {
    .train-grid { grid-template-columns: 1fr; }
  }
  .instructions {
    font-size: .86rem;
    line-height: 1.45;
    color: var(--ink);
  }
  .instructions h3 {
    margin: .85rem 0 .35rem;
    font-size: .95rem;
    color: var(--accent);
  }
  .instructions h3:first-child { margin-top: 0; }
  .instructions ol { margin: .25rem 0 .5rem 1.15rem; padding: 0; }
  .instructions li { margin: .28rem 0; }
  .instructions a { color: #8ec7ff; }
  .train-banner {
    display: none;
    margin: .5rem 0;
    padding: .5rem .7rem;
    border: 1px solid var(--bad);
    color: #f0b4ae;
    background: #2a1513;
    font-size: .85rem;
  }
  .train-banner.show { display: block; }
  .counts {
    display: flex; flex-wrap: wrap; gap: .5rem;
    font-family: "IBM Plex Mono", ui-monospace, monospace;
    font-size: .82rem;
  }
  .counts span {
    border: 1px solid var(--line);
    padding: .25rem .55rem;
    background: #12171c;
  }
  .radio-group {
    display: flex; flex-wrap: wrap; gap: .55rem;
    align-items: stretch;
    margin: .2rem 0 .75rem;
    padding: .7rem .75rem;
    border: 1px solid var(--line);
    background: linear-gradient(180deg, #1a2229 0%, #12171c 100%);
  }
  .radio-group .rg-label {
    color: var(--accent);
    font-size: .78rem;
    letter-spacing: .08em;
    text-transform: uppercase;
    font-weight: 700;
    width: 100%;
    margin: 0 0 .15rem;
  }
  .radio-group .rg-options {
    display: flex; flex-wrap: wrap; gap: .5rem;
    width: 100%;
  }
  .radio-group label.rg-btn {
    position: relative;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: .45rem;
    flex: 1 1 10rem;
    min-height: 2.6rem;
    margin: 0;
    padding: .55rem 1rem;
    border: 1px solid var(--line);
    border-radius: 2px;
    background: #0e1318;
    color: var(--muted);
    font-size: .95rem;
    font-weight: 700;
    letter-spacing: .02em;
    cursor: pointer;
    user-select: none;
    transition: border-color .12s ease, color .12s ease, background .12s ease, box-shadow .12s ease;
  }
  .radio-group label.rg-btn:hover {
    border-color: var(--accent);
    color: var(--ink);
  }
  .radio-group label.rg-btn input {
    position: absolute;
    opacity: 0;
    pointer-events: none;
  }
  .radio-group label.rg-btn:has(input:checked) {
    border-color: var(--accent);
    color: var(--accent);
    background: #241c10;
    box-shadow: inset 0 0 0 1px rgba(196, 163, 90, 0.35), 0 0 0 1px rgba(196, 163, 90, 0.15);
  }
  .radio-group label.rg-btn:has(input:focus-visible) {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .radio-group label.rg-btn .rg-mark {
    width: .7rem; height: .7rem;
    border-radius: 50%;
    border: 2px solid currentColor;
    flex: 0 0 auto;
    box-sizing: border-box;
  }
  .radio-group label.rg-btn:has(input:checked) .rg-mark {
    background: var(--accent);
    box-shadow: inset 0 0 0 2px #241c10;
  }
  .grid {
    display: grid;
    gap: 1rem;
    grid-template-columns: 1.1fr 1fr;
  }
  @media (max-width: 980px) { .grid { grid-template-columns: 1fr; } }
  .panel {
    background: var(--panel);
    border: 1px solid var(--line);
    padding: 1rem 1.1rem 1.15rem;
  }
  .panel.full { grid-column: 1 / -1; }
  .panel h2 {
    margin: 0 0 .75rem;
    font-size: .72rem;
    text-transform: uppercase;
    letter-spacing: .14em;
    color: var(--muted);
    font-weight: 600;
  }
  .row { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }
  .row + .row { margin-top: .65rem; }
  button, .btn {
    appearance: none; border: 1px solid var(--line); background: #12171c;
    color: var(--ink); padding: .55rem .9rem; font: inherit; font-weight: 600;
    cursor: pointer;
  }
  button:hover { border-color: var(--accent); }
  button.ok { border-color: #2f6b4a; color: var(--ok); }
  button.bad { border-color: #7a3530; color: #f0a39c; }
  button.accent { border-color: var(--accent); color: var(--accent); }
  button:disabled { opacity: .45; cursor: not-allowed; }
  .meters {
    display: grid; grid-template-columns: repeat(3, 1fr); gap: .6rem;
  }
  .meter { background: #10151a; border: 1px solid var(--line); padding: .7rem .75rem; }
  .meter .lab { font-size: .68rem; letter-spacing: .12em; text-transform: uppercase; color: var(--muted); }
  .meter .val {
    font-family: "IBM Plex Mono", ui-monospace, monospace;
    font-size: 1.65rem; margin-top: .2rem;
  }
  .meter .val.live { color: var(--ok); }
  .meter .val.dead { color: var(--bad); }
  .kv {
    display: grid; grid-template-columns: auto 1fr; gap: .25rem .75rem;
    font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: .82rem;
  }
  .kv span:nth-child(odd) { color: var(--muted); }
  label.cap {
    display: flex; flex-direction: column; gap: .25rem; min-width: 9rem; flex: 1;
    font-size: .8rem; color: var(--muted);
  }
  input[type=range] { width: 100%; }
  .capnum { color: var(--ink); font-family: "IBM Plex Mono", ui-monospace, monospace; }
  #stickWrap {
    position: relative; width: min(280px, 100%); aspect-ratio: 1;
    margin: .5rem auto 0; background: var(--joy); border: 1px solid var(--line);
    touch-action: none; user-select: none;
  }
  #stickBase {
    position: absolute; inset: 12%; border: 1px dashed #33404a; border-radius: 50%;
  }
  #stickKnob {
    position: absolute; width: 56px; height: 56px; margin: -28px 0 0 -28px;
    left: 50%; top: 50%; border-radius: 50%;
    background: #2a3540; border: 2px solid var(--accent);
    box-shadow: 0 0 0 1px #0008;
  }
  .joyread {
    text-align: center; margin-top: .55rem;
    font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: .85rem; color: var(--muted);
  }
  #log {
    height: 9.5rem; overflow: auto; margin: 0;
    font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: .72rem;
    background: #0e1317; border: 1px solid var(--line); padding: .5rem .65rem;
    color: #b7c0c7; white-space: pre-wrap;
  }
  .err { color: var(--bad); min-height: 1.2em; margin-top: .5rem; font-size: .85rem; }
  .hint { color: var(--muted); font-size: .8rem; margin-top: .45rem; line-height: 1.35; }
  .preview {
    width: 100%; max-width: 640px; aspect-ratio: 4/3; object-fit: contain;
    background: #0a0e12; border: 1px solid var(--line); display: block; margin-top: .6rem;
  }
  .chk { display: flex; align-items: center; gap: .4rem; font-size: .85rem; color: var(--muted); }
  .tab-sub { color: var(--muted); font-size: .82rem; margin: 0 0 .75rem; }
  .cfg-grid {
    display: grid; gap: .75rem;
    grid-template-columns: 1fr;
    margin: .75rem 0;
  }
  @media (min-width: 720px) {
    .cfg-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (min-width: 1100px) {
    .cfg-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  }
  .cfg-card {
    background: var(--panel);
    border: 1px solid var(--line);
    padding: .7rem .8rem .75rem;
  }
  .cfg-card.dirty { border-color: var(--accent); }
  .cfg-name { font-weight: 650; font-size: .92rem; }
  .cfg-desc { color: var(--muted); font-size: .78rem; line-height: 1.35; margin: .28rem 0 .5rem; }
  .cfg-row { display: flex; gap: .55rem; align-items: center; }
  .cfg-row input[type=range] { flex: 1; }
  .cfg-num {
    width: 5.4rem; background: #0e1318; color: var(--ink);
    border: 1px solid var(--line); padding: .3rem .4rem;
    font-family: "IBM Plex Mono", ui-monospace, monospace;
  }
  .cfg-live {
    margin-top: .35rem; color: var(--accent);
    font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: .8rem;
  }
  .save-line { color: var(--muted); font-size: .8rem; margin-left: .4rem; }
  .log-tools { display: flex; flex-wrap: wrap; gap: .4rem; margin-bottom: .55rem; }
  .log-tools button.active { border-color: var(--accent); color: var(--accent); }
  #log { height: min(70vh, 32rem); }
  #log .errline { color: #f0a39c; }
  .uart-pill { font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: .8rem; color: var(--muted); }
  .timing-watch {
    font-family: "IBM Plex Mono", ui-monospace, monospace;
    font-size: clamp(2.4rem, 8vw, 4.2rem);
    letter-spacing: .04em;
    margin: .2rem 0 .35rem;
  }
  .timing-meta { color: var(--muted); font-size: .9rem; margin: 0 0 .75rem; }
  .timing-readouts { display: flex; flex-wrap: wrap; gap: .55rem; margin-bottom: .85rem; }
  .timing-readouts .stat {
    border: 1px solid var(--line); background: #12171c; padding: .4rem .65rem;
    min-width: 7.5rem;
  }
  .timing-table-wrap { overflow-x: auto; max-width: 100%; }
  .timing-table { width: 100%; border-collapse: collapse; font-size: .82rem; }
  .timing-table th, .timing-table td {
    border-bottom: 1px solid var(--line); padding: .4rem .35rem; text-align: left; vertical-align: middle;
  }
  .timing-table input[type="text"] {
    width: 100%; min-width: 7rem; background: #0e1318; color: var(--ink);
    border: 1px solid var(--line); padding: .3rem .4rem; font: inherit;
  }
  .timing-summary { display: flex; flex-wrap: wrap; gap: .55rem; margin: .4rem 0 .7rem; }
</style>
</head>
<body>
<header>
  <div class="uart-pill" id="uartReady">UART …</div>
  <img class="dash-banner" src="/dashboard-banner.png" alt="Wrong-Way Arrow RC Car dashboard"/>
  <div class="row header-actions">
    <button type="button" id="btnRefresh" class="accent">Refresh STATUS</button>
    <button type="button" id="btnStop" class="bad">STOP</button>
    <button type="button" id="btnReset">RESET</button>
    <button type="button" id="btnManual">MANUAL</button>
    <button type="button" id="btnPowerOff" class="bad">Power off Pi</button>
  </div>
</header>

<div class="shell">
  <div class="status-row">
    <div class="status-strip">
      <div class="status-kv" id="statusKv"></div>
      <div class="err" id="err"></div>
    </div>
    <aside class="quick-actions">
      <h2>Quick actions</h2>
      <button type="button" id="btnPullL" class="accent">PULLOVER LEFT</button>
      <button type="button" id="btnPullR" class="accent">PULLOVER RIGHT</button>
      <button type="button" id="btnTimedLq" class="accent">TIMED LEFT</button>
      <button type="button" id="btnTimedRq" class="accent">TIMED RIGHT</button>
      <button type="button" id="btnGradRunQ" class="accent">GRAD STOP</button>
      <button type="button" id="btnPullAbort" class="bad">ABORT</button>
      <button type="button" id="btnDetArm" class="ok">Arm detection</button>
      <button type="button" id="btnDetDisarm" class="bad">Disarm</button>
    </aside>
  </div>

  <nav class="tabs" id="tabBar" role="tablist">
    <button type="button" class="tab active" data-tab="sonar">Sonar</button>
    <button type="button" class="tab" data-tab="plots">Plots</button>
    <button type="button" class="tab" data-tab="pullover">Pullover</button>
    <button type="button" class="tab" data-tab="timedpull">Timed pull</button>
    <button type="button" class="tab" data-tab="gradstop">Grad stop</button>
    <button type="button" class="tab" data-tab="detection">Detection</button>
    <button type="button" class="tab" data-tab="indicators">Indicators</button>
    <button type="button" class="tab" data-tab="train">Train</button>
    <button type="button" class="tab" data-tab="drive">Drive</button>
    <button type="button" class="tab" data-tab="timing">Timing</button>
    <button type="button" class="tab" data-tab="log">Log</button>
  </nav>

  <div class="tab-panel active" id="tab-sonar">
    <div class="grid">
      <section class="panel full">
        <h2>Sonar</h2>
        <p class="tab-sub">Live filtered ranges and shared safety knobs used by pull-over and timed pull.</p>
        <div class="row">
          <button type="button" id="btnSonarOn" class="ok">Sonar ON</button>
          <button type="button" id="btnSonarOff" class="bad">Sonar OFF</button>
        </div>
        <div class="meters" style="margin-top:.75rem">
          <div class="meter"><div class="lab">Front GP14/15</div><div class="val dead" id="v-front">—</div></div>
          <div class="meter"><div class="lab">Left GP8/9</div><div class="val dead" id="v-left">—</div></div>
          <div class="meter"><div class="lab">Right GP16/17</div><div class="val dead" id="v-right">—</div></div>
        </div>
        <div class="cfg-grid" id="sonarSafetyCards">
          <div class="cfg-card" data-key="ssBlind">
            <div class="cfg-name">Blind time</div>
            <p class="cfg-desc">If a required sensor stays without a valid reading this long while moving, STOP (BLIND). Shorter is safer; too short stops on one bad ping. Range 50–1000 ms.</p>
            <div class="cfg-row"><input type="range" id="ssBlind" min="50" max="1000" step="10" value="200"/><input class="cfg-num" type="number" id="ssBlindBox" min="50" max="1000" value="200"/></div>
            <div class="cfg-live"><span id="ssBlindN">200</span> ms</div>
          </div>
          <div class="cfg-card" data-key="ssHold">
            <div class="cfg-name">Hold time</div>
            <p class="cfg-desc">After one missed ping, keep the last good distance this long before treating the sensor as blind. Range 0–400 ms.</p>
            <div class="cfg-row"><input type="range" id="ssHold" min="0" max="400" step="10" value="250"/><input class="cfg-num" type="number" id="ssHoldBox" min="0" max="400" value="250"/></div>
            <div class="cfg-live"><span id="ssHoldN">250</span> ms</div>
          </div>
          <div class="cfg-card" data-key="ssSpike">
            <div class="cfg-name">Spike reject</div>
            <p class="cfg-desc">Ignore a single jump larger than this. A repeated new distance is accepted. Range 10–100 cm.</p>
            <div class="cfg-row"><input type="range" id="ssSpike" min="10" max="100" value="40"/><input class="cfg-num" type="number" id="ssSpikeBox" min="10" max="100" value="40"/></div>
            <div class="cfg-live"><span id="ssSpikeN">40</span> cm</div>
          </div>
          <div class="cfg-card" data-key="ssSlowCm">
            <div class="cfg-name">Slow zone</div>
            <p class="cfg-desc">Start slowing when front is closer than front-stop plus this margin. Range 0–50 cm.</p>
            <div class="cfg-row"><input type="range" id="ssSlowCm" min="0" max="50" value="20"/><input class="cfg-num" type="number" id="ssSlowCmBox" min="0" max="50" value="20"/></div>
            <div class="cfg-live"><span id="ssSlowCmN">20</span> cm</div>
          </div>
          <div class="cfg-card" data-key="ssSlowPct">
            <div class="cfg-name">Slow creep</div>
            <p class="cfg-desc">Creep throttle inside the slow zone, as a percent of normal creep. Range 10–100%.</p>
            <div class="cfg-row"><input type="range" id="ssSlowPct" min="10" max="100" value="50"/><input class="cfg-num" type="number" id="ssSlowPctBox" min="10" max="100" value="50"/></div>
            <div class="cfg-live"><span id="ssSlowPctN">50</span> %</div>
          </div>
          <div class="cfg-card" data-key="ssPing">
            <div class="cfg-name">Ping gap</div>
            <p class="cfg-desc">Time between sonar pings. Lower updates faster; too low raises crosstalk. Range 40–120 ms.</p>
            <div class="cfg-row"><input type="range" id="ssPing" min="40" max="120" value="60"/><input class="cfg-num" type="number" id="ssPingBox" min="40" max="120" value="60"/></div>
            <div class="cfg-live"><span id="ssPingN">60</span> ms</div>
          </div>
        </div>
        <div class="row">
          <button type="button" id="btnApplySonarSafety" class="accent">Apply</button>
          <button type="button" id="btnReloadSonarSafety">Reload from board</button>
          <span class="save-line" id="sonarSaveLine"></span>
        </div>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-plots">
    <div class="grid">
      <section class="panel full">
        <h2>Plots</h2>
        <p class="tab-sub">Live traces of dashboard readings. Sampling continues while this tab is paused. Invalid sonar values appear as gaps.</p>
        <div class="plot-health" id="plotHealth"></div>
        <div class="row">
          <button type="button" id="btnPlotMon" class="accent">Monitoring</button>
          <button type="button" id="btnPlotDbg">Debugging</button>
          <button type="button" id="btnPlotHealth">Health check</button>
        </div>
        <div class="cfg-grid">
          <div class="cfg-card">
            <div class="cfg-name">Time window</div>
            <p class="cfg-desc">How much recent history to draw. The sampler keeps about 5 minutes.</p>
            <div class="row">
              <button type="button" class="plot-win" data-win="10">10 s</button>
              <button type="button" class="plot-win" data-win="30">30 s</button>
              <button type="button" class="plot-win" data-win="60">60 s</button>
              <button type="button" class="plot-win" data-win="300">5 min</button>
            </div>
          </div>
          <div class="cfg-card">
            <div class="cfg-name">Layout</div>
            <p class="cfg-desc">Overlay draws every selected series on one chart. Split uses one chart per group.</p>
            <div class="row">
              <button type="button" id="btnPlotOverlay">Overlay</button>
              <button type="button" id="btnPlotSplit">Split</button>
            </div>
          </div>
          <div class="cfg-card">
            <div class="cfg-name">Y axis</div>
            <p class="cfg-desc">Auto fits the visible values. Manual uses the min and max below.</p>
            <div class="row">
              <button type="button" id="btnPlotYAuto">Auto</button>
              <button type="button" id="btnPlotYMan">Manual</button>
            </div>
            <div class="cfg-row" style="margin-top:.5rem">
              <label class="cap">Min <input class="cfg-num" type="number" id="plotYMin" value="0"/></label>
              <label class="cap">Max <input class="cfg-num" type="number" id="plotYMax" value="100"/></label>
            </div>
          </div>
        </div>
        <div class="plot-series-groups">
          <div class="plot-group"><h3>Sonar</h3>
            <label><input type="checkbox" class="plot-series" value="front"/> Front</label>
            <label><input type="checkbox" class="plot-series" value="left"/> Left</label>
            <label><input type="checkbox" class="plot-series" value="right"/> Right</label>
          </div>
          <div class="plot-group"><h3>Drive</h3>
            <label><input type="checkbox" class="plot-series" value="steer_in"/> Steer in</label>
            <label><input type="checkbox" class="plot-series" value="steer_out"/> Steer out</label>
            <label><input type="checkbox" class="plot-series" value="thr_in"/> Throttle in</label>
            <label><input type="checkbox" class="plot-series" value="thr_out"/> Throttle out</label>
            <label><input type="checkbox" class="plot-series" value="forward_cap"/> Forward cap</label>
            <label><input type="checkbox" class="plot-series" value="reverse_cap"/> Reverse cap</label>
            <label><input type="checkbox" class="plot-series" value="drive_active"/> Drive active</label>
            <label><input type="checkbox" class="plot-series" value="pi_control"/> Pi control</label>
          </div>
          <div class="plot-group"><h3>Status</h3>
            <label><input type="checkbox" class="plot-series" value="armed"/> Armed</label>
            <label><input type="checkbox" class="plot-series" value="rc_ok"/> RC OK</label>
            <label><input type="checkbox" class="plot-series" value="uart_ready"/> UART ready</label>
            <label><input type="checkbox" class="plot-series" value="sonar_active"/> Sonar active</label>
            <label><input type="checkbox" class="plot-series" value="detection_armed"/> Detection armed</label>
            <label><input type="checkbox" class="plot-series" value="mode"/> Mode</label>
          </div>
          <div class="plot-group"><h3>Detection</h3>
            <label><input type="checkbox" class="plot-series" value="pred_conf"/> Confidence</label>
            <label><input type="checkbox" class="plot-series" value="pred_status"/> Status</label>
            <label><input type="checkbox" class="plot-series" value="wrong_streak"/> Wrong streak</label>
            <label><input type="checkbox" class="plot-series" value="cooldown_remaining_ms"/> Cooldown</label>
          </div>
          <div class="plot-group"><h3>Indicators</h3>
            <label><input type="checkbox" class="plot-series" value="indicator_mode"/> Mode</label>
          </div>
        </div>
        <div class="row">
          <button type="button" id="btnPlotPause">Pause</button>
          <button type="button" id="btnPlotClear">Clear</button>
          <button type="button" id="btnPlotCsv">Download CSV</button>
          <button type="button" id="btnPlotSonarOn" class="ok">Sonar ON</button>
          <button type="button" id="btnPlotSonarOff" class="bad">Sonar OFF</button>
        </div>
        <p class="hint" id="plotHint">Sonar traces stay empty until ranging is ON. Mode codes: MANUAL=0, AUTO=1, STOPPED=2, OVERRIDE=3, PULLOVER=4, GRADSTOP=5, TIMEDPULL=6. Indicator: OFF=0, LEFT=1, RIGHT=2, HAZARD=3. Detection: correct=1, wrong=-1, none=0.</p>
        <div class="plot-charts" id="plotCharts"></div>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-pullover">
    <div class="grid">
      <section class="panel full">
        <h2>Pull-over</h2>
        <p class="tab-sub">Closed-loop sonar pull-over. Front stop and safety cards decide when to halt.</p>
        <div class="row">
          <button type="button" id="btnPullL2" class="accent">PULLOVER LEFT</button>
          <button type="button" id="btnPullR2" class="accent">PULLOVER RIGHT</button>
          <button type="button" id="btnPullAbort2" class="bad">ABORT</button>
        </div>
        <p class="hint">Takes over even if TX sticks are not centered. Uses front + side sonar. Keep clear / wheels lifted for first runs.</p>
        <div class="cfg-grid">
          <div class="cfg-card"><div class="cfg-name">Side target</div><p class="cfg-desc">Desired gap from the side sonar to the wall. Range 5–80 cm.</p><div class="cfg-row"><input type="range" id="poSide" min="5" max="80" value="10"/><input class="cfg-num" type="number" id="poSideBox" min="5" max="80" value="10"/></div><div class="cfg-live"><span id="poSideN">10</span> cm</div></div>
          <div class="cfg-card"><div class="cfg-name">Side band</div><p class="cfg-desc">Accept the side target within plus or minus this band. Range 1–20 cm.</p><div class="cfg-row"><input type="range" id="poBand" min="1" max="20" value="2"/><input class="cfg-num" type="number" id="poBandBox" min="1" max="20" value="2"/></div><div class="cfg-live"><span id="poBandN">2</span> cm</div></div>
          <div class="cfg-card"><div class="cfg-name">Front stop</div><p class="cfg-desc">Pull-over latches STOP when the filtered front reading is closer than this. Default 40 cm (~1 s at 0.374 m/s). Range 10–100 cm.</p><div class="cfg-row"><input type="range" id="poFront" min="10" max="100" value="40"/><input class="cfg-num" type="number" id="poFrontBox" min="10" max="100" value="40"/></div><div class="cfg-live"><span id="poFrontN">40</span> cm</div></div>
          <div class="cfg-card"><div class="cfg-name">Creep</div><p class="cfg-desc">Forward throttle while seeking the side target. Range 5–40%.</p><div class="cfg-row"><input type="range" id="poCreep" min="5" max="40" value="10"/><input class="cfg-num" type="number" id="poCreepBox" min="5" max="40" value="10"/></div><div class="cfg-live"><span id="poCreepN">10</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Steer max</div><p class="cfg-desc">Maximum steer toward the wall while closing the side gap. Range 5–50%.</p><div class="cfg-row"><input type="range" id="poSteer" min="5" max="50" value="28"/><input class="cfg-num" type="number" id="poSteerBox" min="5" max="50" value="28"/></div><div class="cfg-live"><span id="poSteerN">28</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Stable hold</div><p class="cfg-desc">How long the side reading must stay in band before the manoeuvre finishes. Range 100–3000 ms.</p><div class="cfg-row"><input type="range" id="poStable" min="100" max="3000" step="50" value="400"/><input class="cfg-num" type="number" id="poStableBox" min="100" max="3000" value="400"/></div><div class="cfg-live"><span id="poStableN">400</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Timeout</div><p class="cfg-desc">Abort pull-over if it has not finished in this time. Range 3000–60000 ms.</p><div class="cfg-row"><input type="range" id="poTimeout" min="3000" max="60000" step="1000" value="15000"/><input class="cfg-num" type="number" id="poTimeoutBox" min="3000" max="60000" value="15000"/></div><div class="cfg-live"><span id="poTimeoutN">15000</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Blind time</div><p class="cfg-desc">Shared safety: STOP if front stays without a valid reading this long. Range 50–1000 ms.</p><div class="cfg-row"><input type="range" id="poBlind" min="50" max="1000" step="10" value="200"/><input class="cfg-num" type="number" id="poBlindBox" min="50" max="1000" value="200"/></div><div class="cfg-live"><span id="poBlindN">200</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Hold time</div><p class="cfg-desc">Shared safety: keep last good distance after a miss. Range 0–400 ms.</p><div class="cfg-row"><input type="range" id="poHold" min="0" max="400" step="10" value="250"/><input class="cfg-num" type="number" id="poHoldBox" min="0" max="400" value="250"/></div><div class="cfg-live"><span id="poHoldN">250</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Spike reject</div><p class="cfg-desc">Shared safety: ignore a jump larger than this. Range 10–100 cm.</p><div class="cfg-row"><input type="range" id="poSpike" min="10" max="100" value="40"/><input class="cfg-num" type="number" id="poSpikeBox" min="10" max="100" value="40"/></div><div class="cfg-live"><span id="poSpikeN">40</span> cm</div></div>
          <div class="cfg-card"><div class="cfg-name">Slow zone</div><p class="cfg-desc">Shared safety: start slowing this far before front stop. Range 0–50 cm.</p><div class="cfg-row"><input type="range" id="poSlowCm" min="0" max="50" value="20"/><input class="cfg-num" type="number" id="poSlowCmBox" min="0" max="50" value="20"/></div><div class="cfg-live"><span id="poSlowCmN">20</span> cm</div></div>
          <div class="cfg-card"><div class="cfg-name">Slow creep</div><p class="cfg-desc">Shared safety: creep percent inside the slow zone. Range 10–100%.</p><div class="cfg-row"><input type="range" id="poSlowPct" min="10" max="100" value="50"/><input class="cfg-num" type="number" id="poSlowPctBox" min="10" max="100" value="50"/></div><div class="cfg-live"><span id="poSlowPctN">50</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Ping gap</div><p class="cfg-desc">Shared safety: time between pings. Range 40–120 ms.</p><div class="cfg-row"><input type="range" id="poPing" min="40" max="120" value="60"/><input class="cfg-num" type="number" id="poPingBox" min="40" max="120" value="60"/></div><div class="cfg-live"><span id="poPingN">60</span> ms</div></div>
        </div>
        <div class="row">
          <button type="button" id="btnApplyPullCfg" class="accent">Apply</button>
          <button type="button" id="btnReloadPullCfg">Reload from board</button>
          <span class="save-line" id="pullSaveLine"></span>
        </div>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-gradstop">
    <div class="grid">
      <section class="panel full">
        <h2>Gradual stop</h2>
        <p class="tab-sub">Ramp throttle to neutral, then latched STOP. Same manoeuvre as Detection gradual stop.</p>
        <p class="hint">Use RESET to clear the latched STOP after the ramp finishes.</p>
        <div class="row">
          <button type="button" id="btnGradRun" class="accent">GRADUAL STOP</button>
          <button type="button" id="btnGradAbort" class="bad">ABORT</button>
        </div>
        <div class="cfg-grid">
          <div class="cfg-card"><div class="cfg-name">Ramp duration</div><p class="cfg-desc">Time to ramp throttle from the current output to neutral. Default 2500 ms. Range 500–10000 ms.</p><div class="cfg-row"><input type="range" id="gsDur" min="500" max="10000" step="100" value="2500"/><input class="cfg-num" type="number" id="gsDurBox" min="500" max="10000" value="2500"/></div><div class="cfg-live"><span id="gsDurN">2500</span> ms</div></div>
        </div>
        <div class="row">
          <button type="button" id="btnApplyGradCfg" class="accent">Apply</button>
          <button type="button" id="btnReloadGradCfg">Reload from board</button>
          <span class="save-line" id="gradSaveLine"></span>
        </div>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-timedpull">
    <div class="grid">
      <section class="panel full">
        <h2>Timed pull (open-loop)</h2>
        <p class="tab-sub">Creep, then turn, then straighten, then latched STOP. Shorten a phase if the car still reaches the wall.</p>
        <div class="row">
          <button type="button" id="btnTimedL" class="accent">TIMED LEFT</button>
          <button type="button" id="btnTimedR" class="accent">TIMED RIGHT</button>
          <button type="button" id="btnTimedAbort" class="bad">ABORT</button>
        </div>
        <div class="cfg-grid">
          <div class="cfg-card"><div class="cfg-name">Use sonar interrupt</div><p class="cfg-desc">When on, any sensor closer than the interrupt distance, or blind past the blind time, aborts the phase. Default on.</p><label class="chk"><input type="checkbox" id="tpSonar" checked/> Enabled</label></div>
          <div class="cfg-card"><div class="cfg-name">Interrupt distance</div><p class="cfg-desc">Close-range abort for timed pull. Separate from pull-over front stop. Range 3–80 cm.</p><div class="cfg-row"><input type="range" id="tpInterrupt" min="3" max="80" value="10"/><input class="cfg-num" type="number" id="tpInterruptBox" min="3" max="80" value="10"/></div><div class="cfg-live"><span id="tpInterruptN">10</span> cm</div></div>
          <div class="cfg-card"><div class="cfg-name">Creep throttle</div><p class="cfg-desc">Forward power during the first straight creep, wheels centred. Range 0–40%.</p><div class="cfg-row"><input type="range" id="tpCreepPct" min="0" max="40" value="12"/><input class="cfg-num" type="number" id="tpCreepPctBox" min="0" max="40" value="12"/></div><div class="cfg-live"><span id="tpCreepPctN">12</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Creep time</div><p class="cfg-desc">How long that first creep lasts. Range 0–10000 ms.</p><div class="cfg-row"><input type="range" id="tpCreepMs" min="0" max="10000" step="50" value="800"/><input class="cfg-num" type="number" id="tpCreepMsBox" min="0" max="10000" value="800"/></div><div class="cfg-live"><span id="tpCreepMsN">800</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Steer</div><p class="cfg-desc">How far the wheels turn toward the pull side. Range 5–80%.</p><div class="cfg-row"><input type="range" id="tpSteer" min="5" max="80" value="35"/><input class="cfg-num" type="number" id="tpSteerBox" min="5" max="80" value="35"/></div><div class="cfg-live"><span id="tpSteerN">35</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Turn throttle</div><p class="cfg-desc">Forward power while steering. Range 0–40%.</p><div class="cfg-row"><input type="range" id="tpTurnThr" min="0" max="40" value="10"/><input class="cfg-num" type="number" id="tpTurnThrBox" min="0" max="40" value="10"/></div><div class="cfg-live"><span id="tpTurnThrN">10</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Turn time</div><p class="cfg-desc">How long the car stays turned. Too long is a common way to reach a wall. Range 100–15000 ms.</p><div class="cfg-row"><input type="range" id="tpTurnMs" min="100" max="15000" step="50" value="1500"/><input class="cfg-num" type="number" id="tpTurnMsBox" min="100" max="15000" value="1500"/></div><div class="cfg-live"><span id="tpTurnMsN">1500</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Straight throttle</div><p class="cfg-desc">Power after the wheels straighten. 0 means coast/stop rolling before the final latch. Range 0–40%.</p><div class="cfg-row"><input type="range" id="tpStraightThr" min="0" max="40" value="0"/><input class="cfg-num" type="number" id="tpStraightThrBox" min="0" max="40" value="0"/></div><div class="cfg-live"><span id="tpStraightThrN">0</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Straight time</div><p class="cfg-desc">How long to hold straight before latched STOP. Range 0–10000 ms.</p><div class="cfg-row"><input type="range" id="tpStraightMs" min="0" max="10000" step="50" value="400"/><input class="cfg-num" type="number" id="tpStraightMsBox" min="0" max="10000" value="400"/></div><div class="cfg-live"><span id="tpStraightMsN">400</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Blind time</div><p class="cfg-desc">Shared safety: abort if a sensor stays without a valid reading this long. Range 50–1000 ms.</p><div class="cfg-row"><input type="range" id="tpBlind" min="50" max="1000" step="10" value="200"/><input class="cfg-num" type="number" id="tpBlindBox" min="50" max="1000" value="200"/></div><div class="cfg-live"><span id="tpBlindN">200</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Hold time</div><p class="cfg-desc">Shared safety: keep last good distance after a miss. Range 0–400 ms.</p><div class="cfg-row"><input type="range" id="tpHold" min="0" max="400" step="10" value="250"/><input class="cfg-num" type="number" id="tpHoldBox" min="0" max="400" value="250"/></div><div class="cfg-live"><span id="tpHoldN">250</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Spike reject</div><p class="cfg-desc">Shared safety: ignore a jump larger than this. Range 10–100 cm.</p><div class="cfg-row"><input type="range" id="tpSpike" min="10" max="100" value="40"/><input class="cfg-num" type="number" id="tpSpikeBox" min="10" max="100" value="40"/></div><div class="cfg-live"><span id="tpSpikeN">40</span> cm</div></div>
          <div class="cfg-card"><div class="cfg-name">Slow zone</div><p class="cfg-desc">Shared safety: used by pull-over creep. Range 0–50 cm.</p><div class="cfg-row"><input type="range" id="tpSlowCm" min="0" max="50" value="20"/><input class="cfg-num" type="number" id="tpSlowCmBox" min="0" max="50" value="20"/></div><div class="cfg-live"><span id="tpSlowCmN">20</span> cm</div></div>
          <div class="cfg-card"><div class="cfg-name">Slow creep</div><p class="cfg-desc">Shared safety: pull-over creep percent inside the slow zone. Range 10–100%.</p><div class="cfg-row"><input type="range" id="tpSlowPct" min="10" max="100" value="50"/><input class="cfg-num" type="number" id="tpSlowPctBox" min="10" max="100" value="50"/></div><div class="cfg-live"><span id="tpSlowPctN">50</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Ping gap</div><p class="cfg-desc">Shared safety: time between pings. Range 40–120 ms.</p><div class="cfg-row"><input type="range" id="tpPing" min="40" max="120" value="60"/><input class="cfg-num" type="number" id="tpPingBox" min="40" max="120" value="60"/></div><div class="cfg-live"><span id="tpPingN">60</span> ms</div></div>
        </div>
        <div class="row">
          <button type="button" id="btnApplyTimedCfg" class="accent">Apply</button>
          <button type="button" id="btnReloadTimedCfg">Reload from board</button>
          <span class="save-line" id="timedSaveLine"></span>
        </div>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-detection">
    <div class="grid">
      <section class="panel full">
        <h2>Detection / auto-emergency</h2>
        <p class="tab-sub">Arm CSI detection. Consecutive wrong predictions run the selected emergency action.</p>
        <div class="radio-group" role="radiogroup" aria-label="Emergency action">
          <div class="rg-label">Emergency action</div>
          <div class="rg-options">
            <label class="rg-btn" for="detEmergGrad">
              <input type="radio" name="detEmergMode" id="detEmergGrad" value="GRADUAL_STOP" checked/>
              <span class="rg-mark" aria-hidden="true"></span>
              <span>Gradual stop</span>
            </label>
            <label class="rg-btn" for="detEmergPull">
              <input type="radio" name="detEmergMode" id="detEmergPull" value="PULLOVER"/>
              <span class="rg-mark" aria-hidden="true"></span>
              <span>Pullover (sonar)</span>
            </label>
            <label class="rg-btn" for="detEmergTimed">
              <input type="radio" name="detEmergMode" id="detEmergTimed" value="TIMED_PULL"/>
              <span class="rg-mark" aria-hidden="true"></span>
              <span>Timed pull</span>
            </label>
          </div>
        </div>
        <div class="radio-group" role="radiogroup" aria-label="Emergency indicators">
          <div class="rg-label">Emergency indicators</div>
          <div class="rg-options">
            <label class="rg-btn" for="detIndHazard">
              <input type="radio" name="detEmergInd" id="detIndHazard" value="HAZARD" checked/>
              <span class="rg-mark" aria-hidden="true"></span>
              <span>Hazards</span>
            </label>
            <label class="rg-btn" for="detIndSide">
              <input type="radio" name="detEmergInd" id="detIndSide" value="SIDE"/>
              <span class="rg-mark" aria-hidden="true"></span>
              <span>Side</span>
            </label>
            <label class="rg-btn" for="detIndOff">
              <input type="radio" name="detEmergInd" id="detIndOff" value="OFF"/>
              <span class="rg-mark" aria-hidden="true"></span>
              <span>Off</span>
            </label>
            <label class="rg-btn" for="detIndKeep">
              <input type="radio" name="detEmergInd" id="detIndKeep" value="KEEP"/>
              <span class="rg-mark" aria-hidden="true"></span>
              <span>Keep</span>
            </label>
          </div>
        </div>
        <p class="hint">Hazards = both sides blink. Side = pullover turn signal (gradual stop still hazards). Off = clear lamps. Keep = leave indicators alone.</p>
        <div class="row">
          <button type="button" id="btnDetArm2" class="ok">Arm detection</button>
          <button type="button" id="btnDetDisarm2" class="bad">Disarm</button>
          <button type="button" id="btnEmergTest" class="accent">Gradual stop (test)</button>
          <button type="button" id="btnEmergAbort" class="bad">Gradual stop abort</button>
        </div>
        <p class="hint">Green = ready · Yellow = armed · Red = wrong/emergency. Consecutive <code>wrong</code> runs the selected emergency action (default: gradual stop). Gradual stop ends with latched STOP — use RESET. Do not run live_arrow_* while this owns the LEDs.</p>
        <div class="cfg-grid">
          <div class="cfg-card" id="detSideWrap"><div class="cfg-name">Side</div><p class="cfg-desc">Pull side used when emergency mode is Pullover or Timed pull.</p><select id="detSide" style="background:#12171c;color:var(--ink);border:1px solid var(--line);padding:.35rem"><option value="RIGHT" selected>RIGHT</option><option value="LEFT">LEFT</option></select></div>
          <div class="cfg-card" id="detGradWrap"><div class="cfg-name">Ramp duration</div><p class="cfg-desc">Gradual-stop ramp time used by Detection emergency. Range 500–10000 ms.</p><div class="cfg-row"><input type="range" id="detGradMs" min="500" max="10000" step="100" value="2500"/><input class="cfg-num" type="number" id="detGradMsBox" min="500" max="10000" value="2500"/></div><div class="cfg-live"><span id="detGradMsN">2500</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Wrong streak N</div><p class="cfg-desc">Consecutive wrong predictions needed to trigger emergency. Range 2–30.</p><div class="cfg-row"><input type="range" id="detStreak" min="2" max="30" value="5"/><input class="cfg-num" type="number" id="detStreakBox" min="2" max="30" value="5"/></div><div class="cfg-live"><span id="detStreakN">5</span></div></div>
          <div class="cfg-card"><div class="cfg-name">Confidence min</div><p class="cfg-desc">Ignore predictions below this confidence. Range 0.30–0.95.</p><div class="cfg-row"><input type="range" id="detConf" min="30" max="95" value="60"/><input class="cfg-num" type="number" id="detConfBox" min="30" max="95" value="60"/></div><div class="cfg-live"><span id="detConfN">0.60</span></div></div>
          <div class="cfg-card"><div class="cfg-name">Cooldown</div><p class="cfg-desc">Wait this long after an emergency before another can fire. Range 3000–120000 ms.</p><div class="cfg-row"><input type="range" id="detCool" min="3000" max="120000" step="1000" value="15000"/><input class="cfg-num" type="number" id="detCoolBox" min="3000" max="120000" value="15000"/></div><div class="cfg-live"><span id="detCoolN">15000</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Process every N</div><p class="cfg-desc">Run the model on every Nth camera frame. Range 1–10.</p><div class="cfg-row"><input type="range" id="detEvery" min="1" max="10" value="2"/><input class="cfg-num" type="number" id="detEveryBox" min="1" max="10" value="2"/></div><div class="cfg-live"><span id="detEveryN">2</span></div></div>
          <div class="cfg-card"><div class="cfg-name">JPEG quality</div><p class="cfg-desc">Preview JPEG quality. Range 40–85.</p><div class="cfg-row"><input type="range" id="detJpeg" min="40" max="85" value="65"/><input class="cfg-num" type="number" id="detJpegBox" min="40" max="85" value="65"/></div><div class="cfg-live"><span id="detJpegN">65</span></div></div>
          <div class="cfg-card"><div class="cfg-name">Auto emergency</div><p class="cfg-desc">When on, a wrong streak runs the selected emergency action.</p><label class="chk"><input type="checkbox" id="detAuto" checked/> Enabled</label></div>
          <div class="cfg-card"><div class="cfg-name">Preview</div><p class="cfg-desc">Show the armed-only MJPEG preview on this tab.</p><label class="chk"><input type="checkbox" id="detPreview" checked/> Enabled</label></div>
          <div class="cfg-card"><div class="cfg-name">none resets streak</div><p class="cfg-desc">A none/control prediction clears the wrong streak.</p><label class="chk"><input type="checkbox" id="detNoneReset" checked/> Enabled</label></div>
          <div class="cfg-card"><div class="cfg-name">correct resets streak</div><p class="cfg-desc">A correct-way prediction clears the wrong streak.</p><label class="chk"><input type="checkbox" id="detCorrectReset" checked/> Enabled</label></div>
          <div class="cfg-card"><div class="cfg-name">Disarm after emergency</div><p class="cfg-desc">Disarm detection after the emergency manoeuvre finishes.</p><label class="chk"><input type="checkbox" id="detDisarmAfter"/> Enabled</label></div>
        </div>
        <div class="row">
          <button type="button" id="btnDetCfg" class="accent">Apply</button>
          <span class="save-line" id="detSaveLine"></span>
        </div>
        <img id="detPreviewImg" class="preview" alt="detection preview (armed only)" src=""/>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-indicators">
    <div class="grid">
      <section class="panel full">
        <h2>Turn indicators / hazards</h2>
        <p class="tab-sub">Live lamp state plus hold and blink timing. GP6 left, GP7 right.</p>
        <p class="hint">RP2040 GP6 = left (LF+LR) · GP7 = right (RF+RR). Standard LEDs, 220 Ω each. Auto blinks on steer-hold or stopped+steer.</p>
        <div class="row">
          <span class="hint">State: <b id="indState">OFF</b> · <span id="indSource">AUTO</span></span>
        </div>
        <div class="row">
          <button type="button" id="btnIndLeft" class="accent">Left</button>
          <button type="button" id="btnIndRight" class="accent">Right</button>
          <button type="button" id="btnIndHazard" class="bad">Hazards</button>
          <button type="button" id="btnIndOff">Off</button>
        </div>
        <div class="cfg-grid">
          <div class="cfg-card"><div class="cfg-name">Auto signals</div><p class="cfg-desc">Blink automatically from steer hold or stopped+steer.</p><label class="chk"><input type="checkbox" id="indAuto" checked/> Enabled</label></div>
          <div class="cfg-card"><div class="cfg-name">Hold (moving)</div><p class="cfg-desc">Keep the indicator on this long after steer returns toward centre while moving. Range 500–10000 ms.</p><div class="cfg-row"><input type="range" id="indHold" min="500" max="10000" step="100" value="2000"/><input class="cfg-num" type="number" id="indHoldBox" min="500" max="10000" value="2000"/></div><div class="cfg-live"><span id="indHoldN">2000</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Stopped hold</div><p class="cfg-desc">Keep the indicator on this long after stopping with steer held. Range 0–5000 ms.</p><div class="cfg-row"><input type="range" id="indStopped" min="0" max="5000" step="50" value="500"/><input class="cfg-num" type="number" id="indStoppedBox" min="0" max="5000" value="500"/></div><div class="cfg-live"><span id="indStoppedN">500</span> ms</div></div>
          <div class="cfg-card"><div class="cfg-name">Blink half-period</div><p class="cfg-desc">On/off half-cycle of the blink. Range 100–1000 ms.</p><div class="cfg-row"><input type="range" id="indBlink" min="100" max="1000" step="50" value="400"/><input class="cfg-num" type="number" id="indBlinkBox" min="100" max="1000" value="400"/></div><div class="cfg-live"><span id="indBlinkN">400</span> ms</div></div>
        </div>
        <div class="row">
          <button type="button" id="btnIndCfg" class="accent">Apply</button>
          <button type="button" id="btnIndReload">Reload from board</button>
          <span class="save-line" id="indSaveLine"></span>
        </div>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-train">
    <div class="train-grid">
      <section class="panel">
        <h2>Train — CSI capture</h2>
        <p class="tab-sub">Capture CSI bursts for Teachable Machine, then upload the quantized model.</p>
        <div id="trainBanner" class="train-banner">Detection is armed — Start preview will disarm it so Train can use the CSI camera.</div>
        <div class="row">
          <button type="button" id="btnTrainPrevOn" class="ok">Start preview</button>
          <button type="button" id="btnTrainPrevOff" class="bad">Stop preview</button>
          <button type="button" id="btnTrainBurst" class="accent">Record burst</button>
          <button type="button" id="btnTrainBurstStop" class="bad">Stop burst</button>
          <button type="button" id="btnTrainOne">Capture 1 frame</button>
        </div>
        <div class="row">
          <label class="cap">Class
            <select id="trainClass" style="background:#12171c;color:var(--ink);border:1px solid var(--line);padding:.35rem">
              <option value="frwrd" selected>frwrd (correct)</option>
              <option value="rvrs">rvrs (wrong-way)</option>
              <option value="Contrl">Contrl (empty/control)</option>
            </select>
          </label>
        </div>
        <div class="cfg-grid">
          <div class="cfg-card"><div class="cfg-name">Duration</div><p class="cfg-desc">Burst length in seconds. Range 5–120 s.</p><div class="cfg-row"><input type="range" id="trainDur" min="5" max="120" value="30"/><input class="cfg-num" type="number" id="trainDurBox" min="5" max="120" value="30"/></div><div class="cfg-live"><span id="trainDurN">30</span> s</div></div>
          <div class="cfg-card"><div class="cfg-name">Rate</div><p class="cfg-desc">Capture frames per second during a burst. Range 1–5 fps.</p><div class="cfg-row"><input type="range" id="trainFps" min="1" max="5" step="0.5" value="2"/><input class="cfg-num" type="number" id="trainFpsBox" min="1" max="5" step="0.5" value="2"/></div><div class="cfg-live"><span id="trainFpsN">2</span> fps</div></div>
          <div class="cfg-card"><div class="cfg-name">JPEG quality</div><p class="cfg-desc">Saved image quality. Range 60–95.</p><div class="cfg-row"><input type="range" id="trainJpeg" min="60" max="95" value="85"/><input class="cfg-num" type="number" id="trainJpegBox" min="60" max="95" value="85"/></div><div class="cfg-live"><span id="trainJpegN">85</span></div></div>
        </div>
        <div class="row">
          <button type="button" id="btnTrainCfg" class="accent">Apply</button>
          <span class="hint" id="trainEst">Est. ~60 images / burst</span>
          <span class="hint" id="trainBurstStatus">Burst idle</span>
        </div>
        <div class="counts" id="trainCounts">
          <span>frwrd: 0</span><span>rvrs: 0</span><span>Contrl: 0</span>
        </div>
        <div class="row" id="trainClassDownloads">
          <a href="/api/train/dataset/frwrd.zip" download="frwrd.zip"><button type="button">Download frwrd</button></a>
          <a href="/api/train/dataset/rvrs.zip" download="rvrs.zip"><button type="button">Download rvrs</button></a>
          <a href="/api/train/dataset/Contrl.zip" download="Contrl.zip"><button type="button">Download Contrl</button></a>
          <a href="/api/train/dataset.zip" download="train_dataset.zip"><button type="button" class="accent">Download all classes</button></a>
        </div>
        <div class="row">
          <button type="button" id="btnTrainClearClass">Clear class</button>
          <button type="button" id="btnTrainClearAll" class="bad">Clear all images</button>
        </div>
        <img id="trainPreviewImg" class="preview" alt="train CSI preview" src=""/>
        <h2 style="margin-top:1rem">Upload model to Pi</h2>
        <p class="hint">After training on the laptop, export Teachable Machine <b>Tensorflow Lite → Quantized</b>, then send that zip here. Installs <code>model.tflite</code> + <code>labels.txt</code>, backs up the previous model, and disarms detection so the next Arm reloads.</p>
        <div class="row">
          <input type="file" id="trainModelFile" accept=".zip,application/zip"/>
          <button type="button" id="btnTrainUpload" class="ok">Upload model to Pi</button>
        </div>
        <p class="upload-status" id="trainUploadStatus"></p>
        <p class="hint" id="trainModelStatus">Model: —</p>
      </section>
      <section class="panel">
        <h2>Instructions</h2>
        <div class="instructions">
          <h3>A. Capture on the Pi (this tab)</h3>
          <ol>
            <li>Disarm Detection (or press <b>Start preview</b> — it will disarm automatically). Only one feature can own the CSI camera.</li>
            <li>Aim the car like a real drive. Live preview shows the vehicle camera angle.</li>
            <li>Set <b>Class</b> to <code>frwrd</code> (correct arrow), <code>rvrs</code> (wrong-way), or <code>Contrl</code> (empty / no arrow).</li>
            <li>Adjust <b>Duration</b>, <b>Rate (fps)</b>, and <b>JPEG quality</b>, then <b>Apply burst cfg</b>.</li>
            <li>Press <b>Record burst</b>. During the burst, slightly vary distance and angle. Use <b>Stop burst</b> to end early, or <b>Capture 1 frame</b> for extras.</li>
            <li>Repeat for all three classes. Check the counts, then use <b>Download frwrd / rvrs / Contrl</b> (or <b>Download all classes</b>) to get the images onto the laptop.</li>
          </ol>
          <h3>B. Upload + train in Teachable Machine (laptop)</h3>
          <ol>
            <li>On the laptop open <a href="https://teachablemachine.withgoogle.com/train/image" target="_blank" rel="noopener">teachablemachine.withgoogle.com/train/image</a> (Image project).</li>
            <li>Create <b>exactly</b> three classes named <code>frwrd</code>, <code>rvrs</code>, and <code>Contrl</code> (spelling matters).</li>
            <li>Unzip each class download (or the all-classes zip). For each TM class: <b>Upload</b> → choose that folder. Do <b>not</b> use the laptop webcam.</li>
            <li>Click <b>Train Model</b>. Optionally check Preview with a few held-out looks.</li>
            <li>Export Model → <b>Tensorflow Lite</b> → <b>Quantized</b> → Download the zip.</li>
          </ol>
          <h3>C. Deploy back to the Pi</h3>
          <ol>
            <li>On this tab: choose the TM zip → <b>Upload model to Pi</b>.</li>
            <li>The Pi backs up the previous model under <code>models/teachable/archives/upload_…/</code> and installs the new files.</li>
            <li>Go to the <b>Detection</b> tab → <b>Arm detection</b>. Confirm predictions. Wrong-way should drive the auto-pullover path as before.</li>
            <li>If you rename classes, update label mapping in <code>detection_worker.py</code> (<code>normalize_status</code>). Unknown labels fall through to <code>none</code> (warned below after upload).</li>
          </ol>
        </div>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-drive">
    <div class="grid">
      <section class="panel full">
        <h2>Virtual joystick</h2>
        <p class="tab-sub">Pi control, throttle caps, and joystick pulse length.</p>
        <div class="row">
          <button type="button" id="btnPiOn" class="ok">Pi control ON</button>
          <button type="button" id="btnPiOff" class="bad">Pi control OFF</button>
        </div>
        <div class="cfg-grid">
          <div class="cfg-card"><div class="cfg-name">Forward cap</div><p class="cfg-desc">Maximum forward throttle pulse as a percent of RC range. Range 0–100%.</p><div class="cfg-row"><input type="range" id="capFwd" min="0" max="100" value="25"/><input class="cfg-num" type="number" id="capFwdBox" min="0" max="100" value="25"/></div><div class="cfg-live"><span id="capFwdN">25</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Reverse cap</div><p class="cfg-desc">Maximum reverse throttle pulse as a percent of RC range. Range 0–100%.</p><div class="cfg-row"><input type="range" id="capRev" min="0" max="100" value="25"/><input class="cfg-num" type="number" id="capRevBox" min="0" max="100" value="25"/></div><div class="cfg-live"><span id="capRevN">25</span> %</div></div>
          <div class="cfg-card"><div class="cfg-name">Pulse duration</div><p class="cfg-desc">Length of each joystick DRIVE pulse. Range 80–800 ms.</p><div class="cfg-row"><input type="range" id="joyMs" min="80" max="800" step="20" value="280"/><input class="cfg-num" type="number" id="joyMsBox" min="80" max="800" value="280"/></div><div class="cfg-live"><span id="joyMsN">280</span> ms</div></div>
        </div>
        <div class="row">
          <button type="button" id="btnApplyCaps" class="accent">Apply caps</button>
          <button type="button" id="btnApplyJoyMs">Apply pulse ms</button>
        </div>
        <div id="stickWrap"><div id="stickBase"></div><div id="stickKnob"></div></div>
        <div class="joyread" id="joyRead">steer 0 · thr 0 · idle</div>
        <p class="hint">Engage Pi control first. Stick sends capped DRIVE pulses (AUTO). Release stick to coast to stop.</p>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-timing">
    <div class="grid">
      <section class="panel full">
        <h2>Stopwatch</h2>
        <p class="tab-sub">Trigger a manoeuvre, then stop the watch when the car looks finished. The clock starts when the RP2040 confirms the command.</p>
        <div class="timing-watch" id="timingWatch">00:00.000</div>
        <p class="timing-meta" id="timingMeta">Idle</p>
        <div class="timing-readouts">
          <div class="stat"><span class="k">Visual</span><span class="v" id="timingVisual">—</span></div>
          <div class="stat"><span class="k">Board</span><span class="v" id="timingBoard">—</span></div>
          <div class="stat"><span class="k">Expected</span><span class="v" id="timingExpected">—</span></div>
          <div class="stat"><span class="k">Laps</span><span class="v" id="timingLaps">—</span></div>
        </div>
        <p class="hint">Keep the path clear. For the first runs, lift the wheels or leave room for the car to stop.</p>
        <div class="row">
          <button type="button" id="btnTimePullL" class="accent">PULLOVER LEFT</button>
          <button type="button" id="btnTimePullR" class="accent">PULLOVER RIGHT</button>
          <button type="button" id="btnTimeTimedL" class="accent">TIMED LEFT</button>
          <button type="button" id="btnTimeTimedR" class="accent">TIMED RIGHT</button>
          <button type="button" id="btnTimeGrad" class="accent">GRAD STOP</button>
          <button type="button" id="btnTimeAbort" class="bad">ABORT</button>
        </div>
        <div class="row">
          <button type="button" id="btnTimeStop" class="ok">Stop watch</button>
          <button type="button" id="btnTimeLap">Lap</button>
          <button type="button" id="btnTimeReset">Reset</button>
          <button type="button" id="btnTimeFree">Start free stopwatch</button>
          <button type="button" id="btnTimeDetWatch">Arm detection watch</button>
        </div>
      </section>
      <section class="panel full">
        <h2>Trials</h2>
        <p class="tab-sub">Each stopped watch is saved on the Pi. Board time fills in when the manoeuvre reports DONE or ERR.</p>
        <div class="row">
          <label>Filter
            <select id="timingFilter">
              <option value="all">All</option>
              <option value="PULLOVER">Pullover</option>
              <option value="TIMEDPULL">Timed pull</option>
              <option value="GRADSTOP">Grad stop</option>
              <option value="FREE">Free stopwatch</option>
            </select>
          </label>
          <a href="/api/timing/runs.csv" download="timing_runs.csv"><button type="button">Download CSV</button></a>
          <button type="button" id="btnTimeClear" class="bad">Clear trials</button>
        </div>
        <div class="timing-summary" id="timingSummary"></div>
        <div class="timing-table-wrap">
          <table class="timing-table">
            <thead>
              <tr>
                <th>When</th><th>Run</th><th>Visual</th><th>Board</th><th>Gap</th><th>Expected</th><th>Result</th><th>Verdict</th><th>Note</th><th></th>
              </tr>
            </thead>
            <tbody id="timingRows"></tbody>
          </table>
        </div>
      </section>
    </div>
  </div>

  <div class="tab-panel" id="tab-log">
    <section class="panel">
      <h2>Event log</h2>
      <p class="tab-sub">Newest first. BLIND and other ERR lines use the error colour.</p>
      <div class="log-tools">
        <button type="button" class="log-filter active" data-filter="all">All</button>
        <button type="button" class="log-filter" data-filter="err">Errors</button>
        <button type="button" class="log-filter" data-filter="manoeuvre">Manoeuvre</button>
        <button type="button" class="log-filter" data-filter="settings">Settings</button>
        <button type="button" id="btnLogClear">Clear</button>
      </div>
      <pre id="log"></pre>
    </section>
  </div>
</div>

<script>
const state = { pi: false, steer: 0, thr: 0, dragging: false, driveTimer: null };

function $(id) { return document.getElementById(id); }
function setErr(msg) { $("err").textContent = msg || ""; }

function showTab(name) {
  document.querySelectorAll(".tabs .tab").forEach(b => {
    b.classList.toggle("active", b.dataset.tab === name);
  });
  document.querySelectorAll(".tab-panel").forEach(p => {
    p.classList.toggle("active", p.id === "tab-" + name);
  });
  try { localStorage.setItem("rcTab", name); } catch (e) {}
  if (name === "plots" && typeof plotEnsure === "function") plotEnsure();
}
document.querySelectorAll(".tabs .tab").forEach(btn => {
  btn.onclick = () => showTab(btn.dataset.tab);
});
try {
  let saved = localStorage.getItem("rcTab");
  if (saved === "overview") saved = "sonar";
  if (saved && $("tab-" + saved)) showTab(saved);
} catch (e) {}

function fmtCm(cm) {
  if (cm === null || cm === undefined || cm < 0) return "—";
  return cm + " cm";
}
function setMeter(id, cm) {
  const el = $(id);
  el.textContent = fmtCm(cm);
  const live = typeof cm === "number" && cm > 0;
  el.classList.toggle("live", live);
  el.classList.toggle("dead", !live);
}

const appliedVals = {};
let logFilter = "all";
let lastLog = [];

function boxId(id) { return id + "Box"; }

function setCardValue(id, nid, val) {
  if (val === undefined || val === null || !$(id)) return;
  const skip = document.activeElement && document.activeElement.id;
  if (skip === id || skip === boxId(id)) return;
  $(id).value = val;
  if ($(boxId(id))) $(boxId(id)).value = val;
  if (nid && $(nid)) $(nid).textContent = val;
  appliedVals[id] = String(val);
  markCardDirty(id);
}

function markCardDirty(id) {
  const el = $(id);
  if (!el) return;
  const card = el.closest(".cfg-card");
  if (!card) return;
  const applied = appliedVals[id];
  card.classList.toggle("dirty", applied !== undefined && String(el.value) !== String(applied));
}

function bindCard(id, nid, fmt) {
  const sl = $(id);
  if (!sl) return;
  const box = $(boxId(id));
  const apply = (src) => {
    let v = src.value;
    sl.value = v;
    if (box) box.value = v;
    if (nid && $(nid)) $(nid).textContent = fmt ? fmt(v) : v;
    markCardDirty(id);
  };
  sl.oninput = () => apply(sl);
  if (box) box.oninput = () => apply(box);
}

function bindAllCards() {
  const ids = [
    ["ssBlind","ssBlindN"],["ssHold","ssHoldN"],["ssSpike","ssSpikeN"],
    ["ssSlowCm","ssSlowCmN"],["ssSlowPct","ssSlowPctN"],["ssPing","ssPingN"],
    ["poSide","poSideN"],["poBand","poBandN"],["poFront","poFrontN"],
    ["poCreep","poCreepN"],["poSteer","poSteerN"],["poStable","poStableN"],
    ["poTimeout","poTimeoutN"],["poBlind","poBlindN"],["poHold","poHoldN"],
    ["poSpike","poSpikeN"],["poSlowCm","poSlowCmN"],["poSlowPct","poSlowPctN"],
    ["poPing","poPingN"],
    ["tpInterrupt","tpInterruptN"],["tpCreepPct","tpCreepPctN"],["tpCreepMs","tpCreepMsN"],
    ["tpSteer","tpSteerN"],["tpTurnThr","tpTurnThrN"],["tpTurnMs","tpTurnMsN"],
    ["tpStraightThr","tpStraightThrN"],["tpStraightMs","tpStraightMsN"],
    ["tpBlind","tpBlindN"],["tpHold","tpHoldN"],["tpSpike","tpSpikeN"],
    ["tpSlowCm","tpSlowCmN"],["tpSlowPct","tpSlowPctN"],["tpPing","tpPingN"],
    ["gsDur","gsDurN"],["detGradMs","detGradMsN"],["detStreak","detStreakN"],
    ["detCool","detCoolN"],["detEvery","detEveryN"],["detJpeg","detJpegN"],
    ["indHold","indHoldN"],["indStopped","indStoppedN"],["indBlink","indBlinkN"],
    ["trainDur","trainDurN"],["trainFps","trainFpsN"],["trainJpeg","trainJpegN"],
    ["capFwd","capFwdN"],["capRev","capRevN"],["joyMs","joyMsN"],
  ];
  ids.forEach(([id, nid]) => bindCard(id, nid));
  bindCard("detConf", "detConfN", (v) => (Number(v)/100).toFixed(2));
}

function safetyPayload(prefix) {
  return {
    blind_ms: +$(prefix + "Blind").value,
    hold_ms: +$(prefix + "Hold").value,
    spike_cm: +$(prefix + "Spike").value,
    slow_cm: +$(prefix + "SlowCm").value,
    slow_pct: +$(prefix + "SlowPct").value,
    ping_gap_ms: +$(prefix + "Ping").value,
  };
}

function syncSafety(sf) {
  if (!sf) return;
  const groups = [
    ["ss", {blind:"Blind", hold:"Hold", spike:"Spike", slowCm:"SlowCm", slowPct:"SlowPct", ping:"Ping"}],
    ["po", {blind:"Blind", hold:"Hold", spike:"Spike", slowCm:"SlowCm", slowPct:"SlowPct", ping:"Ping"}],
    ["tp", {blind:"Blind", hold:"Hold", spike:"Spike", slowCm:"SlowCm", slowPct:"SlowPct", ping:"Ping"}],
  ];
  const map = [
    ["Blind", "blind_ms"], ["Hold", "hold_ms"], ["Spike", "spike_cm"],
    ["SlowCm", "slow_cm"], ["SlowPct", "slow_pct"], ["Ping", "ping_gap_ms"],
  ];
  groups.forEach(([prefix]) => {
    map.forEach(([suf, key]) => setCardValue(prefix + suf, prefix + suf + "N", sf[key]));
  });
}

function renderLog(lines) {
  lastLog = lines || [];
  const el = $("log");
  if (!el) return;
  const filtered = lastLog.filter(line => {
    const u = String(line).toUpperCase();
    if (logFilter === "err") return u.includes("ERR") || u.includes("BLIND") || u.includes("WARN");
    if (logFilter === "manoeuvre") return /PULLOVER|TIMEDPULL|GRADSTOP|DONE,/.test(u);
    if (logFilter === "settings") return /CFG|SET|SAFETY|SETTINGS/.test(u);
    return true;
  });
  el.innerHTML = filtered.map(line => {
    const u = String(line).toUpperCase();
    const cls = (u.includes("ERR") || u.includes("BLIND")) ? "errline" : "";
    return `<div class="${cls}">${String(line).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}</div>`;
  }).join("");
}

function syncPullSliders(p) {
  if (!p) return;
  const map = [
    ["poSide", "poSideN", "side"],
    ["poBand", "poBandN", "band"],
    ["poFront", "poFrontN", "front"],
    ["poCreep", "poCreepN", "creep"],
    ["poSteer", "poSteerN", "steer"],
    ["poStable", "poStableN", "stable"],
    ["poTimeout", "poTimeoutN", "timeout"],
  ];
  for (const [id, nid, key] of map) {
    setCardValue(id, nid, p[key]);
  }
}

function render(s) {
  setMeter("v-front", s.front);
  setMeter("v-left", s.left);
  setMeter("v-right", s.right);
  const p = s.pullover || {};
  const kv = [
    ["mode", s.mode],
    ["armed", s.armed ? "1" : "0"],
    ["rcOK", s.rc_ok ? "1" : "0"],
    ["steer in/out", `${s.steer_in}/${s.steer_out}`],
    ["thr in/out", `${s.thr_in}/${s.thr_out}`],
    ["caps F/R", `${s.forward_cap}% / ${s.reverse_cap}%`],
    ["pull side/band", `${p.side ?? "?"} / ±${p.band ?? "?"} cm`],
    ["pull front/creep", `${p.front ?? "?"} cm / ${p.creep ?? "?"}%`],
    ["pull stable/to", `${p.stable ?? "?"} / ${p.timeout ?? "?"} ms`],
    ["joy pulse", (s.joystick_ms ?? "?") + " ms"],
    ["drive", s.drive_active ? "1" : "0"],
    ["sonar", s.sonar_active ? "ON" : "OFF"],
    ["uart ready", s.uart_ready ? "1" : "0"],
    ["detect", s.detection_armed ? "ARMED" : "off"],
    ["pred", `${s.pred_label || "—"} ${(s.pred_conf||0).toFixed?.(2) ?? s.pred_conf} [${s.pred_status||"—"}]`],
    ["wrong streak", `${s.wrong_streak ?? 0} / ${(s.detection_cfg||{}).wrong_streak_n ?? "?"}`],
    ["cool left", (s.cooldown_remaining_ms ?? 0) + " ms"],
    ["indicators", `${(s.indicator||{}).mode || "OFF"} (${(s.indicator||{}).source || "?"})`],
    ["pi control", s.pi_control ? "ON" : "OFF"],
    ["uptime", s.uptime_ms + " ms"],
  ];
  $("statusKv").innerHTML = kv.map(([k,v]) =>
    `<div class="stat"><span class="k">${k}</span><span class="v">${v}</span></div>`
  ).join("");
  if ($("uartReady")) {
    $("uartReady").textContent = s.uart_ready ? "UART ready" : "UART down";
  }
  syncPullSliders(p);
  syncSafety(s.sonar_safety);
  syncTimedPull(s.timed_pull);
  syncGradStop(s.gradual_stop, s.detection_cfg);
  syncDetCfg(s.detection_cfg);
  syncIndicator(s.indicator);
  const img = $("detPreviewImg");
  if (s.detection_armed && s.preview_enable) {
    if (!img.dataset.live) {
      img.dataset.live = "1";
      img.src = "/api/detection/mjpeg?t=" + Date.now();
    }
  } else {
    img.dataset.live = "";
    img.removeAttribute("src");
  }
  const timg = $("trainPreviewImg");
  if (s.train_preview) {
    if (!timg.dataset.live) {
      timg.dataset.live = "1";
      timg.src = "/api/train/mjpeg?t=" + Date.now();
    }
  } else {
    timg.dataset.live = "";
    timg.removeAttribute("src");
  }
  const banner = $("trainBanner");
  if (banner) banner.classList.toggle("show", !!s.detection_armed && !s.train_preview);
  syncTrainCfg(s.train_cfg);
  const counts = s.train_counts || {};
  $("trainCounts").innerHTML = ["frwrd","rvrs","Contrl"].map(c =>
    `<span>${c}: ${counts[c] ?? 0}</span>`
  ).join("");
  if (s.train_est_images !== undefined) {
    $("trainEst").textContent = `Est. ~${s.train_est_images} images / burst`;
  }
  if (s.train_burst) {
    const rem = ((s.train_burst_remaining_ms || 0) / 1000).toFixed(1);
    $("trainBurstStatus").textContent =
      `Recording ${s.train_burst_class || "?"} — ${s.train_burst_saved || 0} saved — ${rem}s left`;
  } else {
    $("trainBurstStatus").textContent = "Burst idle";
  }
  const ms = s.train_model || {};
  const labs = (ms.labels || []).join(", ") || "—";
  let mtxt = `Model: ${ms.model_present ? "present" : "missing"} · labels: ${labs}`;
  if (ms.unknown_labels && ms.unknown_labels.length) {
    mtxt += ` · WARN unknown: ${ms.unknown_labels.join(", ")}`;
  }
  $("trainModelStatus").textContent = mtxt;
  if (typeof s.joystick_ms === "number") {
    setCardValue("joyMs", "joyMsN", s.joystick_ms);
  }
  if (typeof s.forward_cap === "number") setCardValue("capFwd", "capFwdN", s.forward_cap);
  if (typeof s.reverse_cap === "number") setCardValue("capRev", "capRevN", s.reverse_cap);
  if (s.log) renderLog(s.log);
  if (s.error) setErr(s.error); else if (!s.error) { /* keep last until cleared */ }
  if (s.detection_error) setErr(s.detection_error);
  if (s.train_error) setErr(s.train_error);
  state.pi = !!s.pi_control;
  if (typeof plotOnSnapshot === "function") plotOnSnapshot(s);
  if (s.timing) renderTiming(s);
}

function timingFmt(ms) {
  if (ms === null || ms === undefined || ms === "") return "—";
  const n = Math.max(0, Math.round(Number(ms)));
  const m = Math.floor(n / 60000);
  const s = Math.floor((n % 60000) / 1000);
  const f = n % 1000;
  return String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0") + "." + String(f).padStart(3, "0");
}

let timingLive = null;
let timingTrialsSig = "";

function paintTimingWatch() {
  if (!timingLive || !$("timingWatch")) return;
  const extra = timingLive.state === "running" ? (performance.now() - timingLive.at) : 0;
  const visual = timingLive.state === "running" ? (timingLive.visual || 0) + extra : timingLive.visual;
  $("timingWatch").textContent = timingFmt(visual || 0);
  if (timingLive.state === "running") requestAnimationFrame(paintTimingWatch);
}

function renderTiming(s) {
  const t = s.timing || {};
  const state = t.state || "idle";
  timingLive = {
    at: performance.now(),
    state,
    visual: t.visual_ms,
    board: t.board_ms,
  };
  if ($("timingWatch")) $("timingWatch").textContent = timingFmt(t.visual_ms || 0);
  if (state === "running") requestAnimationFrame(paintTimingWatch);
  const side = t.side ? " " + t.side : "";
  const watch = t.detection_watch ? " · detection watch armed" : "";
  const err = t.error ? " · " + t.error : "";
  if ($("timingMeta")) {
    $("timingMeta").textContent = (t.manoeuvre ? t.manoeuvre + side + " · " : "") + state + watch + err;
  }
  if ($("timingVisual")) $("timingVisual").textContent = timingFmt(t.visual_ms);
  if ($("timingBoard")) $("timingBoard").textContent = t.board_frozen || state === "running" || state === "stopped" ? timingFmt(t.board_ms) : "—";
  if ($("timingExpected")) $("timingExpected").textContent = t.expected_ms == null ? "—" : (t.expected_ms + " ms");
  if ($("timingLaps")) $("timingLaps").textContent = (t.laps && t.laps.length) ? t.laps.map(timingFmt).join(", ") : "—";

  const modeBusy = ["PULLOVER", "GRADSTOP", "TIMEDPULL"].includes(s.mode);
  const watchBusy = state === "waiting" || state === "running" || (state === "stopped" && t.source !== "free" && !t.board_frozen);
  const triggerBusy = modeBusy || watchBusy;
  ["btnTimePullL", "btnTimePullR", "btnTimeTimedL", "btnTimeTimedR", "btnTimeGrad", "btnTimeFree"].forEach(id => {
    if ($(id)) $(id).disabled = triggerBusy;
  });
  if ($("btnTimeStop")) $("btnTimeStop").disabled = state !== "running";
  if ($("btnTimeLap")) $("btnTimeLap").disabled = state !== "running";
  if ($("btnTimeReset")) $("btnTimeReset").disabled = state === "waiting" || state === "running";
  if ($("btnTimeDetWatch")) {
    $("btnTimeDetWatch").disabled = state === "waiting" || state === "running";
    $("btnTimeDetWatch").textContent = t.detection_watch ? "Cancel detection watch" : "Arm detection watch";
  }

  const filter = $("timingFilter") ? $("timingFilter").value : "all";
  const trials = (t.trials || []).filter(row => filter === "all" || row.manoeuvre === filter);
  const visuals = trials.map(row => row.visual_ms).filter(v => typeof v === "number").sort((a, b) => a - b);
  let median = "—";
  if (visuals.length) {
    const mid = Math.floor(visuals.length / 2);
    median = visuals.length % 2 ? visuals[mid] : Math.round((visuals[mid - 1] + visuals[mid]) / 2);
  }
  if ($("timingSummary")) {
    $("timingSummary").innerHTML = [
      ["Count", trials.length],
      ["Min", visuals.length ? timingFmt(visuals[0]) : "—"],
      ["Median", median === "—" ? "—" : timingFmt(median)],
      ["Max", visuals.length ? timingFmt(visuals[visuals.length - 1]) : "—"],
    ].map(([k, v]) => `<div class="stat"><span class="k">${k}</span><span class="v">${v}</span></div>`).join("");
  }
  const sig = JSON.stringify(trials.map(row => [row.id, row.board_ms, row.result, row.verdict, row.note, row.gap_ms]));
  const editing = document.activeElement && $("timingRows") && $("timingRows").contains(document.activeElement);
  if ($("timingRows") && (!editing || sig !== timingTrialsSig)) {
    if (!editing) {
      timingTrialsSig = sig;
      $("timingRows").innerHTML = trials.slice().reverse().map(row => {
        const run = [row.manoeuvre, row.side, row.source].filter(Boolean).join(" ");
        const note = String(row.note || "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;"}[c]));
        return `<tr data-id="${row.id}">
          <td>${row.saved_at || ""}</td>
          <td>${run}</td>
          <td>${timingFmt(row.visual_ms)}</td>
          <td>${timingFmt(row.board_ms)}</td>
          <td>${row.gap_ms == null ? "—" : row.gap_ms}</td>
          <td>${row.expected_ms == null ? "—" : row.expected_ms}</td>
          <td>${row.result || ""}</td>
          <td>
            <button type="button" data-verdict="pass">Pass</button>
            <button type="button" data-verdict="fail">Fail</button>
            <span>${row.verdict || ""}</span>
          </td>
          <td><input type="text" maxlength="240" value="${note}" data-note="1"/></td>
          <td><button type="button" data-del="1">Delete</button></td>
        </tr>`;
      }).join("");
    }
  }
}

function syncTrainCfg(c) {
  if (!c) return;
  const skip = document.activeElement && document.activeElement.id;
  if (skip !== "trainClass" && c.class_name) $("trainClass").value = c.class_name;
  if (c.duration_s !== undefined) setCardValue("trainDur", "trainDurN", c.duration_s);
  if (c.fps !== undefined) setCardValue("trainFps", "trainFpsN", c.fps);
  if (c.jpeg_quality !== undefined) setCardValue("trainJpeg", "trainJpegN", c.jpeg_quality);
}

function syncDetCfg(c) {
  if (!c) return;
  const skip = document.activeElement && document.activeElement.id;
  setCardValue("detStreak", "detStreakN", c.wrong_streak_n);
  if (c.confidence_min !== undefined) {
    const pct = Math.round(c.confidence_min * 100);
    setCardValue("detConf", "detConfN", pct);
    if ($("detConfN") && document.activeElement && document.activeElement.id !== "detConf" && document.activeElement.id !== "detConfBox") {
      $("detConfN").textContent = Number(c.confidence_min).toFixed(2);
    }
  }
  setCardValue("detCool", "detCoolN", c.cooldown_ms);
  setCardValue("detEvery", "detEveryN", c.process_every_n);
  setCardValue("detJpeg", "detJpegN", c.jpeg_quality);
  setCardValue("detGradMs", "detGradMsN", c.gradual_stop_ms);
  if (c.emergency_mode && skip !== "detEmergGrad" && skip !== "detEmergPull" && skip !== "detEmergTimed") {
    const em = c.emergency_mode;
    $("detEmergGrad").checked = em === "GRADUAL_STOP";
    $("detEmergPull").checked = em === "PULLOVER";
    if ($("detEmergTimed")) $("detEmergTimed").checked = em === "TIMED_PULL";
  }
  if (c.emergency_indicators && !String(skip || "").startsWith("detInd")) {
    const ei = c.emergency_indicators;
    const map = {HAZARD:"detIndHazard", SIDE:"detIndSide", OFF:"detIndOff", KEEP:"detIndKeep"};
    Object.keys(map).forEach(k => {
      const el = $(map[k]);
      if (el) el.checked = (ei === k);
    });
  }
  if (skip !== "detSide" && c.pullover_side) $("detSide").value = c.pullover_side;
  if (skip !== "detAuto") $("detAuto").checked = !!c.auto_pullover_enable;
  if (skip !== "detPreview") $("detPreview").checked = !!c.preview_enable;
  if (skip !== "detNoneReset") $("detNoneReset").checked = !!c.none_resets_streak;
  if (skip !== "detCorrectReset") $("detCorrectReset").checked = !!c.correct_resets_streak;
  if (skip !== "detDisarmAfter") $("detDisarmAfter").checked = !!c.disarm_after_pullover;
  syncEmergModeUi();
}

function getEmergMode() {
  const checked = document.querySelector('input[name="detEmergMode"]:checked');
  return checked ? checked.value : "GRADUAL_STOP";
}

function getEmergInd() {
  const checked = document.querySelector('input[name="detEmergInd"]:checked');
  return checked ? checked.value : "HAZARD";
}

function syncEmergModeUi() {
  const mode = getEmergMode();
  const grad = mode === "GRADUAL_STOP";
  const sideWrap = $("detSideWrap");
  const gradWrap = $("detGradWrap");
  if (sideWrap) sideWrap.style.display = grad ? "none" : "";
  if (gradWrap) gradWrap.style.display = grad ? "" : "none";
  const name = grad ? "Gradual stop" : (mode === "TIMED_PULL" ? "Timed pull" : "Pullover");
  $("btnEmergTest").textContent = name + " (test)";
  $("btnEmergAbort").textContent = name + " abort";
}

function syncTimedPull(tp) {
  if (!tp) return;
  const skip = document.activeElement && document.activeElement.id;
  if (skip !== "tpSonar" && tp.sonar_interrupt !== undefined) {
    $("tpSonar").checked = !!tp.sonar_interrupt;
  }
  setCardValue("tpInterrupt", "tpInterruptN", tp.interrupt_cm);
  setCardValue("tpCreepPct", "tpCreepPctN", tp.creep_pct);
  setCardValue("tpCreepMs", "tpCreepMsN", tp.creep_ms);
  setCardValue("tpSteer", "tpSteerN", tp.steer_pct);
  setCardValue("tpTurnThr", "tpTurnThrN", tp.turn_thr_pct);
  setCardValue("tpTurnMs", "tpTurnMsN", tp.turn_ms);
  setCardValue("tpStraightThr", "tpStraightThrN", tp.straight_thr_pct);
  setCardValue("tpStraightMs", "tpStraightMsN", tp.straight_ms);
}

function syncGradStop(gs, det) {
  const skip = document.activeElement && document.activeElement.id;
  let ms = gs && gs.duration_ms;
  if (ms === undefined && det) ms = det.gradual_stop_ms;
  if (ms === undefined) return;
  setCardValue("gsDur", "gsDurN", ms);
}

function syncIndicator(ind) {
  if (!ind) return;
  const skip = document.activeElement && document.activeElement.id;
  if ($("indState")) $("indState").textContent = ind.mode || "OFF";
  if ($("indSource")) $("indSource").textContent = ind.source || "AUTO";
  if (skip !== "indAuto" && ind.auto !== undefined) $("indAuto").checked = !!ind.auto;
  setCardValue("indHold", "indHoldN", ind.hold);
  setCardValue("indStopped", "indStoppedN", ind.stopped_hold);
  setCardValue("indBlink", "indBlinkN", ind.blink);
}

async function api(path, opts={}) {
  const r = await fetch(path, {
    method: opts.method || "GET",
    headers: opts.body ? {"Content-Type": "application/json"} : undefined,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || data.message || r.statusText);
  render(data);
  return data;
}

async function post(path, body) {
  try {
    setErr("");
    return await api(path, { method: "POST", body: body || {} });
  } catch (e) {
    setErr(e.message);
    throw e;
  }
}

$("btnSonarOn").onclick = () => post("/api/sonar/on");
$("btnSonarOff").onclick = () => post("/api/sonar/off");
const pullL = () => post("/api/pullover/left");
const pullR = () => post("/api/pullover/right");
const pullAbort = () => post("/api/pullover/abort");
$("btnPullL").onclick = pullL;
$("btnPullR").onclick = pullR;
$("btnPullAbort").onclick = async () => {
  try {
    const s = await api("/api/state");
    if (s.mode === "TIMEDPULL") return post("/api/timedpull/abort");
    if (s.mode === "GRADSTOP") return post("/api/gradstop/abort");
    return post("/api/pullover/abort");
  } catch (e) {
    setErr(e.message);
  }
};
$("btnPullL2").onclick = pullL;
$("btnPullR2").onclick = pullR;
$("btnPullAbort2").onclick = pullAbort;
if ($("btnTimedLq")) $("btnTimedLq").onclick = () => post("/api/timedpull/left");
if ($("btnTimedRq")) $("btnTimedRq").onclick = () => post("/api/timedpull/right");
if ($("btnGradRunQ")) $("btnGradRunQ").onclick = () => post("/api/gradstop");
if ($("btnTimePullL")) $("btnTimePullL").onclick = () => post("/api/timing/start", { manoeuvre: "PULLOVER", side: "LEFT" });
if ($("btnTimePullR")) $("btnTimePullR").onclick = () => post("/api/timing/start", { manoeuvre: "PULLOVER", side: "RIGHT" });
if ($("btnTimeTimedL")) $("btnTimeTimedL").onclick = () => post("/api/timing/start", { manoeuvre: "TIMEDPULL", side: "LEFT" });
if ($("btnTimeTimedR")) $("btnTimeTimedR").onclick = () => post("/api/timing/start", { manoeuvre: "TIMEDPULL", side: "RIGHT" });
if ($("btnTimeGrad")) $("btnTimeGrad").onclick = () => post("/api/timing/start", { manoeuvre: "GRADSTOP" });
if ($("btnTimeAbort")) $("btnTimeAbort").onclick = async () => {
  const s = await api("/api/state");
  if (s.mode === "TIMEDPULL") return post("/api/timedpull/abort");
  if (s.mode === "GRADSTOP") return post("/api/gradstop/abort");
  return post("/api/pullover/abort");
};
if ($("btnTimeStop")) $("btnTimeStop").onclick = () => post("/api/timing/stop");
if ($("btnTimeLap")) $("btnTimeLap").onclick = () => post("/api/timing/lap");
if ($("btnTimeReset")) $("btnTimeReset").onclick = () => post("/api/timing/reset");
if ($("btnTimeFree")) $("btnTimeFree").onclick = () => post("/api/timing/free");
if ($("btnTimeDetWatch")) $("btnTimeDetWatch").onclick = async () => {
  const s = await api("/api/state");
  const armed = !(s.timing && s.timing.detection_watch);
  return post("/api/timing/detection-watch", { armed });
};
if ($("btnTimeClear")) $("btnTimeClear").onclick = () => post("/api/timing/clear");
if ($("timingFilter")) $("timingFilter").onchange = async () => {
  const s = await api("/api/state");
  renderTiming(s);
};
if ($("timingRows")) $("timingRows").onclick = async (ev) => {
  const btn = ev.target.closest("button");
  const row = ev.target.closest("tr");
  if (!btn || !row) return;
  const id = Number(row.dataset.id);
  if (btn.dataset.del) return post("/api/timing/trial/delete", { id });
  if (btn.dataset.verdict) return post("/api/timing/trial", { id, verdict: btn.dataset.verdict });
};
if ($("timingRows")) $("timingRows").onchange = (ev) => {
  const input = ev.target.closest("input[data-note]");
  const row = ev.target.closest("tr");
  if (!input || !row) return;
  post("/api/timing/trial", { id: Number(row.dataset.id), note: input.value });
};
$("btnStop").onclick = () => post("/api/stop");
$("btnReset").onclick = () => post("/api/reset");
$("btnManual").onclick = () => post("/api/manual");
$("btnRefresh").onclick = () => post("/api/status");
$("btnPowerOff").onclick = async () => {
  if (!confirm("Shut down the Raspberry Pi now? You will need physical power/SSH access to bring it back.")) {
    return;
  }
  try {
    setErr("");
    await post("/api/poweroff");
    setErr("Pi shutting down…");
  } catch (e) {
    setErr(e.message);
  }
};
$("btnPiOn").onclick = () => post("/api/pi/on");
$("btnPiOff").onclick = () => post("/api/pi/off");
const detArm = () => post("/api/detection/arm");
const detDisarm = () => post("/api/detection/disarm");
$("btnDetArm").onclick = detArm;
$("btnDetDisarm").onclick = detDisarm;
$("btnDetArm2").onclick = detArm;
$("btnDetDisarm2").onclick = detDisarm;

function syncCapLabels() {
  if ($("capFwdN")) $("capFwdN").textContent = $("capFwd").value;
  if ($("capRevN")) $("capRevN").textContent = $("capRev").value;
}
$("btnApplyCaps").onclick = () => post("/api/caps", {
  forward: +$("capFwd").value,
  reverse: +$("capRev").value,
});

function bindPullLabel(id, nid) {
  if (!$(id)) return;
  $(id).oninput = () => { if ($(nid)) $(nid).textContent = $(id).value; };
}
bindAllCards();

$("btnApplyPullCfg").onclick = async () => {
  try {
    await post("/api/pullover/cfg", {
      side: +$("poSide").value,
      band: +$("poBand").value,
      front: +$("poFront").value,
      creep: +$("poCreep").value,
      steer: +$("poSteer").value,
      stable: +$("poStable").value,
      timeout: +$("poTimeout").value,
      ...safetyPayload("po"),
    });
    if ($("pullSaveLine")) $("pullSaveLine").textContent = "Saved";
  } catch (e) {
    if ($("pullSaveLine")) $("pullSaveLine").textContent = e.message;
  }
};
$("btnReloadPullCfg").onclick = () => post("/api/pullover/cfg/reload");
$("btnApplySonarSafety").onclick = async () => {
  try {
    await post("/api/sonar/safety", safetyPayload("ss"));
    if ($("sonarSaveLine")) $("sonarSaveLine").textContent = "Saved";
  } catch (e) {
    if ($("sonarSaveLine")) $("sonarSaveLine").textContent = e.message;
  }
};
$("btnReloadSonarSafety").onclick = () => post("/api/sonar/safety/reload");
$("btnApplyJoyMs").onclick = () => post("/api/joystick/ms", {
  duration_ms: +$("joyMs").value,
});

document.querySelectorAll('input[name="detEmergMode"]').forEach(r => {
  r.onchange = syncEmergModeUi;
});
syncEmergModeUi();

$("btnDetCfg").onclick = () => post("/api/detection/cfg", {
  wrong_streak_n: +$("detStreak").value,
  confidence_min: +$("detConf").value / 100,
  cooldown_ms: +$("detCool").value,
  process_every_n: +$("detEvery").value,
  jpeg_quality: +$("detJpeg").value,
  gradual_stop_ms: +$("detGradMs").value,
  emergency_mode: getEmergMode(),
  emergency_indicators: getEmergInd(),
  pullover_side: $("detSide").value,
  auto_pullover_enable: $("detAuto").checked,
  preview_enable: $("detPreview").checked,
  none_resets_streak: $("detNoneReset").checked,
  correct_resets_streak: $("detCorrectReset").checked,
  disarm_after_pullover: $("detDisarmAfter").checked,
});

$("btnIndLeft").onclick = () => post("/api/indicator/left");
$("btnIndRight").onclick = () => post("/api/indicator/right");
$("btnIndHazard").onclick = () => post("/api/indicator/hazard");
$("btnIndOff").onclick = () => post("/api/indicator/off");
$("indAuto").onchange = () => post("/api/indicator/cfg", { auto: $("indAuto").checked ? 1 : 0 });
$("btnIndCfg").onclick = () => post("/api/indicator/cfg", {
  hold: +$("indHold").value,
  stopped_hold: +$("indStopped").value,
  blink: +$("indBlink").value,
  auto: $("indAuto").checked ? 1 : 0,
});
$("btnIndReload").onclick = () => post("/api/indicator/cfg/reload");
$("btnEmergTest").onclick = () => {
  const mode = getEmergMode();
  const side = $("detSide").value === "LEFT" ? "left" : "right";
  if (mode === "PULLOVER") return post("/api/pullover/" + side);
  if (mode === "TIMED_PULL") return post("/api/timedpull/" + side);
  return post("/api/gradstop");
};
$("btnEmergAbort").onclick = () => {
  const mode = getEmergMode();
  if (mode === "PULLOVER") return post("/api/pullover/abort");
  if (mode === "TIMED_PULL") return post("/api/timedpull/abort");
  return post("/api/gradstop/abort");
};

$("btnTimedL").onclick = () => post("/api/timedpull/left");
$("btnTimedR").onclick = () => post("/api/timedpull/right");
$("btnTimedAbort").onclick = () => post("/api/timedpull/abort");
$("btnApplyTimedCfg").onclick = async () => {
  try {
    await post("/api/timedpull/cfg", {
      creep_pct: +$("tpCreepPct").value,
      creep_ms: +$("tpCreepMs").value,
      steer_pct: +$("tpSteer").value,
      turn_thr_pct: +$("tpTurnThr").value,
      turn_ms: +$("tpTurnMs").value,
      straight_thr_pct: +$("tpStraightThr").value,
      straight_ms: +$("tpStraightMs").value,
      sonar_interrupt: $("tpSonar").checked,
      interrupt_cm: +$("tpInterrupt").value,
    });
    await post("/api/sonar/safety", safetyPayload("tp"));
    if ($("timedSaveLine")) $("timedSaveLine").textContent = "Saved";
  } catch (e) {
    if ($("timedSaveLine")) $("timedSaveLine").textContent = e.message;
  }
};
$("btnReloadTimedCfg").onclick = async () => {
  await post("/api/timedpull/cfg/reload");
  await post("/api/sonar/safety/reload");
};

$("btnGradRun").onclick = () => post("/api/gradstop");
$("btnGradAbort").onclick = () => post("/api/gradstop/abort");
$("btnApplyGradCfg").onclick = async () => {
  try {
    await post("/api/gradstop/cfg", { duration_ms: +$("gsDur").value });
    if ($("gradSaveLine")) $("gradSaveLine").textContent = "Saved";
  } catch (e) {
    if ($("gradSaveLine")) $("gradSaveLine").textContent = e.message;
  }
};
$("btnReloadGradCfg").onclick = () => post("/api/gradstop/cfg/reload");

function updateTrainEst() {
  const n = Math.round((+$("trainDur").value) * (+$("trainFps").value));
  $("trainEst").textContent = `Est. ~${n} images / burst`;
}
$("trainDur").addEventListener("input", updateTrainEst);
$("trainFps").addEventListener("input", updateTrainEst);
if ($("trainDurBox")) $("trainDurBox").addEventListener("input", updateTrainEst);
if ($("trainFpsBox")) $("trainFpsBox").addEventListener("input", updateTrainEst);
$("btnTrainCfg").onclick = () => post("/api/train/cfg", {
  class_name: $("trainClass").value,
  duration_s: +$("trainDur").value,
  fps: +$("trainFps").value,
  jpeg_quality: +$("trainJpeg").value,
});
$("trainClass").onchange = () => post("/api/train/cfg", { class_name: $("trainClass").value });
$("btnTrainPrevOn").onclick = () => post("/api/train/preview/on");
$("btnTrainPrevOff").onclick = () => post("/api/train/preview/off");
$("btnTrainBurst").onclick = async () => {
  await post("/api/train/cfg", {
    class_name: $("trainClass").value,
    duration_s: +$("trainDur").value,
    fps: +$("trainFps").value,
    jpeg_quality: +$("trainJpeg").value,
  });
  return post("/api/train/burst/start");
};
$("btnTrainBurstStop").onclick = () => post("/api/train/burst/stop");
$("btnTrainOne").onclick = async () => {
  await post("/api/train/cfg", { class_name: $("trainClass").value });
  return post("/api/train/capture");
};
$("btnTrainClearClass").onclick = () => {
  if (!confirm("Clear all images for class " + $("trainClass").value + "?")) return;
  return post("/api/train/clear", { class_name: $("trainClass").value });
};
$("btnTrainClearAll").onclick = () => {
  if (!confirm("Clear ALL training images for every class?")) return;
  return post("/api/train/clear", { all: true });
};
function setUploadStatus(text, kind) {
  const el = $("trainUploadStatus");
  if (!el) return;
  el.textContent = text || "";
  el.className = "upload-status" + (kind ? " " + kind : "");
}
$("btnTrainUpload").onclick = () => {
  const f = $("trainModelFile").files && $("trainModelFile").files[0];
  if (!f) {
    const msg = "Choose a Teachable Machine TFLite Quantized zip first";
    setUploadStatus("Error: " + msg, "bad");
    setErr(msg);
    return;
  }
  const btn = $("btnTrainUpload");
  btn.disabled = true;
  setErr("");
  setUploadStatus("Uploading… 0%", "busy");
  const fd = new FormData();
  fd.append("file", f);
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/train/model/upload");
  xhr.upload.onprogress = (ev) => {
    if (!ev.lengthComputable) {
      setUploadStatus("Uploading…", "busy");
      return;
    }
    const pct = Math.max(0, Math.min(100, Math.round((ev.loaded / ev.total) * 100)));
    setUploadStatus("Uploading… " + pct + "%", "busy");
  };
  xhr.upload.onload = () => setUploadStatus("Processing…", "busy");
  xhr.onerror = () => {
    btn.disabled = false;
    const msg = "Upload failed";
    setUploadStatus("Error: " + msg, "bad");
    setErr(msg);
  };
  xhr.onload = () => {
    btn.disabled = false;
    let data = {};
    try { data = JSON.parse(xhr.responseText || "{}"); } catch (e) { data = {}; }
    if (xhr.status < 200 || xhr.status >= 300) {
      const msg = data.error || data.message || xhr.statusText || "Upload failed";
      setUploadStatus("Error: " + msg, "bad");
      setErr(msg);
      return;
    }
    render(data);
    const labs = ((data.train_model || {}).labels || []).join(", ") || "installed";
    setUploadStatus("Done · labels: " + labs, "ok");
  };
  xhr.send(fd);
};

/* ---- joystick ---- */
const wrap = $("stickWrap");
const knob = $("stickKnob");
function joyNorm(clientX, clientY) {
  const r = wrap.getBoundingClientRect();
  const cx = r.left + r.width/2, cy = r.top + r.height/2;
  const max = Math.min(r.width, r.height) * 0.38;
  let dx = clientX - cx, dy = clientY - cy;
  const mag = Math.hypot(dx, dy) || 1;
  if (mag > max) { dx = dx/mag*max; dy = dy/mag*max; }
  knob.style.left = (50 + (dx/r.width)*100) + "%";
  knob.style.top = (50 + (dy/r.height)*100) + "%";
  // x: steer -100..100, y: throttle +forward / -reverse (screen y down)
  const steer = Math.round((dx/max) * 100);
  const thr = Math.round((-dy/max) * 100);
  state.steer = Math.max(-100, Math.min(100, steer));
  state.thr = Math.max(-100, Math.min(100, thr));
  $("joyRead").textContent = `steer ${state.steer} · thr ${state.thr}` + (state.pi ? " · driving" : " · engage Pi control");
}
function joyReset() {
  knob.style.left = "50%"; knob.style.top = "50%";
  state.steer = 0; state.thr = 0; state.dragging = false;
  $("joyRead").textContent = "steer 0 · thr 0 · idle";
  stopDriveLoop();
}
function startDriveLoop() {
  stopDriveLoop();
  const tick = async () => {
    if (!state.pi) return;
    if (Math.abs(state.steer) < 8 && Math.abs(state.thr) < 8) return;
    try {
      await api("/api/drive", {
        method: "POST",
        body: { steer: state.steer, throttle: state.thr, duration_ms: 280 },
      });
    } catch (e) { setErr(e.message); }
  };
  state.driveTimer = setInterval(tick, 150);
  tick();
}
function stopDriveLoop() {
  if (state.driveTimer) { clearInterval(state.driveTimer); state.driveTimer = null; }
}
function onDown(ev) {
  state.dragging = true;
  const t = ev.touches ? ev.touches[0] : ev;
  joyNorm(t.clientX, t.clientY);
  if (state.pi) startDriveLoop();
  ev.preventDefault();
}
function onMove(ev) {
  if (!state.dragging) return;
  const t = ev.touches ? ev.touches[0] : ev;
  joyNorm(t.clientX, t.clientY);
  ev.preventDefault();
}
function onUp() { joyReset(); }
wrap.addEventListener("mousedown", onDown);
window.addEventListener("mousemove", onMove);
window.addEventListener("mouseup", onUp);
wrap.addEventListener("touchstart", onDown, {passive:false});
wrap.addEventListener("touchmove", onMove, {passive:false});
wrap.addEventListener("touchend", onUp);

const PLOT_SERIES = ["front","left","right","steer_in","steer_out","thr_in","thr_out","forward_cap","reverse_cap","drive_active","pi_control","armed","rc_ok","uart_ready","sonar_active","detection_armed","pred_conf","pred_status","wrong_streak","cooldown_remaining_ms","indicator_mode","mode"];
const PLOT_LABELS = {
  front:"Front", left:"Left", right:"Right",
  steer_in:"Steer in", steer_out:"Steer out", thr_in:"Thr in", thr_out:"Thr out",
  forward_cap:"Fwd cap", reverse_cap:"Rev cap", drive_active:"Drive", pi_control:"Pi ctrl",
  armed:"Armed", rc_ok:"RC OK", uart_ready:"UART", sonar_active:"Sonar",
  detection_armed:"Detect", pred_conf:"Conf", pred_status:"Pred",
  wrong_streak:"Wrong", cooldown_remaining_ms:"Cool ms", indicator_mode:"Ind", mode:"Mode"
};
const PLOT_COLORS = {
  front:"#3dbe7f", left:"#6aa8ff", right:"#c4a35a",
  steer_in:"#d48cff", steer_out:"#9b6bff", thr_in:"#f0a36b", thr_out:"#e07a3d",
  forward_cap:"#7ad0c8", reverse_cap:"#4aa39c", drive_active:"#d4574a", pi_control:"#8fd46a",
  armed:"#f2d27a", rc_ok:"#3dbe7f", uart_ready:"#6aa8ff", sonar_active:"#c4a35a",
  detection_armed:"#d48cff", pred_conf:"#7ad0c8", pred_status:"#e07a3d",
  wrong_streak:"#d4574a", cooldown_remaining_ms:"#9b6bff", indicator_mode:"#f0a36b", mode:"#e7ecef"
};
const PLOT_GROUPS = [
  ["Sonar", ["front","left","right"]],
  ["Drive", ["steer_in","steer_out","thr_in","thr_out","forward_cap","reverse_cap","drive_active","pi_control"]],
  ["Status", ["armed","rc_ok","uart_ready","sonar_active","detection_armed","mode"]],
  ["Detection", ["pred_conf","pred_status","wrong_streak","cooldown_remaining_ms"]],
  ["Indicators", ["indicator_mode"]],
];
const PLOT_PRESETS = {
  monitoring: ["front","left","right","thr_out","rc_ok"],
  debugging: ["front","left","right","steer_in","steer_out","thr_in","thr_out","mode","drive_active"],
  health: ["front","left","right","uart_ready","rc_ok","pred_conf","wrong_streak"],
};
let plotCfg = {preset:"monitoring", window_s:30, layout:"overlay", y_mode:"auto", y_min:0, y_max:100, series:PLOT_PRESETS.monitoring.slice()};
let plotSamples = [];
let plotPaused = false;
let plotHydrated = false;
let plotSaveTimer = null;
let plotFetchTimer = null;
let lastPlotSnap = null;

function plotSelectedSeries() {
  return PLOT_SERIES.filter(k => plotCfg.series.indexOf(k) >= 0);
}

function plotApplyCfgToUi() {
  document.querySelectorAll(".plot-series").forEach(el => {
    el.checked = plotCfg.series.indexOf(el.value) >= 0;
  });
  document.querySelectorAll(".plot-win").forEach(btn => {
    btn.classList.toggle("accent", Number(btn.dataset.win) === Number(plotCfg.window_s));
  });
  $("btnPlotOverlay").classList.toggle("accent", plotCfg.layout === "overlay");
  $("btnPlotSplit").classList.toggle("accent", plotCfg.layout === "split");
  $("btnPlotYAuto").classList.toggle("accent", plotCfg.y_mode === "auto");
  $("btnPlotYMan").classList.toggle("accent", plotCfg.y_mode === "manual");
  if (document.activeElement !== $("plotYMin")) $("plotYMin").value = plotCfg.y_min;
  if (document.activeElement !== $("plotYMax")) $("plotYMax").value = plotCfg.y_max;
  $("btnPlotMon").classList.toggle("accent", plotCfg.preset === "monitoring");
  $("btnPlotDbg").classList.toggle("accent", plotCfg.preset === "debugging");
  $("btnPlotHealth").classList.toggle("accent", plotCfg.preset === "health");
  $("btnPlotPause").textContent = plotPaused ? "Resume" : "Pause";
}

function plotCollectCfg() {
  const series = [];
  document.querySelectorAll(".plot-series").forEach(el => { if (el.checked) series.push(el.value); });
  plotCfg.series = PLOT_SERIES.filter(k => series.indexOf(k) >= 0);
  const matched = Object.keys(PLOT_PRESETS).find(name =>
    PLOT_PRESETS[name].length === plotCfg.series.length &&
    PLOT_PRESETS[name].every((k, i) => k === plotCfg.series[i])
  );
  plotCfg.preset = matched || "custom";
  plotCfg.y_min = Number($("plotYMin").value);
  plotCfg.y_max = Number($("plotYMax").value);
}

function plotSaveCfg() {
  clearTimeout(plotSaveTimer);
  plotSaveTimer = setTimeout(() => {
    post("/api/plots/cfg", plotCfg).catch(() => {});
  }, 250);
}

function plotSetCfg(partial, save) {
  Object.assign(plotCfg, partial || {});
  plotApplyCfgToUi();
  plotEnsureCharts();
  plotDraw();
  if (save) plotSaveCfg();
}

function plotHealthHtml(s) {
  if (!s) return "";
  const live = s.sonar_active
    ? ["front","left","right"].filter(k => typeof s[k] === "number" && s[k] >= 0).length
    : 0;
  const dead = 3 - live;
  const conf = (s.pred_conf || 0);
  const cells = [
    ["uart", s.uart_ready ? "ready" : "down", s.uart_ready],
    ["rc", s.rc_ok ? "OK" : "lost", s.rc_ok],
    ["sonar live", String(live), live === 3],
    ["sonar dead", String(dead), dead === 0],
    ["detect conf", Number(conf).toFixed(2), true],
  ];
  return cells.map(([k,v,ok]) =>
    `<div class="stat ${ok ? "ok" : "bad"}"><span class="k">${k}</span><span class="v">${v}</span></div>`
  ).join("");
}

function plotOnSnapshot(s) {
  lastPlotSnap = s;
  if ($("plotHealth")) $("plotHealth").innerHTML = plotHealthHtml(s);
  if (!plotHydrated && s.plots) {
    plotHydrated = true;
    plotCfg = Object.assign(plotCfg, s.plots);
    if (!Array.isArray(plotCfg.series)) plotCfg.series = PLOT_PRESETS.monitoring.slice();
    plotApplyCfgToUi();
    plotEnsureCharts();
    if ($("tab-plots") && $("tab-plots").classList.contains("active")) plotFetch();
  }
}

function plotEnsure() {
  plotApplyCfgToUi();
  plotEnsureCharts();
  plotFetch();
  plotStartLoop();
}

function plotStartLoop() {
  if (plotFetchTimer) return;
  plotFetchTimer = setInterval(() => {
    if ($("tab-plots") && $("tab-plots").classList.contains("active") && !plotPaused) plotFetch();
  }, 400);
}

async function plotFetch() {
  try {
    const r = await fetch("/api/plots/history?seconds=" + encodeURIComponent(plotCfg.window_s));
    const data = await r.json();
    if (!plotPaused) plotSamples = data.samples || [];
    plotDraw();
  } catch (e) {}
}

function plotEnsureCharts() {
  const host = $("plotCharts");
  if (!host) return;
  const selected = plotSelectedSeries();
  const want = [];
  if (plotCfg.layout === "split") {
    PLOT_GROUPS.forEach(([name, keys]) => {
      const ks = keys.filter(k => selected.indexOf(k) >= 0);
      if (ks.length) want.push({id: "plot-" + name.toLowerCase(), title: name, keys: ks});
    });
  } else {
    want.push({id: "plot-overlay", title: "Overlay", keys: selected});
  }
  const sig = want.map(w => w.id + ":" + w.keys.join(",")).join("|");
  if (host.dataset.sig === sig) return;
  host.dataset.sig = sig;
  host.innerHTML = want.map(w =>
    `<div class="plot-chart"><h3>${w.title}</h3><canvas id="${w.id}" data-keys="${w.keys.join(",")}"></canvas><div class="plot-legend" id="${w.id}-leg"></div></div>`
  ).join("") || `<p class="hint">Select at least one series.</p>`;
}

function plotYRange(keys, samples) {
  if (plotCfg.y_mode === "manual") {
    const lo = Number(plotCfg.y_min), hi = Number(plotCfg.y_max);
    if (hi > lo) return [lo, hi];
  }
  let lo = Infinity, hi = -Infinity;
  samples.forEach(s => {
    keys.forEach(k => {
      const v = s[k];
      if (v === null || v === undefined || Number.isNaN(Number(v))) return;
      const n = Number(v);
      if (n < lo) lo = n;
      if (n > hi) hi = n;
    });
  });
  if (!isFinite(lo) || !isFinite(hi)) return [0, 1];
  if (lo === hi) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.08;
  return [lo - pad, hi + pad];
}

function plotDrawOne(canvas, keys, samples) {
  const cssW = canvas.clientWidth || 640;
  const cssH = canvas.clientHeight || 220;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.round(cssW * dpr));
  canvas.height = Math.max(1, Math.round(cssH * dpr));
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#0a0e12";
  ctx.fillRect(0, 0, cssW, cssH);
  const padL = 44, padR = 12, padT = 10, padB = 26;
  const w = cssW - padL - padR, h = cssH - padT - padB;
  const now = samples.length ? samples[samples.length - 1].t_ms : Date.now();
  const t0 = now - plotCfg.window_s * 1000;
  const [ymin, ymax] = plotYRange(keys, samples);
  const xOf = t => padL + ((t - t0) / (plotCfg.window_s * 1000)) * w;
  const yOf = v => padT + (1 - (v - ymin) / (ymax - ymin)) * h;
  ctx.strokeStyle = "#2a3138";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(padL, padT); ctx.lineTo(padL, padT + h); ctx.lineTo(padL + w, padT + h);
  ctx.stroke();
  ctx.fillStyle = "#8b959e";
  ctx.font = "11px IBM Plex Mono, ui-monospace, monospace";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (let i = 0; i <= 4; i++) {
    const v = ymin + (ymax - ymin) * (i / 4);
    const y = yOf(v);
    ctx.strokeStyle = "#1b232b";
    ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + w, y); ctx.stroke();
    ctx.fillStyle = "#8b959e";
    ctx.fillText(Math.abs(v) >= 10 ? v.toFixed(0) : v.toFixed(2), padL - 6, y);
  }
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  ctx.fillText("-" + plotCfg.window_s + "s", padL, padT + h + 6);
  ctx.fillText("now", padL + w, padT + h + 6);
  keys.forEach(k => {
    ctx.strokeStyle = PLOT_COLORS[k] || "#e7ecef";
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    let drawing = false;
    samples.forEach(s => {
      const raw = s[k];
      if (raw === null || raw === undefined) { drawing = false; return; }
      const x = xOf(s.t_ms), y = yOf(Number(raw));
      if (!drawing) { ctx.moveTo(x, y); drawing = true; }
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    if (["front","left","right"].indexOf(k) >= 0) {
      ctx.fillStyle = "#5b656e";
      ctx.font = "10px IBM Plex Sans, Segoe UI, sans-serif";
      ctx.textAlign = "center";
      samples.forEach((s, i) => {
        if (s[k] !== null && s[k] !== undefined) return;
        const prev = i > 0 ? samples[i-1][k] : 1;
        if (prev === null || prev === undefined) return;
        ctx.fillText("no echo", xOf(s.t_ms), padT + 8);
      });
    }
  });
  const last = samples.length ? samples[samples.length - 1] : null;
  const leg = $(canvas.id + "-leg");
  if (leg) {
    leg.innerHTML = keys.map(k => {
      let val = "—";
      if (last && last[k] !== null && last[k] !== undefined) val = Number(last[k]).toFixed(2).replace(/\.00$/, "");
      else if (last && ["front","left","right"].indexOf(k) >= 0) val = "no echo";
      return `<span><i class="swatch" style="background:${PLOT_COLORS[k]}"></i>${PLOT_LABELS[k] || k} ${val}</span>`;
    }).join("");
  }
}

function plotDraw() {
  plotEnsureCharts();
  document.querySelectorAll("#plotCharts canvas").forEach(cv => {
    const keys = (cv.dataset.keys || "").split(",").filter(Boolean);
    plotDrawOne(cv, keys, plotSamples);
  });
}

function plotBind() {
  if (!$("btnPlotMon")) return;
  $("btnPlotMon").onclick = () => plotSetCfg({preset:"monitoring", series:PLOT_PRESETS.monitoring.slice()}, true);
  $("btnPlotDbg").onclick = () => plotSetCfg({preset:"debugging", series:PLOT_PRESETS.debugging.slice()}, true);
  $("btnPlotHealth").onclick = () => plotSetCfg({preset:"health", series:PLOT_PRESETS.health.slice()}, true);
  document.querySelectorAll(".plot-win").forEach(btn => {
    btn.onclick = () => {
      plotSetCfg({window_s: Number(btn.dataset.win)}, true);
      if (!plotPaused) plotFetch();
    };
  });
  $("btnPlotOverlay").onclick = () => plotSetCfg({layout:"overlay"}, true);
  $("btnPlotSplit").onclick = () => plotSetCfg({layout:"split"}, true);
  $("btnPlotYAuto").onclick = () => plotSetCfg({y_mode:"auto"}, true);
  $("btnPlotYMan").onclick = () => plotSetCfg({y_mode:"manual"}, true);
  $("plotYMin").onchange = () => { plotCollectCfg(); plotSetCfg({y_mode:"manual"}, true); };
  $("plotYMax").onchange = () => { plotCollectCfg(); plotSetCfg({y_mode:"manual"}, true); };
  document.querySelectorAll(".plot-series").forEach(el => {
    el.onchange = () => {
      plotCollectCfg();
      plotApplyCfgToUi();
      $("plotCharts").dataset.sig = "";
      plotEnsureCharts();
      plotDraw();
      plotSaveCfg();
    };
  });
  $("btnPlotPause").onclick = () => {
    plotPaused = !plotPaused;
    plotApplyCfgToUi();
    if (!plotPaused) plotFetch();
  };
  $("btnPlotClear").onclick = async () => {
    try { await post("/api/plots/clear", {}); plotSamples = []; plotDraw(); } catch (e) {}
  };
  $("btnPlotCsv").onclick = () => {
    const cols = ["t_ms"].concat(PLOT_SERIES);
    const lines = [cols.join(",")];
    plotSamples.forEach(s => {
      lines.push(cols.map(c => (s[c] === null || s[c] === undefined) ? "" : s[c]).join(","));
    });
    const blob = new Blob([lines.join("\n")], {type:"text/csv"});
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "plots.csv";
    a.click();
    URL.revokeObjectURL(a.href);
  };
  $("btnPlotSonarOn").onclick = () => post("/api/sonar/on");
  $("btnPlotSonarOff").onclick = () => post("/api/sonar/off");
  window.addEventListener("resize", () => {
    if ($("tab-plots") && $("tab-plots").classList.contains("active")) plotDraw();
  });
  plotApplyCfgToUi();
  plotStartLoop();
}
plotBind();
try {
  if (localStorage.getItem("rcTab") === "plots") plotEnsure();
} catch (e) {}

const es = new EventSource("/api/stream");
es.onmessage = (ev) => { try { render(JSON.parse(ev.data)); } catch(_){} };
es.onerror = () => { $("joyRead").textContent = "stream reconnecting…"; };

document.querySelectorAll(".log-filter").forEach(btn => {
  btn.onclick = () => {
    logFilter = btn.dataset.filter || "all";
    document.querySelectorAll(".log-filter").forEach(b => b.classList.toggle("active", b === btn));
    renderLog(lastLog);
  };
});
if ($("btnLogClear")) $("btnLogClear").onclick = () => { lastLog = []; renderLog([]); };

post("/api/status").catch(() => {});
syncCapLabels();
</script>
</body>
</html>
"""

app = Flask(__name__)


def _err(exc: Exception, code: int = 500):
    with _lock:
        _state["error"] = str(exc)
    body = _snapshot()
    body["error"] = str(exc)
    return jsonify(body), code


@app.get("/")
def index():
    return render_template_string(PAGE)


@app.get("/dashboard-banner.png")
def dashboard_banner():
    if not os.path.isfile(BANNER_PATH):
        return jsonify({"error": "Dashboard banner missing"}), 404
    return send_file(BANNER_PATH, mimetype="image/png")


@app.get("/api/health")
def api_health():
    uart_ok = False
    with _client_lock:
        uart_ok = _client is not None and _client._ser is not None and _client._ser.is_open
    return jsonify({"ok": True, "uart": uart_ok, "port": PORT}), 200


@app.get("/api/plots/history")
def api_plots_history():
    default_s = 30.0
    with _lock:
        try:
            default_s = float((_state.get("plots") or PLOT_DEFAULTS).get("window_s") or 30)
        except (TypeError, ValueError):
            default_s = 30.0
    raw = request.args.get("seconds")
    try:
        seconds = float(raw) if raw not in (None, "") else default_s
    except (TypeError, ValueError):
        seconds = default_s
    seconds = max(1.0, min(float(PLOT_BUFFER_S), seconds))
    samples = _plot_history(seconds)
    with _lock:
        plots = _normalize_plots_cfg(deepcopy(_state.get("plots") or PLOT_DEFAULTS))
    return jsonify(
        {
            "ok": True,
            "seconds": seconds,
            "sample_ms": PLOT_SAMPLE_MS,
            "buffer_s": PLOT_BUFFER_S,
            "plots": plots,
            "samples": samples,
            "count": len(samples),
        }
    )


@app.post("/api/plots/cfg")
def api_plots_cfg():
    try:
        data = request.get_json(silent=True) or {}
        with _lock:
            cur = deepcopy(_state.get("plots") or PLOT_DEFAULTS)
            cur.update(data)
            if "series" in data:
                cur["series"] = data.get("series")
            _state["plots"] = _normalize_plots_cfg(cur)
        _persist_dashboard_settings()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/plots/clear")
def api_plots_clear():
    with _plot_lock:
        _plot_buf.clear()
    return jsonify({"ok": True, "count": 0})


@app.get("/api/state")
@app.get("/api/stream")
def api_stream_or_state():
    if request.path.endswith("/state"):
        return jsonify(_snapshot())

    def gen():
        last = None
        while True:
            snap = _snapshot()
            payload = json.dumps(snap)
            if payload != last:
                yield f"data: {payload}\n\n"
                last = payload
            else:
                yield ": keepalive\n\n"
            time.sleep(0.12)

    return Response(
        gen(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/status")
def api_status():
    try:
        c = _get_client()
        st = c.status()
        with _lock:
            _state["error"] = None
        _push_log(st.dashboard())
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/sonar/on")
def api_sonar_on():
    try:
        c = _get_client()
        c.sonar_on()
        with _lock:
            _state["sonar_active"] = True
            _state["error"] = None
        _push_log("OK,SONAR,ON")
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/sonar/off")
def api_sonar_off():
    try:
        c = _get_client()
        c.sonar_off()
        with _lock:
            _state["sonar_active"] = False
            _state["front"] = -1
            _state["left"] = -1
            _state["right"] = -1
            _state["error"] = None
        _push_log("OK,SONAR,OFF")
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/caps")
def api_caps():
    try:
        data = request.get_json(force=True, silent=True) or {}
        fwd = int(data.get("forward", DEFAULT_CAP))
        rev = int(data.get("reverse", DEFAULT_CAP))
        fwd = max(0, min(100, fwd))
        rev = max(0, min(100, rev))
        c = _get_client()
        c.set_cap("FORWARD", fwd)
        c.set_cap("REVERSE", rev)
        with _lock:
            _state["forward_cap"] = fwd
            _state["reverse_cap"] = rev
            _state["error"] = None
        _push_log(f"OK,CAP F={fwd} R={rev}")
        _persist_dashboard_settings()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/pi/on")
def api_pi_on():
    global _pi_control
    try:
        c = _get_client()
        # leave sonar diag if needed
        try:
            c.sonar_off()
        except Exception:
            pass
        with _lock:
            _state["sonar_active"] = False
        data = request.get_json(force=True, silent=True) or {}
        fwd = int(data.get("forward", _state.get("forward_cap", DEFAULT_CAP)))
        rev = int(data.get("reverse", _state.get("reverse_cap", DEFAULT_CAP)))
        fwd = max(0, min(100, fwd))
        rev = max(0, min(100, rev))
        c.set_cap("FORWARD", fwd)
        c.set_cap("REVERSE", rev)
        _ensure_heartbeat()
        c.mode_auto()
        _pi_control = True
        with _lock:
            _state["forward_cap"] = fwd
            _state["reverse_cap"] = rev
            _state["pi_control"] = True
            _state["error"] = None
        _push_log("OK,AUTO (Pi control)")
        c.status()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/pi/off")
def api_pi_off():
    global _pi_control
    try:
        c = _get_client()
        c.mode_manual()
        _pi_control = False
        with _lock:
            _state["pi_control"] = False
            _state["error"] = None
        _push_log("OK,MANUAL")
        c.status()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/drive")
def api_drive():
    """Joystick pulse: steer -100..100, throttle -100..100 (neg=reverse)."""
    try:
        if not _pi_control:
            raise RuntimeError("Pi control is OFF — engage first")
        data = request.get_json(force=True, silent=True) or {}
        steer = int(data.get("steer", 0))
        thr = int(data.get("throttle", 0))
        dur = int(data.get("duration_ms", _joystick_ms))
        steer = max(-100, min(100, steer))
        thr = max(-100, min(100, thr))
        dur = max(50, min(1000, dur))
        if abs(steer) < 8 and abs(thr) < 8:
            return jsonify(_snapshot())
        direction = 1 if thr >= 0 else 2
        c = _get_client()
        _ensure_heartbeat()
        c.drive(direction, steer, dur)
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/joystick/ms")
def api_joystick_ms():
    global _joystick_ms
    try:
        data = request.get_json(force=True, silent=True) or {}
        ms = int(data.get("duration_ms", DEFAULT_JOYSTICK_MS))
        ms = max(80, min(800, ms))
        _joystick_ms = ms
        with _lock:
            _state["joystick_ms"] = ms
            _state["error"] = None
        _push_log(f"OK,JOYSTICK_MS,{ms}")
        _persist_dashboard_settings()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


def _split_pullover_cfg(cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    pull = {k: cfg[k] for k in PULLOVER_KEYS if k in cfg}
    safety = dict(SONAR_SAFETY_DEFAULTS)
    with _lock:
        safety.update(_state.get("sonar_safety") or {})
    for key in SONAR_SAFETY_KEYS:
        if key in cfg:
            safety[key] = int(cfg[key])
    return pull, safety


def _apply_sonar_safety(data: dict[str, Any]) -> dict[str, int]:
    c = _get_client()
    for key in SONAR_SAFETY_KEYS:
        if key not in data:
            continue
        lo, hi = SONAR_SAFETY_CLAMP[key]
        val = int(data[key])
        val = max(lo, min(hi, val))
        c.pullover_set(SONAR_SAFETY_SET_KEY[key], val)
    cfg = c.pullover_cfg()
    _pull, safety = _split_pullover_cfg(cfg)
    with _lock:
        _state["sonar_safety"] = safety
        _state["error"] = None
    return safety


def _apply_pullover_cfg(data: dict[str, Any]) -> dict[str, int]:
    c = _get_client()
    applied: dict[str, int] = {}
    for key in PULLOVER_KEYS:
        if key not in data:
            continue
        lo, hi = PULLOVER_CLAMP[key]
        val = int(data[key])
        val = max(lo, min(hi, val))
        c.pullover_set(PULLOVER_SET_KEY[key], val)
        applied[key] = val
    if any(k in data for k in SONAR_SAFETY_KEYS):
        _apply_sonar_safety(data)
    cfg = c.pullover_cfg()
    pull, safety = _split_pullover_cfg(cfg)
    with _lock:
        _state["pullover"] = pull
        _state["sonar_safety"] = safety
        _state["error"] = None
    return pull


def _reload_pullover_cfg() -> dict[str, int]:
    c = _get_client()
    cfg = c.pullover_cfg()
    pull, safety = _split_pullover_cfg(cfg)
    with _lock:
        _state["pullover"] = pull
        _state["sonar_safety"] = safety
        _state["error"] = None
    return pull


@app.post("/api/pullover/cfg")
def api_pullover_cfg():
    try:
        data = request.get_json(force=True, silent=True) or {}
        cfg = _apply_pullover_cfg(data)
        _push_log(
            "OK,PULLOVER,CFG,"
            f"{cfg['side']},{cfg['band']},{cfg['front']},"
            f"{cfg['creep']},{cfg['steer']},{cfg['stable']},{cfg['timeout']}"
        )
        _persist_dashboard_settings()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/pullover/cfg/reload")
def api_pullover_cfg_reload():
    try:
        cfg = _reload_pullover_cfg()
        _push_log(
            "OK,PULLOVER,CFG,"
            f"{cfg['side']},{cfg['band']},{cfg['front']},"
            f"{cfg['creep']},{cfg['steer']},{cfg['stable']},{cfg['timeout']}"
        )
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/sonar/safety")
def api_sonar_safety():
    try:
        data = request.get_json(force=True, silent=True) or {}
        with _cmd_lock:
            safety = _apply_sonar_safety(data)
        _push_log(
            "OK,SONAR,SAFETY,"
            f"{safety['blind_ms']},{safety['hold_ms']},{safety['spike_cm']},"
            f"{safety['slow_cm']},{safety['slow_pct']},{safety['ping_gap_ms']}"
        )
        _persist_dashboard_settings()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/sonar/safety/reload")
def api_sonar_safety_reload():
    try:
        with _cmd_lock:
            _reload_pullover_cfg()
        safety = dict(_snapshot().get("sonar_safety") or SONAR_SAFETY_DEFAULTS)
        _push_log(
            "OK,SONAR,SAFETY,"
            f"{safety['blind_ms']},{safety['hold_ms']},{safety['spike_cm']},"
            f"{safety['slow_cm']},{safety['slow_pct']},{safety['ping_gap_ms']}"
        )
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/detection/arm")
def api_detection_arm():
    try:
        # CSI is exclusive — stop Train preview before arming detection
        tr = _get_train()
        if tr.preview_active:
            tr.stop_preview()
        if not _state.get("uart_ready"):
            # still allow arm if client opens
            _get_client()
        _get_detection().arm()
        _leds.set_armed(True)
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/detection/disarm")
def api_detection_disarm():
    try:
        _get_detection().disarm()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/detection/cfg")
def api_detection_cfg():
    try:
        data = request.get_json(force=True, silent=True) or {}
        cfg = _get_detection().update_cfg(data)
        # Push GRADSTOP duration to RP2040 when configured
        try:
            with _cmd_lock:
                c = _get_client()
                ms = int(cfg.get("gradual_stop_ms", 2500))
                c.gradstop_set("DURATION", ms)
            with _lock:
                _state["gradual_stop"] = {"duration_ms": ms}
        except Exception as exc:
            _push_log(f"WARN,GRADSTOP,SET,{exc}")
        _push_log(
            f"OK,DETECTION,CFG,mode={cfg.get('emergency_mode')},"
            f"ind={cfg.get('emergency_indicators')},"
            f"streak={cfg['wrong_streak_n']},side={cfg['pullover_side']},"
            f"grad_ms={cfg.get('gradual_stop_ms')}"
        )
        _persist_dashboard_settings()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


def _gradstop_duration_ms() -> int:
    with _lock:
        gs = _state.get("gradual_stop") or GRADUAL_STOP_DEFAULTS
        if "duration_ms" in gs:
            return int(gs["duration_ms"])
    return int(_get_detection().get_cfg().get("gradual_stop_ms", 2500))


def _apply_gradstop_cfg(data: dict[str, Any]) -> dict[str, Any]:
    c = _get_client()
    lo, hi = GRADUAL_STOP_CLAMP["duration_ms"]
    ms = int(data.get("duration_ms", _gradstop_duration_ms()))
    ms = max(lo, min(hi, ms))
    c.gradstop_set("DURATION", ms)
    cfg = c.gradstop_cfg()
    duration = int(cfg.get("duration_ms", ms))
    with _lock:
        _state["gradual_stop"] = {"duration_ms": duration}
        _state["error"] = None
    _get_detection().update_cfg({"gradual_stop_ms": duration})
    return {"duration_ms": duration}


def _reload_gradstop_cfg() -> dict[str, Any]:
    c = _get_client()
    cfg = c.gradstop_cfg()
    duration = int(cfg.get("duration_ms", 2500))
    with _lock:
        _state["gradual_stop"] = {"duration_ms": duration}
        _state["error"] = None
    _get_detection().update_cfg({"gradual_stop_ms": duration})
    return {"duration_ms": duration}


@app.post("/api/gradstop")
def api_gradstop():
    try:
        saved_ind: Optional[str] = None
        with _cmd_lock:
            c = _get_client()
            try:
                c.sonar_off()
            except Exception:
                pass
            _ensure_heartbeat()
            try:
                c.gradstop_set("DURATION", _gradstop_duration_ms())
            except Exception as exc:
                _push_log(f"WARN,GRADSTOP,SET,{exc}")
            saved_ind = _apply_emergency_indicators(c, "GRADSTOP", "RIGHT")
            msg = c.gradstop()
        _push_log(msg)
        threading.Thread(
            target=_wait_auto_gradstop_done,
            args=(c, saved_ind),
            daemon=True,
            name="gradstop-wait",
        ).start()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/gradstop/abort")
def api_gradstop_abort():
    try:
        with _cmd_lock:
            c = _get_client()
            msg = c.gradstop_abort()
        _push_log(msg)
        _get_detection().set_pullover_busy(False)
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/gradstop/cfg")
def api_gradstop_cfg():
    try:
        data = request.get_json(force=True, silent=True) or {}
        with _cmd_lock:
            cfg = _apply_gradstop_cfg(data)
        _push_log(f"OK,GRADSTOP,CFG,{cfg['duration_ms']}")
        _persist_dashboard_settings()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/gradstop/cfg/reload")
def api_gradstop_cfg_reload():
    try:
        with _cmd_lock:
            cfg = _reload_gradstop_cfg()
        _push_log(f"OK,GRADSTOP,CFG,{cfg['duration_ms']}")
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.get("/api/detection/mjpeg")
def api_detection_mjpeg():
    det = _get_detection()

    def generate():
        while True:
            if not det.armed:
                break
            cfg = det.get_cfg()
            if not cfg.get("preview_enable", True):
                time.sleep(0.2)
                continue
            frame = det.get_jpeg()
            if frame is None:
                time.sleep(0.05)
                continue
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )
            time.sleep(0.05)

    return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.post("/api/train/preview/on")
def api_train_preview_on():
    try:
        _get_train().start_preview()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/train/preview/off")
def api_train_preview_off():
    try:
        _get_train().stop_preview()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.get("/api/train/cfg")
def api_train_cfg_get():
    return jsonify(_get_train().get_cfg())


@app.post("/api/train/cfg")
def api_train_cfg_set():
    try:
        data = request.get_json(force=True, silent=True) or {}
        cfg = _get_train().update_cfg(data)
        _push_log(
            f"OK,TRAIN,CFG,{cfg['class_name']},{cfg['duration_s']}s,{cfg['fps']}fps,q={cfg['jpeg_quality']}"
        )
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/train/burst/start")
def api_train_burst_start():
    try:
        _get_train().start_burst()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/train/burst/stop")
def api_train_burst_stop():
    try:
        _get_train().stop_burst()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/train/capture")
def api_train_capture():
    try:
        _get_train().capture_one()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/train/clear")
def api_train_clear():
    try:
        data = request.get_json(force=True, silent=True) or {}
        tr = _get_train()
        if data.get("all"):
            tr.clear_all()
        else:
            name = str(data.get("class_name") or tr.get_cfg()["class_name"])
            tr.clear_class(name)
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.get("/api/train/dataset.zip")
def api_train_dataset_zip():
    try:
        raw = _get_train().dataset_zip_bytes()
        return Response(
            raw,
            mimetype="application/zip",
            headers={
                "Content-Disposition": "attachment; filename=train_dataset.zip",
            },
        )
    except Exception as exc:
        return _err(exc)


@app.get("/api/train/dataset/<class_name>.zip")
def api_train_class_zip(class_name: str):
    try:
        tr = _get_train()
        safe = tr.resolve_class(class_name)
        raw = tr.class_zip_bytes(safe)
        return Response(
            raw,
            mimetype="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{safe}.zip"',
            },
        )
    except Exception as exc:
        return _err(exc)


@app.get("/api/train/mjpeg")
def api_train_mjpeg():
    tr = _get_train()

    def generate():
        while True:
            if not tr.preview_active:
                break
            frame = tr.get_jpeg()
            if frame is None:
                time.sleep(0.05)
                continue
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )
            time.sleep(0.05)

    return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.post("/api/train/model/upload")
def api_train_model_upload():
    try:
        f = request.files.get("file")
        if f is None or not f.filename:
            raise RuntimeError("No file uploaded")
        raw = f.read()
        if not raw:
            raise RuntimeError("Empty upload")
        # Disarm so next Arm reloads interpreter with new weights
        det = _get_detection()
        if det.armed:
            det.disarm()
        _get_train().install_model_zip(raw)
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/pullover/left")
@app.post("/api/pullover/right")
@app.post("/api/pullover/abort")
def api_pullover():
    global _pi_control
    try:
        saved_ind: Optional[str] = None
        with _cmd_lock:
            c = _get_client()
            try:
                c.sonar_off()
            except Exception:
                pass
            with _lock:
                _state["sonar_active"] = False
            _ensure_heartbeat()
            path = request.path
            start_wait = False
            if path.endswith("/left"):
                saved_ind = _apply_emergency_indicators(c, "PULLOVER", "LEFT")
                msg = c.pullover_left()
                _pi_control = False
                start_wait = True
            elif path.endswith("/right"):
                saved_ind = _apply_emergency_indicators(c, "PULLOVER", "RIGHT")
                msg = c.pullover_right()
                _pi_control = False
                start_wait = True
            else:
                msg = c.pullover_abort()
                _get_detection().set_pullover_busy(False)
        _push_log(msg)
        if start_wait:
            threading.Thread(
                target=_wait_auto_pullover_done,
                args=(c, saved_ind),
                daemon=True,
                name="pullover-wait",
            ).start()
        with _lock:
            _state["error"] = None
            _state["pi_control"] = _pi_control
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


def _apply_timedpull_cfg(data: dict[str, Any]) -> dict[str, Any]:
    c = _get_client()
    if "sonar_interrupt" in data:
        c.timedpull_set("SONAR", 1 if bool(data["sonar_interrupt"]) else 0)
    for key, uart_key in TIMED_PULL_SET_KEY.items():
        if key == "sonar_interrupt" or key not in data:
            continue
        lo, hi = TIMED_PULL_CLAMP[key]
        val = int(data[key])
        val = max(lo, min(hi, val))
        c.timedpull_set(uart_key, val)
    cfg = c.timedpull_cfg()
    with _lock:
        _state["timed_pull"] = dict(TIMED_PULL_DEFAULTS)
        _state["timed_pull"].update(cfg)
        _state["error"] = None
        return dict(_state["timed_pull"])


def _reload_timedpull_cfg() -> dict[str, Any]:
    c = _get_client()
    cfg = c.timedpull_cfg()
    with _lock:
        _state["timed_pull"] = dict(TIMED_PULL_DEFAULTS)
        _state["timed_pull"].update(cfg)
        _state["error"] = None
        return dict(_state["timed_pull"])


@app.post("/api/timedpull/left")
@app.post("/api/timedpull/right")
@app.post("/api/timedpull/abort")
def api_timedpull():
    global _pi_control
    try:
        saved_ind: Optional[str] = None
        start_wait = False
        with _cmd_lock:
            c = _get_client()
            try:
                c.sonar_off()
            except Exception:
                pass
            _ensure_heartbeat()
            path = request.path
            if path.endswith("/left"):
                saved_ind = _apply_emergency_indicators(c, "TIMEDPULL", "LEFT")
                msg = c.timedpull_left()
                _pi_control = False
                start_wait = True
            elif path.endswith("/right"):
                saved_ind = _apply_emergency_indicators(c, "TIMEDPULL", "RIGHT")
                msg = c.timedpull_right()
                _pi_control = False
                start_wait = True
            else:
                msg = c.timedpull_abort()
                _get_detection().set_pullover_busy(False)
        _push_log(msg)
        if start_wait:
            threading.Thread(
                target=_wait_auto_timedpull_done,
                args=(c, saved_ind),
                daemon=True,
                name="timedpull-wait",
            ).start()
        with _lock:
            _state["error"] = None
            _state["pi_control"] = _pi_control
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/timedpull/cfg")
def api_timedpull_cfg():
    try:
        data = request.get_json(force=True, silent=True) or {}
        with _cmd_lock:
            cfg = _apply_timedpull_cfg(data)
        _push_log(
            "OK,TIMEDPULL,CFG,"
            f"{cfg.get('creep_pct')},{cfg.get('creep_ms')},{cfg.get('steer_pct')},"
            f"{cfg.get('turn_thr_pct')},{cfg.get('turn_ms')},"
            f"{cfg.get('straight_thr_pct')},{cfg.get('straight_ms')},"
            f"{int(bool(cfg.get('sonar_interrupt')))},{cfg.get('interrupt_cm')}"
        )
        _persist_dashboard_settings()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/timedpull/cfg/reload")
def api_timedpull_cfg_reload():
    try:
        with _cmd_lock:
            cfg = _reload_timedpull_cfg()
        _push_log(
            "OK,TIMEDPULL,CFG,"
            f"{cfg.get('creep_pct')},{cfg.get('creep_ms')},{cfg.get('steer_pct')},"
            f"{cfg.get('turn_thr_pct')},{cfg.get('turn_ms')},"
            f"{cfg.get('straight_thr_pct')},{cfg.get('straight_ms')},"
            f"{int(bool(cfg.get('sonar_interrupt')))},{cfg.get('interrupt_cm')}"
        )
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


def _apply_indicator_cfg(data: dict[str, Any]) -> dict[str, Any]:
    c = _get_client()
    if "auto" in data:
        c.indicator_set("AUTO", 1 if bool(int(data["auto"])) else 0)
    for key, uart_key in INDICATOR_SET_KEYS.items():
        if key == "auto" or key not in data:
            continue
        lo, hi = INDICATOR_CLAMP[key]
        val = int(data[key])
        val = max(lo, min(hi, val))
        c.indicator_set(uart_key, val)
    cfg = c.indicator_cfg()
    st = c.indicator_state()
    merged = dict(INDICATOR_DEFAULTS)
    merged.update(cfg)
    merged["mode"] = st.get("mode", "OFF")
    merged["source"] = st.get("source", "AUTO")
    with _lock:
        _state["indicator"] = merged
        _state["error"] = None
    return merged


def _reload_indicator_cfg() -> dict[str, Any]:
    c = _get_client()
    cfg = c.indicator_cfg()
    st = c.indicator_state()
    merged = dict(INDICATOR_DEFAULTS)
    merged.update(cfg)
    merged["mode"] = st.get("mode", "OFF")
    merged["source"] = st.get("source", "AUTO")
    with _lock:
        _state["indicator"] = merged
        _state["error"] = None
    return merged


@app.post("/api/indicator/left")
@app.post("/api/indicator/right")
@app.post("/api/indicator/hazard")
@app.post("/api/indicator/off")
def api_indicator_mode():
    try:
        with _cmd_lock:
            c = _get_client()
            path = request.path
            if path.endswith("/left"):
                msg = c.indicator_left()
            elif path.endswith("/right"):
                msg = c.indicator_right()
            elif path.endswith("/hazard"):
                msg = c.indicator_hazard()
            else:
                msg = c.indicator_off()
            _refresh_indicator_state(c)
        _push_log(msg)
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/indicator/cfg")
def api_indicator_cfg():
    try:
        data = request.get_json(force=True, silent=True) or {}
        with _cmd_lock:
            cfg = _apply_indicator_cfg(data)
        _push_log(
            "OK,INDICATOR,CFG,"
            f"{cfg['hold']},{cfg['stopped_hold']},{cfg['blink']},"
            f"{cfg['deadband']},{cfg['thr_deadband']},{cfg['release']},"
            f"{int(cfg['auto'])}"
        )
        _persist_dashboard_settings()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/indicator/cfg/reload")
def api_indicator_cfg_reload():
    try:
        with _cmd_lock:
            cfg = _reload_indicator_cfg()
        _push_log(
            "OK,INDICATOR,CFG,"
            f"{cfg['hold']},{cfg['stopped_hold']},{cfg['blink']},"
            f"{cfg['deadband']},{cfg['thr_deadband']},{cfg['release']},"
            f"{int(cfg['auto'])}"
        )
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/poweroff")
def api_poweroff():
    """Halt the Raspberry Pi (requires passwordless sudo for /sbin/shutdown)."""
    try:
        try:
            _get_detection().disarm()
        except Exception:
            pass
        try:
            _get_train().stop_preview()
        except Exception:
            pass
        _leds.all_off()
        _push_log("OK,POWEROFF")
        # -n: fail instead of prompting; needs scripts/pi/sonar-debug-shutdown.sudoers
        proc = subprocess.run(
            ["sudo", "-n", "/sbin/shutdown", "-h", "now"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "shutdown failed").strip()
            raise RuntimeError(
                f"{err} — install sudoers via bash scripts/pi/install_sonar_debug_service.sh"
            )
        return jsonify({"ok": True, "message": "shutdown requested"})
    except Exception as exc:
        return _err(exc)


@app.post("/api/stop")
def api_stop():
    global _pi_control
    try:
        c = _get_client()
        msg = c.stop()
        _pi_control = False
        with _lock:
            _state["pi_control"] = False
            _state["error"] = None
        _push_log(msg)
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/reset")
def api_reset():
    try:
        c = _get_client()
        msg = c.reset()
        with _lock:
            _state["error"] = None
        _push_log(msg)
        c.status()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/manual")
def api_manual():
    global _pi_control
    try:
        c = _get_client()
        msg = c.mode_manual()
        _pi_control = False
        with _lock:
            _state["pi_control"] = False
            _state["error"] = None
        _push_log(msg)
        c.status()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


def _shutdown(*_args: Any) -> None:
    try:
        if _detection is not None:
            _detection.disarm()
    except Exception:
        pass
    try:
        if _train is not None:
            _train.stop_preview()
    except Exception:
        pass
    try:
        _leds.close()
    except Exception:
        pass
    _plot_stop.set()


def main() -> None:
    atexit.register(_shutdown)
    signal.signal(signal.SIGTERM, lambda *_: (_shutdown(), sys.exit(0)))
    try:
        signal.signal(signal.SIGINT, lambda *_: (_shutdown(), sys.exit(0)))
    except Exception:
        pass

    _timing_load()

    try:
        saved = load_settings()
        _apply_saved_settings_to_memory(saved)
        print("Dashboard settings loaded from JSON.")
    except Exception as exc:
        print(f"WARN: dashboard settings load failed: {exc}", file=sys.stderr)

    _start_plot_sampler()

    try:
        c = _get_client()
        _set_uart_ready(True)
        _start_status_poller()
        try:
            with _cmd_lock:
                _push_settings_to_board(c)
            print("Board CFG pushed from dashboard settings.")
        except Exception as exc:
            print(f"WARN: board CFG push failed: {exc}", file=sys.stderr)
        print(f"UART open. UI: http://0.0.0.0:{PORT}/")
        print("LEDs: green=ready yellow=armed red=wrong/pullover")
    except Exception as exc:
        _set_uart_ready(False)
        print(f"WARN: UART not open yet: {exc}", file=sys.stderr)
    app.run(host=HOST, port=PORT, threaded=True, debug=False)


def _run_timed_manoeuvre(manoeuvre: str, side: str) -> dict[str, Any]:
    """Start a manoeuvre and arm the stopwatch before the RP2040 confirm."""
    global _pi_control
    side_u = (side or "").strip().upper()
    if manoeuvre in ("PULLOVER", "TIMEDPULL") and side_u not in ("LEFT", "RIGHT"):
        raise RuntimeError("Side must be LEFT or RIGHT")
    _timing_begin_wait(manoeuvre, side_u, "manual")
    saved_ind: Optional[str] = None
    try:
        with _cmd_lock:
            c = _get_client()
            try:
                c.sonar_off()
            except Exception:
                pass
            with _lock:
                _state["sonar_active"] = False
            _ensure_heartbeat()
            if manoeuvre == "PULLOVER":
                saved_ind = _apply_emergency_indicators(c, "PULLOVER", side_u)
                msg = c.pullover_left() if side_u == "LEFT" else c.pullover_right()
                waiter = _wait_auto_pullover_done
            elif manoeuvre == "TIMEDPULL":
                saved_ind = _apply_emergency_indicators(c, "TIMEDPULL", side_u)
                msg = c.timedpull_left() if side_u == "LEFT" else c.timedpull_right()
                waiter = _wait_auto_timedpull_done
            else:
                try:
                    c.gradstop_set("DURATION", _gradstop_duration_ms())
                except Exception as exc:
                    _push_log(f"WARN,GRADSTOP,SET,{exc}")
                saved_ind = _apply_emergency_indicators(c, "GRADSTOP", "RIGHT")
                msg = c.gradstop()
                waiter = _wait_auto_gradstop_done
            _pi_control = False
        _push_log(msg)
        _timing_note_ok(msg)
        threading.Thread(
            target=waiter, args=(c, saved_ind), daemon=True, name="timing-wait"
        ).start()
        with _lock:
            _state["error"] = None
            _state["pi_control"] = _pi_control
        return _snapshot()
    except Exception:
        _timing_cancel_wait()
        raise


@app.post("/api/timing/start")
def api_timing_start():
    try:
        data = request.get_json(silent=True) or {}
        manoeuvre = str(data.get("manoeuvre") or "").strip().upper()
        side = str(data.get("side") or "").strip().upper()
        if manoeuvre not in ("PULLOVER", "TIMEDPULL", "GRADSTOP"):
            raise RuntimeError("Unknown manoeuvre")
        return jsonify(_run_timed_manoeuvre(manoeuvre, side))
    except Exception as exc:
        return _err(exc)


@app.post("/api/timing/stop")
def api_timing_stop():
    try:
        _timing_stop()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/timing/lap")
def api_timing_lap():
    try:
        _timing_lap()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/timing/reset")
def api_timing_reset():
    try:
        _timing_reset()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/timing/free")
def api_timing_free():
    try:
        _timing_start_free()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/timing/detection-watch")
def api_timing_detection_watch():
    try:
        data = request.get_json(silent=True) or {}
        _timing_set_detection_watch(bool(data.get("armed")))
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/timing/trial")
def api_timing_trial():
    try:
        data = request.get_json(silent=True) or {}
        _timing_update_trial(int(data.get("id")), data.get("note"), data.get("verdict"))
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/timing/trial/delete")
def api_timing_trial_delete():
    try:
        data = request.get_json(silent=True) or {}
        _timing_delete_trial(int(data.get("id")))
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.post("/api/timing/clear")
def api_timing_clear():
    try:
        _timing_clear_trials()
        return jsonify(_snapshot())
    except Exception as exc:
        return _err(exc)


@app.get("/api/timing/runs.csv")
def api_timing_csv():
    body = _timing_csv()
    return Response(
        body,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=timing_runs.csv"},
    )


if __name__ == "__main__":
    main()
