# Teachable Machine model (active)

Runtime files (used by Flask detection / `live_arrow_tflite.py`):

- `model.tflite` — **quantized** export (from Teachable Machine Tensorflow Lite → Quantized)
- `labels.txt` — class names as exported with that model

## Current classes → app status

| Model label | App status |
|-------------|------------|
| `frwrd`     | correct    |
| `rvrs`      | wrong      |
| `Contrl`    | none       |

Zip archives and previous uploads live under `archives/` (not loaded at runtime). Dashboard uploads land in `archives/upload_<timestamp>/`.

## Train from the Pi camera (recommended)

Use the car’s CSI camera so training matches the vehicle angle. Flow:

1. Open the dashboard `http://<pi-ip>:8088/` → **Train** tab.
2. **Start preview** (disarms Detection if needed — only one owner of the CSI camera).
3. For each class (`frwrd` / `rvrs` / `Contrl`): set duration / fps / JPEG quality → **Apply burst cfg** → **Record burst**. Vary distance and angle slightly during the burst.
4. **Download frwrd / rvrs / Contrl** (per-class zips) or **Download all classes**.
5. On a laptop, open [Teachable Machine — Image](https://teachablemachine.withgoogle.com/train/image).
6. Create **exactly** three classes named **`frwrd`**, **`rvrs`**, **`Contrl`**.
7. For each class: unzip if needed → **Upload** that folder (do **not** use the laptop webcam).
8. **Train Model** → Export → **Tensorflow Lite** → **Quantized** → download the zip.
9. Back on the Train tab: **Upload model to Pi**. Installs `model.tflite` + `labels.txt`, backs up the previous pair, and disarms detection.
10. **Detection** tab → **Arm detection**. Confirm predictions; wrong-way still drives auto-pullover.

If you change class names, update mapping in `src/detection_worker.py` (`normalize_status`). Unknown labels fall through to `none`.

## Manual export / replace (laptop → SCP)

1. Train in [Teachable Machine](https://teachablemachine.withgoogle.com/train/image).
2. Export **TensorFlow Lite → Quantized**.
3. Replace `model.tflite` + `labels.txt` here (or use the Train tab upload).
4. Deploy to the Pi: `~/KevinsProject/models/teachable/`.
5. Restart `sonar-debug` or disarm then re-arm detection.
