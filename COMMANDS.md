# Pi commands

Host: `pi@kevin-car.local` (mDNS, preferred) · home fallback `pi@192.168.1.152` · Galaxy hotspot uses DHCP (no fixed IP)

Student guides (diagrams + dashboard + connection):
- [docs/Student_Project_Guide.pdf](docs/Student_Project_Guide.pdf) — `python scripts/generate_student_guide_pdf.py`
- [docs/Student_Project_Guide.docx](docs/Student_Project_Guide.docx) — `python scripts/generate_student_guide_docx.py`
- [docs/Knowledge_Transfer.pdf](docs/Knowledge_Transfer.pdf) — `python scripts/generate_knowledge_transfer_pdf.py`

### Boot Wi‑Fi chooser

On boot, `wifi-chooser.service` prefers the demo hotspot SSID, else the home/dev SSID. While offline it **blinks red (GPIO20)**. Config on the Pi only: `scripts/pi/wifi-chooser.env` (from `wifi-chooser.env.example`; **not in git**).

```
sudo systemctl status wifi-chooser
sudo journalctl -u wifi-chooser -n 50 --no-pager
```  
Project: `/home/pi/KevinsProject`  
Preview (if streaming): http://192.168.1.152:8080/

---

## Connect (from WSL)

```
ssh -i /mnt/c/Users/peter/.ssh/id_ed25519_pi -o IdentitiesOnly=yes pi@kevin-car.local
```

Then on the Pi:

```
cd ~/KevinsProject
source ~/arrow-env/bin/activate
```

---

## Heartbeat / status

```
ping kevin-car.local
```

On the Pi after SSH:

```
hostname
uptime
date
```

```
pgrep -af live_arrow_tflite.py
```

```
pgrep -af live_arrow_leds.py
```

```
ss -ltn | grep 8080
```

```
tail -30 /tmp/live_arrow_tflite.log
```

```
tail -f /tmp/live_arrow_tflite.log
```

```
rpicam-hello --list-cameras
```

---

## Kill scripts

```
pkill -f live_arrow_tflite.py
```

```
pkill -f live_arrow_leds.py
```

```
pkill -f main.py
```

Force kill if GPIO stays busy:

```
pkill -9 -f live_arrow_tflite.py
pkill -9 -f live_arrow_leds.py
pkill -9 -f main.py
```

---

## Start TFLite (Teachable Machine)

No video stream (better for headless):

```
cd ~/KevinsProject
source ~/arrow-env/bin/activate
python src/live_arrow_tflite.py
```

With video stream:

```
cd ~/KevinsProject
source ~/arrow-env/bin/activate
python src/live_arrow_tflite.py --stream
```

Or use the helper script (starts with stream):

```
bash ~/KevinsProject/scripts/run_live_tflite.sh
```

Restart:

```
pkill -f live_arrow_tflite.py
cd ~/KevinsProject
source ~/arrow-env/bin/activate
python src/live_arrow_tflite.py
```

---

## Start OpenCV contrast + LEDs

```
cd ~/KevinsProject
source ~/arrow-env/bin/activate
python src/live_arrow_leds.py --stream
```

Or:

```
bash ~/KevinsProject/scripts/run_live_leds.sh
```

---

## Sync rule (laptop ↔ Pi)

**This laptop is the source of truth.** Anything that goes onto the Pi must also exist here under `C:\Users\peter\Cursor\KevinsProject`. Prefer editing on the laptop, then deploy. If you edit on the Pi, pull back immediately.

Deploy (laptop → Pi) from PowerShell:

```
.\scripts\deploy.ps1 -PiHost 192.168.1.152 -PiUser pi
```

Pull (Pi → laptop) after on-device edits:

```
.\scripts\pull_from_pi.ps1
```

## Deploy from WSL (laptop → Pi)

Copy code and model:

```
cd /mnt/c/Users/peter/Cursor/KevinsProject
scp -i /mnt/c/Users/peter/.ssh/id_ed25519_pi -o IdentitiesOnly=yes -r src scripts models docs COMMANDS.md PI.md CONTEXT.md requirements-pi.txt README.md pi@192.168.1.152:~/KevinsProject/
```

Pull from Pi (WSL):

```
cd /mnt/c/Users/peter/Cursor/KevinsProject
scp -i /mnt/c/Users/peter/.ssh/id_ed25519_pi -o IdentitiesOnly=yes -r pi@192.168.1.152:~/KevinsProject/src pi@192.168.1.152:~/KevinsProject/scripts pi@192.168.1.152:~/KevinsProject/models .
```

