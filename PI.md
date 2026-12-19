# Raspberry Pi connection

SSH / kill / heartbeat cheat sheet: [COMMANDS.md](COMMANDS.md)  
Full session notes: see [CONTEXT.md](CONTEXT.md).

| Item | Value |
|------|--------|
| Board | **Raspberry Pi 4 Model B** |
| Host | `kevin-car.local` (mDNS) · home Wi‑Fi also `192.168.1.152` (static) |
| User | `pi` |
| Project | `/home/pi/KevinsProject` |
| Venv | `~/arrow-env` |
| Camera | OV5647 CSI (ribbon) |
| LEDs | green BCM21, yellow BCM16, red BCM20 |
| Turn indicators | RP2040 GP6 (LF+LR), GP7 (RF+RR); see `docs/Indicators_Wiring.md` |
| Debug stream | http://kevin-car.local:8080/ (main) / :8081 (test) |
| SSH key (laptop) | `%USERPROFILE%\.ssh\id_ed25519_pi` |

Gateway / DNS: `192.168.1.254`  
Wi‑Fi profile: `eir63498627_5GEXT` (NetworkManager, IPv4 manual)  
Demo hotspot (preferred on boot): SSID `Galaxy A20eFF3F` — PSK only in `scripts/pi/wifi-chooser.env` on the Pi (gitignored)  
Demo hotspot: DHCP (phone assigns the address). Prefer dashboard **http://kevin-car.local:8088/** (Avahi mDNS) — works when the hotspot subnet changes.

## SSH from this laptop

```powershell
ssh -i $env:USERPROFILE\.ssh\id_ed25519_pi -o IdentitiesOnly=yes pi@kevin-car.local
# home fallback: pi@192.168.1.152
```

## Deploy from laptop

```powershell
.\scripts\deploy.ps1 -PiHost 192.168.1.152 -PiUser pi -RemotePath /home/pi/KevinsProject
```

Or with the Python helper:

```powershell
$env:PI_HOST='192.168.1.152'; $env:PI_USER='pi'; $env:PI_KEY="$env:USERPROFILE\.ssh\id_ed25519_pi"
py -3 scripts\ssh_pi.py upload .\src /home/pi/KevinsProject/src
```

## Run detector + MJPEG stream

```bash
bash /home/pi/KevinsProject/scripts/start_stream.sh
```

Then open http://192.168.1.152:8080/ on the laptop.

Manual:

```bash
source ~/arrow-env/bin/activate
cd ~/KevinsProject
python src/main.py --stream
```

Stop:

```bash
pkill -f '/home/pi/KevinsProject/src/main.py'
```

## Teachable Machine (TFLite) + LEDs

Put `model.tflite` and `labels.txt` in `models/teachable/` (see that folder's README). Labels: `frwrd` / `rvrs` / `Contrl` → correct / wrong / none. Retrain from the car CSI via dashboard **Train** tab (burst capture → Teachable Machine on laptop → upload quantized zip).

```bash
source ~/arrow-env/bin/activate
pip install ai-edge-litert   # once (Python 3.13)
bash /home/pi/KevinsProject/scripts/run_live_tflite.sh
```

Or manually:

```bash
cd ~/KevinsProject
python src/live_arrow_tflite.py --stream
```

Stop:

```bash
pkill -f '/home/pi/KevinsProject/src/live_arrow_tflite.py'
```

## RP2040 UART (comms + telemetry)

UART to RP2040: `/dev/serial0` @ 115200 (Pi GPIO14 TX → GP13 RX, GP12 TX → Pi GPIO15 RX, GND).  
Full commands: [COMMANDS.md](COMMANDS.md).

Wrong-way emergency (dashboard Detection tab): default **GRADSTOP** (RP2040 ramps throttle to neutral, then latched STOP — clear with `RESET`). Optional **Pullover** LEFT/RIGHT instead.

Turn / hazard lamps: dashboard **Indicators** tab (`INDICATOR,…` UART). Detection **Emergency indicators** policy (default **HAZARD**): `HAZARD` | `SIDE` | `OFF` | `KEEP`.

Timed pull: Detection **Timed pull** / **Timed pull** tab — open-loop LEFT/RIGHT (`TIMEDPULL,…`). Optional sonar interrupt (default on). Settings persist in `data/dashboard_settings.json` with the rest of the dashboard.

Sonar fail-closed: firmware filters HC-SR04 (median of 3, spike reject, hold last good). Hold covers the round-robin ping cycle so a live sensor does not flicker to `-1`. Spike reject drops a single outlier; a repeated new distance is accepted, including a close approach. If front stays blind past `BLIND_MS` during pull-over, STOP with `ERR,PULLOVER,BLIND`. Timed pull with interrupt on uses the same filter; any blind sensor yields `ERR,TIMEDPULL,BLIND`. Default front stop is **40 cm**. Tune safety knobs on the Sonar / Pullover / Timed pull cards.

Plots: dashboard **Plots** tab records existing live readings every 200 ms (about 5 minutes). Invalid sonar is a gap. Turn sonar ON from that tab to start distance traces. Smoke: `bash scripts/pi/smoke_plots.sh`.

```bash
source ~/arrow-env/bin/activate
pip install pyserial   # once
cd ~/KevinsProject
python src/test_rp2040_uart.py --ping
python src/test_rp2040_uart.py --status
python src/test_rp2040_uart.py --monitor
```

Reusable client: `src/rp2040_uart.py` (for later TFLite integration).

## Camera check

```bash
rpicam-hello --list-cameras
rpicam-still -n -o /tmp/test.jpg
```
