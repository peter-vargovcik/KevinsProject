# Turn / hazard indicator wiring (RP2040)

Standard discrete LEDs driven by `BT_project_v5` (active-high, 3.3 V GPIO).

## Pin map

Already used elsewhere: GP2/3 RC in, GP4/5 servo/ESC, GP8/9/14–17 sonar, GP12/13 UART to Pi.

| Pin | Lamps | Path |
|-----|-------|------|
| GP6 | Left front (LF) + left rear (LR) | each: GP6 → 220 Ω → LED(+) → LED(−) → GND |
| GP7 | Right front (RF) + right rear (RR) | each: GP7 → 220 Ω → LED(+) → LED(−) → GND |
| GND | all four | common with RP2040 |

## Electrical

- **Standard LEDs** only (not WS2812 / addressable).
- **One series resistor per LED** (default **220 Ω**; 100–330 Ω OK). Do **not** share one resistor across two paralleled LEDs.
- Anode toward GPIO (through resistor), cathode to GND.
- Amber/yellow preferred for turn/hazard look; any colour is fine electrically.
- Two LEDs per GPIO is within RP2040 drive if ~5–10 mA each with 220 Ω.

## Behaviour (firmware)

- Non-blocking `millis()` blink — no `delay()`.
- Serial: `INDICATOR,LEFT|RIGHT|HAZARD|OFF`, `INDICATOR,?`, `INDICATOR,CFG?`, `INDICATOR,SET,…`
- Auto (default on): blink left/right after steer hold while moving, or sooner when stopped and steering.
- Dashboard **Indicators** tab + Detection **Emergency indicators** policy (`HAZARD` / `SIDE` / `OFF` / `KEEP`).

## Power / safety

- Common ground with RP2040 / BEC.
- Confirm polarity and resistor before first power-up.
