# Project context — Wrong-way arrow + RC pull-over

Updated: **2026-12-18**.

## Goal

1. Detect directional arrows with a CSI camera (wrong-way → LED alert / emergency).
2. RP2040 RC car control from Pi UART; **PULLOVER** (sonar), **GRADSTOP**, **TIMEDPULL**, and **turn/hazard indicators**.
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
| Capped ground speed | **~0.374 m/s** at current forward throttle cap (measured / lab value) |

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

Docs: [docs/Indicators_Wiring.md](docs/Indicators_Wiring.md).

## Emergencies (Detection + manoeuvre tabs)

| Mode | Behaviour |
|------|-----------|
| **GRADSTOP** | Linear throttle ramp → neutral over `duration_ms` (default 2500), then latched STOP. Dashboard **Grad stop** tab. At 0.374 m/s over 2.5 s → ~0.15 m/s² mean decel, ~0.47 m ideal stop distance. |
| **PULLOVER** | Closed-loop sonar LEFT/RIGHT. Front stop default 40 cm. Missing front echo fail-closed (`BLIND`). |
| **TIMEDPULL** | Open-loop creep → turn → straighten → latched STOP; optional sonar interrupt (any F/L/R under `interrupt_cm`, default 10 cm, toggleable). Blind sensors abort with `ERR,TIMEDPULL,BLIND`. Dashboard **Timed pull** tab. |

Indicators policy on emergency: `HAZARD` (default) / `SIDE` / `OFF` / `KEEP`.

Settings: `data/dashboard_settings.json` on Pi (example in repo); load at `sonar-debug` boot; save on Apply. Includes `sonar_safety` (`blind_ms`, `hold_ms`, `spike_cm`, `slow_cm`, `slow_pct`, `ping_gap_ms`).

## Status 2026-12-19

- [x] HC-SR04 fail-closed filter + blind watchdog; default front stop 40 cm
- [x] Dashboard cards: description, slider, number box; sonar-safety knobs on Sonar / Pullover / Timed pull
- [x] Plots tab: configurable live traces for monitoring, debugging, and health check
- [x] Sonar hold covers the 3-sensor ping cycle; repeated close approaches are no longer locked out by spike reject

## Status 2026-12-18

- [x] PULLOVER LEFT/RIGHT + runtime CFG over UART
- [x] GRADSTOP default wrong-way emergency + **Grad stop** dashboard tab (duration Apply/Reload)
- [x] TIMEDPULL + optional sonar interrupt; Detection third emergency mode
- [x] Indicators GP6/GP7 + Indicators tab + emergency indicator policy
- [x] Global `dashboard_settings.json` for detection / pullover / timed_pull / gradual_stop / indicator / drive
- [x] Flask tabs: sonar, plots, pullover, timed pull, grad stop, detection, indicators, train, drive, log
- [x] Hostname `kevin-car.local`; Galaxy hotspot DHCP
- [ ] End-to-end front-collision pullover with reliable reflections
- [ ] Physical LED harness verify (GP6/GP7 + 220 Ω per lamp)
- [ ] Bench-tune timed-pull phase times/powers with wheels lifted

## Resume next

1. Wire indicator LEDs; verify Left/Right/Hazards/Off on dashboard
2. Tune TIMEDPULL creep/turn/straight and GRADSTOP duration on the car
3. SSH: `ssh -i $env:USERPROFILE\.ssh\id_ed25519_pi -o IdentitiesOnly=yes -4 pi@kevin-car.local`
4. UI: http://kevin-car.local:8088/ · `sudo systemctl status sonar-debug`
5. Flash: arduino-cli FQBN `rp2040:rp2040:generic:boot2=boot2_generic_03h_4_padded_checksum`

## Key commands

```powershell
ssh -i $env:USERPROFILE\.ssh\id_ed25519_pi -o IdentitiesOnly=yes -4 pi@kevin-car.local
# http://kevin-car.local:8088/
```

```text
GRADSTOP | GRADSTOP,CFG? | GRADSTOP,SET,DURATION,2500
TIMEDPULL,LEFT | RIGHT | ABORT | CFG?
PULLOVER,LEFT | RIGHT | ABORT
INDICATOR,LEFT | RIGHT | HAZARD | OFF
SONAR,ON | SONAR,OFF
```