Copy model only:

```
cd /mnt/c/Users/peter/Cursor/KevinsProject
scp -i /mnt/c/Users/peter/.ssh/id_ed25519_pi -o IdentitiesOnly=yes models/teachable/model.tflite models/teachable/labels.txt pi@192.168.1.152:~/KevinsProject/models/teachable/
```

---

## Camera

```
rpicam-hello --list-cameras
rpicam-still -n -o /tmp/test.jpg
```

---

## Power

```
sudo reboot
```

```
sudo shutdown -h now
```

---

## RP2040 UART (comms test + telemetry)

Wiring: Pi GPIO14 TX → RP2040 GP13 RX; RP2040 GP12 TX → Pi GPIO15 RX; common GND.  
Device: `/dev/serial0` at 115200.

Enable UART once (then reboot):

```
sudo raspi-config
```

Interface Options → Serial → login shell **No**, serial hardware **Yes**.

```
ls -l /dev/serial0
```

Install and test (on the Pi):

```
cd ~/KevinsProject
source ~/arrow-env/bin/activate
pip install pyserial
python src/run_telemetry.py
python src/test_rp2040_uart.py --ping
python src/test_rp2040_uart.py --status
python src/test_rp2040_uart.py --monitor
python src/test_rp2040_uart.py
```

`run_telemetry.py` needs no arguments — prints STATUS every 0.5 s.

Takeover test (Pi AUTO → forward 20% + right 70% for 2 s → MANUAL, caps restored):

```
python src/test_takeover.py
```

Keep wheels lifted for first runs. Transmitter on with live RC (Pi seizes control; sticks need not be centered).

## Pull-over (BT_project_v5 + HC-SR04)

Wiring: [docs/HC_SR04_Wiring.md](docs/HC_SR04_Wiring.md) (Front GP14/15, Left GP8/9, Right GP16/17).  
Plan PDF: [docs/RP2040_PullOver_Plan.pdf](docs/RP2040_PullOver_Plan.pdf).

On the Pi (after sensors are fitted):

```
cd ~/KevinsProject
source ~/arrow-env/bin/activate
python src/test_pullover.py
python src/test_pullover.py right
python src/test_pullover.py left
```

### RC test console (Flask Wi‑Fi UI)

Browser: `http://kevin-car.local:8088/` (home fallback `http://192.168.1.152:8088/`)

- Live STATUS + sonar gauges (`SONAR,ON` / `OFF`)
- **Plots** tab — live traces of sonar, drive, status, detection, and indicators. Presets: Monitoring / Debugging / Health check. Window 10 s–5 min, overlay or split, pause / clear / CSV. View settings persist in dashboard JSON (`/api/plots/history`, `/api/plots/cfg`).
- Pull-over LEFT / RIGHT / ABORT
- Pullover params (SIDE/BAND/FRONT/CREEP/STEER/STABLE/TIMEOUT) via `PULLOVER,SET` / `CFG?`
- Sonar safety (shared): `BLIND_MS` 200, `HOLD_MS` 250, `SPIKE_CM` 40, `SLOW_CM` 20, `SLOW_PCT` 50, `PING_GAP_MS` 60. Front stop default **40 cm**. Missing echoes fail closed (`ERR,PULLOVER,BLIND` / `ERR,TIMEDPULL,BLIND`). A repeated new distance is accepted even if the jump is larger than `SPIKE_CM`.
- Dashboard configurables are cards with a description, slider, and number box
- **Detection arm** → CSI + quantized TFLite; consecutive `wrong` → **auto emergency** (default **GRADSTOP**; dashboard can select Pullover instead)
- Armed-only MJPEG preview (`/api/detection/mjpeg`)
- **GRADSTOP** — RP2040 ramps throttle to neutral then latches STOP (`RESET` to clear). UART: `GRADSTOP` / `GRADSTOP,ABORT` / `GRADSTOP,CFG?` / `GRADSTOP,SET,DURATION,2500`
- **Indicators** tab — Left / Right / Hazards / Off + auto hold/blink tunables (RP2040 GP6/GP7). Detection **Emergency indicators**: HAZARD (default) / SIDE / OFF / KEEP
- **Timed pull** — open-loop LEFT/RIGHT emergency (creep→turn→straighten→latched STOP); optional sonar interrupt (default on). Detection mode `TIMED_PULL`
- **Grad stop** tab — ramp duration configurable + run/abort (`GRADSTOP`); same manoeuvre as Detection gradual stop; persisted in dashboard JSON
- **Global dashboard JSON** — `/home/pi/KevinsProject/data/dashboard_settings.json` persists all Apply settings across restarts
- Wiring: [docs/Indicators_Wiring.md](docs/Indicators_Wiring.md)
- **Train tab** → CSI live preview + configurable burst capture → **Download frwrd/rvrs/Contrl** (or all) → Teachable Machine on laptop → **Upload model to Pi** (`/api/train/dataset/<class>.zip`, `/api/train/model/upload`)
- Virtual joystick (Pi control ON → AUTO + capped DRIVE pulses)
- Throttle caps default **25%**; joystick pulse ms
- STOP / RESET / MANUAL / **Power off Pi** (confirm → `sudo shutdown -h now`)

