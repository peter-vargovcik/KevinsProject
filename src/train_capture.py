"""CSI train capture: live preview + configurable timed burst for Teachable Machine.

Owns the camera exclusively while preview is running. Detection must be disarmed.
"""

from __future__ import annotations

import shutil
import threading
import time
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = _PROJECT_ROOT / "data" / "train"
DEFAULT_MODEL_DIR = _PROJECT_ROOT / "models" / "teachable"

TRAIN_CLASSES = ("frwrd", "rvrs", "Contrl")

TRAIN_DEFAULTS: dict[str, Any] = {
    "class_name": "frwrd",
    "duration_s": 30,
    "fps": 2.0,
    "jpeg_quality": 85,
    "frame_width": 640,
    "frame_height": 480,
}

TRAIN_CLAMP = {
    "duration_s": (5, 120),
    "fps": (1.0, 5.0),
    "jpeg_quality": (60, 95),
    "frame_width": (320, 1280),
    "frame_height": (240, 720),
}

# Labels we map in detection_worker.normalize_status
KNOWN_LABEL_HINTS = {
    "frwrd",
    "forward",
    "ok",
    "right",
    "good",
    "correct",
    "rvrs",
    "reverse",
    "bad",
    "wrongway",
    "wrong_way",
    "wrong",
    "contrl",
    "control",
    "empty",
    "unknown",
    "background",
    "bg",
    "none",
}


