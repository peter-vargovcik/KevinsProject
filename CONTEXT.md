# Project context — Wrong-way arrow + RC pull-over

Updated: **2026-12-18**.

## Goal

1. Detect directional arrows with a CSI camera (wrong-way → LED alert / emergency).
2. RP2040 RC car control from Pi UART; **pull-over**, **GRADSTOP**, **TIMEDPULL**, and **turn/hazard indicators**.
3. Global dashboard settings JSON on the Pi for all configurables.

## Hardware / access

| Item | Detail |
|------|--------|
| Pi | Raspberry Pi 4, hostname **`kevin-car`** · mDNS `kevin-car.local` · home Wi‑Fi also `192.168.1.152` |
| SSH | `%USERPROFILE%\.ssh\id_ed25519_pi` · prefer `ssh -4 … pi@kevin-car.local` |
| Project on Pi | `/home/pi/KevinsProject` · venv `~/arrow-env` |
| Dashboard | http://kevin-car.local:8088/ · systemd `sonar-debug` |
| RP2040 | Generic RP2040, USB **COM4**, Boot Stage 2 **Generic SPI /4** |
| Firmware | `Documents\Arduino\BT_project_v5\` (= repo `firmware/BT_project_v5/`) |
| GitHub | https://github.com/peter-vargovcik/KevinsProject.git (`main`) |

## Sonar pins

ECHO via **dual 10 kΩ** divider. VCC=5 V, GND common.

| Sensor | TRIG | ECHO |
|--------|------|------|
| Front | GP14 | GP15 |
| Left | GP8 | GP9 |
| Right | GP16 | GP17 |

## Turn / hazard indicators (standard LEDs)

| Pin | Lamps | Path |
|-----|-------|------|
| GP6 | LF + LR | each: GP6 → 220 Ω → LED(+) → GND |
| GP7 | RF + RR | each: GP7 → 220 Ω → LED(+) → GND |

Docs: [docs/Indicators_Wiring.md](docs/Indicators_Wiring.md). Non-blocking `millis()` blink; UART `INDICATOR,…`; steer-hold / stopped-steer auto; dashboard **Indicators** tab; Detection **Emergency indicators** policy (`HAZARD` default / `SIDE` / `OFF` / `KEEP`).

## Status 2026-12-17

- [x] PULLOVER LEFT/RIGHT + runtime CFG over UART
- [x] GRADSTOP default wrong-way emergency (ramp → latched STOP; `RESET` to clear)
- [x] Flask console: sonar, pullover, detection, train, drive, **indicators**, log
- [x] Detection: TFLite, G/Y/R status LEDs, emergency action radio + emergency indicators policy
- [x] Train tab: CSI burst capture → Teachable Machine → model zip deploy
- [x] Hostname / hotspot: `kevin-car.local` + Avahi; Galaxy hotspot DHCP
- [x] Indicators firmware flashed (COM4); Pi deployed; `smoke_indicators.sh` OK
- [x] TIMEDPULL open-loop emergency + optional sonar interrupt; global `data/dashboard_settings.json`
- [ ] End-to-end front-collision pullover with reliable reflections
- [ ] Physical LED harness verify (GP6/GP7 + 220 Ω per lamp)
- [ ] Bench-tune timed-pull phase times/powers with wheels lifted

## Resume next

1. Wire four indicator LEDs per [docs/Indicators_Wiring.md](docs/Indicators_Wiring.md); dashboard Indicators Left/Right/Hazards/Off
2. SSH: `ssh -i $env:USERPROFILE\.ssh\id_ed25519_pi -o IdentitiesOnly=yes -4 pi@kevin-car.local`
3. UI: http://kevin-car.local:8088/ · `sudo systemctl status sonar-debug`
4. Flash note: arduino-cli FQBN `rp2040:rp2040:generic:boot2=boot2_generic_03h_4_padded_checksum` (CLI under Arduino IDE `resources\app\lib\backend\resources\`)

## Key commands

```powershell
ssh -i $env:USERPROFILE\.ssh\id_ed25519_pi -o IdentitiesOnly=yes -4 pi@kevin-car.local
# http://kevin-car.local:8088/
```

```text
INDICATOR,LEFT | RIGHT | HAZARD | OFF
INDICATOR,? | INDICATOR,CFG?
GRADSTOP | PULLOVER,LEFT | PULLOVER,RIGHT
SONAR,ON | SONAR,OFF
```