**Retrain model (vehicle camera angle):** Train tab → Start preview → Record burst per class (`frwrd` / `rvrs` / `Contrl`) → Download dataset zip → train at https://teachablemachine.withgoogle.com/train/image (upload folders, export **TFLite Quantized**) → Upload model zip on Train tab → Detection → Arm. Details: `models/teachable/README.md`.

**LEDs (owned by `sonar-debug`):** green GPIO21 = ready (UART+UI), yellow GPIO16 = detection armed, red GPIO20 = wrong streak / pullover. Do not run `live_arrow_*` at the same time (GPIO busy).

UART (examples):

```
PULLOVER,CFG?
PULLOVER,SET,SIDE,15
PULLOVER,SET,FRONT,40
PULLOVER,SET,BLIND_MS,200
PULLOVER,SET,HOLD_MS,250
PULLOVER,SET,SPIKE_CM,40
PULLOVER,SET,SLOW_CM,20
PULLOVER,SET,SLOW_PCT,50
PULLOVER,SET,PING_GAP_MS,60
PULLOVER,SET,STABLE,800
GRADSTOP,CFG?
GRADSTOP,SET,DURATION,2500
GRADSTOP
INDICATOR,LEFT
INDICATOR,HAZARD
INDICATOR,OFF
INDICATOR,?
INDICATOR,CFG?
INDICATOR,SET,HOLD,2000
INDICATOR,SET,STOPPED_HOLD,500
INDICATOR,SET,BLINK,400
INDICATOR,SET,AUTO,1
TIMEDPULL,LEFT
TIMEDPULL,RIGHT
TIMEDPULL,ABORT
TIMEDPULL,CFG?
TIMEDPULL,SET,SONAR,1
TIMEDPULL,SET,INTERRUPT_CM,10
```

**Start on boot** (systemd + 60 s health watchdog):

```
cd ~/KevinsProject
bash scripts/pi/install_sonar_debug_service.sh
sudo systemctl status sonar-debug
curl -s http://127.0.0.1:8088/api/health
```

After updating the UI script on the Pi:

```
sudo systemctl restart sonar-debug
```

CLI one-shot (3 s): firmware also accepts `SONAR?`. Continuous: `SONAR,ON` / `SONAR,OFF`.

Firmware sketch: `firmware/BT_project_v5/` (also under `Documents\Arduino\BT_project_v5\`).
`--monitor` and the interactive menu print every RX line plus a parsed STATUS dashboard.

Keep wheels lifted for early tests. Use `stop` if needed.

---

## Notes

- LEDs: green GPIO21 = console ready, yellow GPIO16 = detection armed, red GPIO20 = wrong/emergency
- Wrong-way default emergency: **GRADSTOP** (latched STOP at end → `RESET`); switch to Pullover on Detection tab if preferred
- Emergency indicators default **HAZARD**; change on Detection tab (SIDE / OFF / KEEP)
- Model: quantized `~/KevinsProject/models/teachable/model.tflite` + `labels.txt` (`frwrd`→correct, `rvrs`→wrong, `Contrl`→none); Train tab uploads backup under `models/teachable/archives/upload_*`
- Train images on Pi: `~/KevinsProject/data/train/<class>/` (CSI exclusive vs Detection)
- One-time TFLite install: `pip install ai-edge-litert`
- One-time UART client: `pip install pyserial`
- If you see `GPIO busy`, force kill, wait a few seconds, start again