class TrainCapture:
    def __init__(
        self,
        data_dir: Path = DEFAULT_DATA_DIR,
        model_dir: Path = DEFAULT_MODEL_DIR,
        on_log: Optional[Callable[[str], None]] = None,
        ensure_camera_free: Optional[Callable[[], None]] = None,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._model_dir = Path(model_dir)
        self._on_log = on_log or (lambda _m: None)
        self._ensure_camera_free = ensure_camera_free
        self._cfg = dict(TRAIN_DEFAULTS)
        self._lock = threading.Lock()
        self._stop_preview = threading.Event()
        self._stop_burst = threading.Event()
        self._preview_thread: Optional[threading.Thread] = None
        self._burst_thread: Optional[threading.Thread] = None
        self._picam2 = None
        self._preview_active = False
        self._burst_active = False
        self._jpeg: Optional[bytes] = None
        self._last_rgb: Optional[np.ndarray] = None
        self._burst_saved = 0
        self._burst_class = ""
        self._burst_ends_ms = 0
        self._error: Optional[str] = None

    @property
    def preview_active(self) -> bool:
        return self._preview_active

    @property
    def burst_active(self) -> bool:
        return self._burst_active

    def get_cfg(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._cfg)

    def update_cfg(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "class_name" in data:
                name = str(data["class_name"]).strip()
                # Allow exact TRAIN_CLASSES or case-insensitive match
                matched = None
                for c in TRAIN_CLASSES:
                    if c.lower() == name.lower():
                        matched = c
                        break
                if matched is None:
                    raise ValueError(f"class_name must be one of {TRAIN_CLASSES}")
                self._cfg["class_name"] = matched
            if "duration_s" in data:
                lo, hi = TRAIN_CLAMP["duration_s"]
                self._cfg["duration_s"] = max(lo, min(hi, int(data["duration_s"])))
            if "fps" in data:
                lo, hi = TRAIN_CLAMP["fps"]
                self._cfg["fps"] = max(lo, min(hi, float(data["fps"])))
            if "jpeg_quality" in data:
                lo, hi = TRAIN_CLAMP["jpeg_quality"]
                self._cfg["jpeg_quality"] = max(lo, min(hi, int(data["jpeg_quality"])))
            if "frame_width" in data:
                lo, hi = TRAIN_CLAMP["frame_width"]
                self._cfg["frame_width"] = max(lo, min(hi, int(data["frame_width"])))
            if "frame_height" in data:
                lo, hi = TRAIN_CLAMP["frame_height"]
                self._cfg["frame_height"] = max(lo, min(hi, int(data["frame_height"])))
            return dict(self._cfg)

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for c in TRAIN_CLASSES:
            d = self._data_dir / c
            if d.is_dir():
                out[c] = sum(1 for p in d.iterdir() if p.suffix.lower() in (".jpg", ".jpeg"))
            else:
                out[c] = 0
        return out

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            cfg = dict(self._cfg)
            remaining = 0
            if self._burst_active and self._burst_ends_ms:
                remaining = max(0, self._burst_ends_ms - int(time.time() * 1000))
            return {
                "train_preview": self._preview_active,
                "train_burst": self._burst_active,
                "train_burst_class": self._burst_class,
                "train_burst_saved": self._burst_saved,
                "train_burst_remaining_ms": remaining,
                "train_cfg": cfg,
                "train_counts": self.counts(),
                "train_est_images": int(round(float(cfg["duration_s"]) * float(cfg["fps"]))),
                "train_error": self._error,
                "train_model": self.model_status(),
            }

    def get_jpeg(self) -> Optional[bytes]:
        with self._lock:
            return self._jpeg

    def start_preview(self) -> None:
        if self._preview_active:
            return
        if self._ensure_camera_free:
            self._ensure_camera_free()
        self._stop_preview.clear()
        self._error = None
        self._preview_thread = threading.Thread(
            target=self._preview_loop, name="train-preview", daemon=True
        )
        self._preview_thread.start()
        # Wait briefly for camera open or error
        for _ in range(40):
            if self._preview_active or self._error:
                break
            time.sleep(0.05)
        if self._error and not self._preview_active:
            raise RuntimeError(self._error)
        self._on_log("OK,TRAIN,PREVIEW,ON")

    def stop_preview(self) -> None:
        self.stop_burst()
        self._stop_preview.set()
        t = self._preview_thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=4.0)
        self._preview_thread = None
        self._preview_active = False
        with self._lock:
            self._jpeg = None
            self._last_rgb = None
        self._on_log("OK,TRAIN,PREVIEW,OFF")

    def start_burst(self) -> dict[str, Any]:
        if not self._preview_active:
            raise RuntimeError("Start Train preview first")
        if self._burst_active:
            raise RuntimeError("Burst already running")
        with self._lock:
            cfg = dict(self._cfg)
        class_name = str(cfg["class_name"])
        self._data_dir.joinpath(class_name).mkdir(parents=True, exist_ok=True)
        self._stop_burst.clear()
        self._burst_saved = 0
        self._burst_class = class_name
        duration_ms = int(cfg["duration_s"]) * 1000
        self._burst_ends_ms = int(time.time() * 1000) + duration_ms
        self._burst_thread = threading.Thread(
            target=self._burst_loop,
            args=(class_name, float(cfg["duration_s"]), float(cfg["fps"]), int(cfg["jpeg_quality"])),
            name="train-burst",
            daemon=True,
        )
        self._burst_active = True
        self._burst_thread.start()
        self._on_log(f"OK,TRAIN,BURST,START,{class_name},{cfg['duration_s']}s,{cfg['fps']}fps")
        return {
            "class_name": class_name,
            "duration_s": cfg["duration_s"],
            "fps": cfg["fps"],
            "est_images": int(round(float(cfg["duration_s"]) * float(cfg["fps"]))),
        }

    def stop_burst(self) -> None:
        if not self._burst_active:
            return
        self._stop_burst.set()
        t = self._burst_thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=3.0)
        self._burst_thread = None
        self._burst_active = False
        self._burst_ends_ms = 0
        self._on_log(f"OK,TRAIN,BURST,STOP,{self._burst_class},{self._burst_saved}")

    def capture_one(self) -> dict[str, Any]:
        if not self._preview_active:
            raise RuntimeError("Start Train preview first")
        with self._lock:
            rgb = None if self._last_rgb is None else self._last_rgb.copy()
            q = int(self._cfg["jpeg_quality"])
            class_name = str(self._cfg["class_name"])
        if rgb is None:
            raise RuntimeError("No frame yet — wait for preview")
        path = self._save_jpeg(rgb, class_name, q)
        self._on_log(f"OK,TRAIN,CAPTURE,{class_name},{path.name}")
        return {"path": str(path), "class_name": class_name, "counts": self.counts()}

    def clear_class(self, class_name: str) -> dict[str, int]:
        matched = self.resolve_class(class_name)
        d = self._data_dir / matched
        if d.is_dir():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)
        self._on_log(f"OK,TRAIN,CLEAR,{matched}")
        return self.counts()

    def clear_all(self) -> dict[str, int]:
        if self._data_dir.is_dir():
            shutil.rmtree(self._data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        for c in TRAIN_CLASSES:
            (self._data_dir / c).mkdir(parents=True, exist_ok=True)
        self._on_log("OK,TRAIN,CLEAR,ALL")
        return self.counts()

    def resolve_class(self, class_name: str) -> str:
        for c in TRAIN_CLASSES:
            if c.lower() == class_name.strip().lower():
                return c
        raise ValueError(f"class_name must be one of {TRAIN_CLASSES}")

    def class_zip_bytes(self, class_name: str) -> bytes:
        """Zip images for one class (folder name = class for Teachable Machine upload)."""
        matched = self.resolve_class(class_name)
        d = self._data_dir / matched
        files = []
        if d.is_dir():
            files = sorted(
                p for p in d.iterdir() if p.suffix.lower() in (".jpg", ".jpeg")
            )
        if not files:
            raise RuntimeError(f"No images for class {matched}")
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in files:
                # Flat names inside zip so TM "upload folder" still works after unzip
                zf.write(p, arcname=f"{matched}/{p.name}")
        return buf.getvalue()

    def dataset_zip_bytes(self) -> bytes:
        counts = self.counts()
        if sum(counts.values()) == 0:
            raise RuntimeError("No training images yet")
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for c in TRAIN_CLASSES:
                d = self._data_dir / c
                if not d.is_dir():
                    continue
                for p in sorted(d.iterdir()):
                    if p.suffix.lower() in (".jpg", ".jpeg"):
                        zf.write(p, arcname=f"{c}/{p.name}")
        return buf.getvalue()

    def model_status(self) -> dict[str, Any]:
        model_path = self._model_dir / "model.tflite"
        labels_path = self._model_dir / "labels.txt"
        labels: list[str] = []
        if labels_path.is_file():
            labels = [
                ln.strip()
                for ln in labels_path.read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
            # TM labels.txt often "0 label" or just "label"
            cleaned = []
            for ln in labels:
                parts = ln.split(maxsplit=1)
                if len(parts) == 2 and parts[0].isdigit():
                    cleaned.append(parts[1])
                else:
                    cleaned.append(ln)
            labels = cleaned
        unknown = [lb for lb in labels if lb.lower() not in KNOWN_LABEL_HINTS]
        return {
            "model_present": model_path.is_file(),
            "labels_present": labels_path.is_file(),
            "labels": labels,
            "unknown_labels": unknown,
            "model_dir": str(self._model_dir),
        }

    def install_model_zip(self, raw: bytes) -> dict[str, Any]:
        """Install Teachable Machine quantized TFLite zip → model.tflite + labels.txt."""
        self._model_dir.mkdir(parents=True, exist_ok=True)
        archives = self._model_dir / "archives"
        archives.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup = archives / f"upload_{stamp}"
        backup.mkdir(parents=True, exist_ok=True)

        for name in ("model.tflite", "labels.txt"):
            src = self._model_dir / name
            if src.is_file():
                shutil.copy2(src, backup / name)

        with zipfile.ZipFile(BytesIO(raw), "r") as zf:
            names = zf.namelist()
            model_member = _find_zip_member(names, "model.tflite")
            labels_member = _find_zip_member(names, "labels.txt")
            if not model_member:
                raise RuntimeError("Zip missing model.tflite (export Tensorflow Lite Quantized)")
            if not labels_member:
                raise RuntimeError("Zip missing labels.txt")
            model_bytes = zf.read(model_member)
            labels_bytes = zf.read(labels_member)

        (self._model_dir / "model.tflite").write_bytes(model_bytes)
        (self._model_dir / "labels.txt").write_bytes(labels_bytes)
        status = self.model_status()
        self._on_log(
            f"OK,TRAIN,MODEL,INSTALL,labels={','.join(status['labels'])},backup={backup.name}"
        )
        return {"backup": str(backup), **status}

    def _save_jpeg(self, rgb: np.ndarray, class_name: str, quality: int) -> Path:
        dest_dir = self._data_dir / class_name
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        path = dest_dir / f"{class_name}_{stamp}.jpg"
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        if not ok:
            raise RuntimeError("JPEG encode failed")
        path.write_bytes(buf.tobytes())
        return path

    def _preview_loop(self) -> None:
        picam2 = None
        try:
            from picamera2 import Picamera2

            with self._lock:
                w = int(self._cfg["frame_width"])
                h = int(self._cfg["frame_height"])
            picam2 = Picamera2()
            config = picam2.create_preview_configuration(
                main={"size": (w, h), "format": "RGB888"}
            )
            picam2.configure(config)
            picam2.start()
            time.sleep(0.35)
            self._picam2 = picam2
            self._preview_active = True
            self._error = None

            while not self._stop_preview.is_set():
                frame = picam2.capture_array()
                with self._lock:
                    self._last_rgb = frame
                    q = int(self._cfg["jpeg_quality"])
                    burst = self._burst_active
                    bclass = self._burst_class
                    saved = self._burst_saved
                    rem = 0
                    if self._burst_ends_ms:
                        rem = max(0, self._burst_ends_ms - int(time.time() * 1000))
                bgr = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
                if burst:
                    cv2.putText(
                        bgr,
                        f"RECORD {bclass}  {saved} imgs  {rem/1000:.1f}s",
                        (10, 28),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.7,
                        (0, 0, 255),
                        2,
                    )
                else:
                    cv2.putText(
                        bgr,
                        "Train preview",
                        (10, 28),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.7,
                        (0, 220, 220),
                        2,
                    )
                ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), q])
                if ok:
                    with self._lock:
                        self._jpeg = buf.tobytes()
                time.sleep(0.03)
        except Exception as exc:
            self._error = str(exc)
            self._on_log(f"ERR,TRAIN,PREVIEW,{exc}")
        finally:
            self._preview_active = False
            self._picam2 = None
            if picam2 is not None:
                try:
                    picam2.stop()
                except Exception:
                    pass
                try:
                    picam2.close()
                except Exception:
                    pass

    def _burst_loop(
        self, class_name: str, duration_s: float, fps: float, jpeg_quality: int
    ) -> None:
        interval = 1.0 / max(0.1, float(fps))
        end = time.time() + float(duration_s)
        try:
            while not self._stop_burst.is_set() and time.time() < end:
                t0 = time.time()
                with self._lock:
                    rgb = None if self._last_rgb is None else self._last_rgb.copy()
                if rgb is not None:
                    self._save_jpeg(rgb, class_name, jpeg_quality)
                    self._burst_saved += 1
                sleep_for = interval - (time.time() - t0)
                if sleep_for > 0:
                    if self._stop_burst.wait(sleep_for):
                        break
        finally:
            self._burst_active = False
            self._burst_ends_ms = 0
            self._on_log(f"OK,TRAIN,BURST,DONE,{class_name},{self._burst_saved}")


def _find_zip_member(names: list[str], filename: str) -> Optional[str]:
    lower = filename.lower()
    # Prefer exact basename match at any depth; skip directories / macOS junk
    candidates = [
        n
        for n in names
        if not n.endswith("/")
        and Path(n).name.lower() == lower
        and "__macosx" not in n.lower()
    ]
    if not candidates:
        return None
    # Prefer shallowest path
    candidates.sort(key=lambda n: n.count("/"))
    return candidates[0]
