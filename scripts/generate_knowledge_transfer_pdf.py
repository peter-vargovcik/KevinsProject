#!/usr/bin/env python3
"""Generate the student knowledge-transfer handbook for the RC car project."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image as PILImage
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.graphics.widgets.markers import makeMarker
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm, mm
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    Image,
    KeepTogether,
    ListFlowable,
    ListItem,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "Knowledge_Transfer.pdf"
SHOTS = ROOT / "docs" / "kt_screenshots"
PHOTOS = ROOT / "docs"
SLICE_DIR = ROOT / "temp" / "_kt_pdf_slices"
BANNER = PHOTOS / "Wrong-Way Arrow RC Car Dashboard.png"
TEAM_PHOTO = PHOTOS / "the team.jpeg"
CAR_PHOTOS = [PHOTOS / "car01.jpg", PHOTOS / "car02.jpg"]
TEAM_CROP = (0, 484, 738, 1116)  # drop phone screenshot chrome

BG = colors.HexColor("#0c0f12")
PANEL = colors.HexColor("#161b20")
GOLD = colors.HexColor("#c4a35a")
GREEN = colors.HexColor("#3dbe7f")
RED = colors.HexColor("#d4574a")
INK = colors.HexColor("#1c2126")
MUTED = colors.HexColor("#5c6570")
CREAM = colors.HexColor("#f6f1e6")
CARD = colors.HexColor("#eef3f1")
LINE = colors.HexColor("#d5d0c4")
WHITE = colors.white

PAGE_W, PAGE_H = A4
LEFT = 1.5 * cm
RIGHT = 1.5 * cm
TOP = 1.7 * cm
BOTTOM = 1.5 * cm
CONTENT_W = PAGE_W - LEFT - RIGHT


def styles():
    base = getSampleStyleSheet()
    return {
        "h1": ParagraphStyle(
            "H1",
            parent=base["Heading1"],
            fontName="Times-Bold",
            fontSize=16,
            leading=19,
            textColor=BG,
            spaceBefore=12,
            spaceAfter=6,
            borderPadding=0,
        ),
        "h2": ParagraphStyle(
            "H2",
            parent=base["Heading2"],
            fontName="Times-Bold",
            fontSize=12.5,
            leading=15,
            textColor=colors.HexColor("#3d4a3a"),
            spaceBefore=9,
            spaceAfter=4,
        ),
        "h3": ParagraphStyle(
            "H3",
            parent=base["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=13,
            textColor=colors.HexColor("#6a5424"),
            spaceBefore=7,
            spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "B",
            parent=base["Normal"],
            fontName="Times-Roman",
            fontSize=10,
            leading=13.4,
            alignment=TA_JUSTIFY,
            textColor=INK,
            spaceAfter=6,
        ),
        "bullet": ParagraphStyle(
            "Bu",
            parent=base["Normal"],
            fontName="Times-Roman",
            fontSize=10,
            leading=13,
            textColor=INK,
        ),
        "caption": ParagraphStyle(
            "C",
            parent=base["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=8.2,
            leading=10.5,
            textColor=MUTED,
            alignment=TA_CENTER,
            spaceBefore=2,
            spaceAfter=9,
        ),
        "toc": ParagraphStyle(
            "TOC",
            parent=base["Normal"],
            fontName="Times-Roman",
            fontSize=11,
            leading=16,
            textColor=INK,
        ),
        "callout": ParagraphStyle(
            "Co",
            parent=base["Normal"],
            fontName="Times-Roman",
            fontSize=9.6,
            leading=12.6,
            textColor=INK,
        ),
        "th": ParagraphStyle(
            "TH",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.2,
            leading=10.5,
            textColor=WHITE,
        ),
        "td": ParagraphStyle(
            "TD",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.2,
            leading=10.6,
            textColor=INK,
        ),
        "small": ParagraphStyle(
            "SM",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.4,
            leading=11,
            textColor=MUTED,
            alignment=TA_CENTER,
        ),
    }


ST = styles()


def P(text: str, style="body"):
    return Paragraph(text, ST[style])


def bullets(items: list[str]) -> ListFlowable:
    return ListFlowable(
        [ListItem(Paragraph(i, ST["bullet"]), leftIndent=8, value="•") for i in items],
        bulletType="bullet",
        start="•",
        leftIndent=14,
        spaceBefore=1,
        spaceAfter=7,
    )


def numbered(items: list[str]) -> ListFlowable:
    return ListFlowable(
        [ListItem(Paragraph(i, ST["bullet"]), leftIndent=10) for i in items],
        bulletType="1",
        leftIndent=16,
        spaceBefore=1,
        spaceAfter=7,
    )


def callout(text: str, kind="warn"):
    fill = colors.HexColor("#fff4d6") if kind == "warn" else colors.HexColor("#e5f6ec")
    edge = GOLD if kind == "warn" else GREEN
    inner = Paragraph(text, ST["callout"])
    t = Table([[inner]], colWidths=[CONTENT_W])
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), fill),
                ("BOX", (0, 0), (-1, -1), 1.2, edge),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return KeepTogether([Spacer(1, 3), t, Spacer(1, 8)])


def table(rows, col_widths):
    data = []
    for r_i, row in enumerate(rows):
        style = ST["th"] if r_i == 0 else ST["td"]
        data.append([Paragraph(str(c), style) for c in row])
    t = Table(data, colWidths=col_widths, hAlign="LEFT", repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), BG),
                ("TEXTCOLOR", (0, 0), (-1, 0), WHITE),
                ("BACKGROUND", (0, 1), (-1, -1), WHITE),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, CREAM]),
                ("GRID", (0, 0), (-1, -1), 0.3, LINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return t


def _box(d, x, y, w, h, text, fill=PANEL, edge=GOLD, text_color=CREAM, size=7.5):
    d.add(Rect(x, y, w, h, fillColor=fill, strokeColor=edge, strokeWidth=1.1, rx=4, ry=4))
    words = text.split()
    lines, cur = [], ""
    limit = max(10, int(w / 4.6))
    for word in words:
        trial = (cur + " " + word).strip()
        if len(trial) > limit:
            if cur:
                lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    total = len(lines) * (size + 2)
    start = y + h / 2 + total / 2 - size
    for i, line in enumerate(lines[:4]):
        d.add(
            String(
                x + w / 2,
                start - i * (size + 2),
                line,
                fontSize=size,
                fillColor=text_color,
                textAnchor="middle",
                fontName="Helvetica-Bold",
            )
        )


def _arrow(d, x1, y1, x2, y2, color=GOLD):
    d.add(Line(x1, y1, x2, y2, strokeColor=color, strokeWidth=1.4))
    ang = math.atan2(y2 - y1, x2 - x1)
    size = 6
    ax = x2 - size * math.cos(ang - 0.4)
    ay = y2 - size * math.sin(ang - 0.4)
    bx = x2 - size * math.cos(ang + 0.4)
    by = y2 - size * math.sin(ang + 0.4)
    d.add(Polygon([x2, y2, ax, ay, bx, by], fillColor=color, strokeColor=color))


def diagram_system() -> Drawing:
    d = Drawing(500, 210)
    d.add(Rect(0, 0, 500, 210, fillColor=BG, strokeColor=BG))
    d.add(String(250, 194, "Who talks to whom", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    _box(d, 16, 118, 88, 52, "CSI camera sees arrows", fill=colors.HexColor("#1b2a22"), edge=GREEN)
    _box(d, 128, 108, 120, 70, "Raspberry Pi 4 camera, Wi-Fi, dashboard, AI", fill=PANEL, edge=GOLD)
    _box(d, 274, 118, 110, 52, "RP2040 motors, steer, sonar", fill=colors.HexColor("#2a2216"), edge=GOLD)
    _box(d, 408, 118, 76, 52, "RC car wheels", fill=colors.HexColor("#2a1818"), edge=RED)
    _box(d, 128, 22, 120, 48, "Laptop or phone browser :8088", fill=PANEL, edge=GREEN)
    _box(d, 274, 22, 110, 48, "3x HC-SR04 front left right", fill=PANEL, edge=GREEN)
    _box(d, 16, 22, 88, 48, "Pi LEDs green yellow red", fill=PANEL, edge=GOLD)
    _arrow(d, 104, 144, 128, 144)
    _arrow(d, 248, 144, 274, 144)
    _arrow(d, 384, 144, 408, 144)
    _arrow(d, 188, 108, 188, 70)
    _arrow(d, 328, 118, 328, 70)
    _arrow(d, 128, 46, 104, 46)
    return d


def diagram_car() -> Drawing:
    d = Drawing(500, 230)
    d.add(Rect(0, 0, 500, 230, fillColor=BG, strokeColor=BG))
    d.add(String(250, 214, "Car top view — sensors and lamps", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    d.add(Rect(175, 40, 150, 150, fillColor=PANEL, strokeColor=GOLD, strokeWidth=1.4, rx=18, ry=18))
    d.add(String(250, 150, "RC car", fontSize=10, fillColor=CREAM, textAnchor="middle", fontName="Helvetica-Bold"))
    d.add(String(250, 134, "front is up", fontSize=8, fillColor=MUTED, textAnchor="middle"))
    _box(d, 205, 168, 90, 28, "Front sonar", fill=colors.HexColor("#1b2a22"), edge=GREEN, size=7)
    _box(d, 78, 100, 84, 28, "Left sonar", fill=colors.HexColor("#1b2a22"), edge=GREEN, size=7)
    _box(d, 338, 100, 84, 28, "Right sonar", fill=colors.HexColor("#1b2a22"), edge=GREEN, size=7)
    _box(d, 188, 52, 54, 24, "LF lamp", fill=colors.HexColor("#2a2216"), edge=GOLD, size=7)
    _box(d, 258, 52, 54, 24, "RF lamp", fill=colors.HexColor("#2a2216"), edge=GOLD, size=7)
    d.add(String(250, 18, "Turn lamps: GP6 left pair, GP7 right pair. Each LED has its own 220 ohm resistor.", fontSize=7.5, fillColor=CREAM, textAnchor="middle"))
    return d


def diagram_sonar_path() -> Drawing:
    d = Drawing(500, 150)
    d.add(Rect(0, 0, 500, 150, fillColor=BG, strokeColor=BG))
    d.add(String(250, 134, "One sonar ping, then the safety filter", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    steps = [
        (12, "TRIG pulse"),
        (108, "Echo time"),
        (204, "Raw cm"),
        (300, "Median + spike"),
        (396, "Hold or BLIND"),
    ]
    for x, label in steps:
        _box(d, x, 62, 90, 42, label, size=7.5)
    for x in (102, 198, 294, 390):
        _arrow(d, x, 83, x + 6, 83)
    d.add(String(250, 28, "ECHO is 5 V. It must pass a dual 10 kohm divider before the RP2040 pin.", fontSize=8, fillColor=CREAM, textAnchor="middle"))
    d.add(String(250, 14, "If a required sensor stays invalid past blind time, the car fail-closes: it stops.", fontSize=8, fillColor=GOLD, textAnchor="middle"))
    return d


def diagram_manoeuvres() -> Drawing:
    d = Drawing(500, 200)
    d.add(Rect(0, 0, 500, 200, fillColor=BG, strokeColor=BG))
    d.add(String(250, 184, "Three emergency manoeuvres", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    _box(d, 16, 100, 148, 64, "Gradual stop ramp throttle to neutral then latched STOP", fill=colors.HexColor("#2a2216"), edge=GOLD)
    _box(d, 176, 100, 148, 64, "Pullover closed loop creep and steer to a side gap", fill=colors.HexColor("#1b2a22"), edge=GREEN)
    _box(d, 336, 100, 148, 64, "Timed pull open loop creep turn straighten STOP", fill=colors.HexColor("#2a1818"), edge=RED)
    d.add(String(90, 78, "Default wrong-way action", fontSize=7.5, fillColor=CREAM, textAnchor="middle"))
    d.add(String(250, 78, "Needs reliable sonar echoes", fontSize=7.5, fillColor=CREAM, textAnchor="middle"))
    d.add(String(410, 78, "Timed phases, optional sonar abort", fontSize=7.5, fillColor=CREAM, textAnchor="middle"))
    d.add(String(250, 42, "All three can end in latched STOP. RESET clears the latch. ABORT cancels a running manoeuvre.", fontSize=8, fillColor=GOLD, textAnchor="middle"))
    d.add(String(250, 24, "Wheels lifted for the first bench run of each manoeuvre.", fontSize=8, fillColor=CREAM, textAnchor="middle"))
    return d


def diagram_detection() -> Drawing:
    d = Drawing(500, 175)
    d.add(Rect(0, 0, 500, 175, fillColor=BG, strokeColor=BG))
    d.add(String(250, 158, "Detection streak to emergency", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    labels = ["Arm camera", "Model every N frames", "Count wrong", "Streak N?", "Emergency"]
    xs = [12, 110, 208, 306, 404]
    for x, lab in zip(xs, labels):
        _box(d, x, 88, 84, 42, lab, size=7.2)
    for x in xs[:-1]:
        _arrow(d, x + 84, 109, x + 98, 109)
    d.add(String(250, 58, "A weak guess below confidence min is ignored. A correct or none look can reset the streak.", fontSize=8, fillColor=CREAM, textAnchor="middle"))
    d.add(String(250, 40, "Default streak N = 5. Default emergency = gradual stop. Cooldown then blocks a second trigger.", fontSize=8, fillColor=GOLD, textAnchor="middle"))
    d.add(String(250, 22, "Only one feature can own the CSI camera: Detection or Train.", fontSize=8, fillColor=CREAM, textAnchor="middle"))
    return d


def diagram_boot() -> Drawing:
    d = Drawing(500, 175)
    d.add(Rect(0, 0, 500, 175, fillColor=BG, strokeColor=BG))
    d.add(String(250, 158, "Boot path", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    _box(d, 190, 112, 120, 32, "Pi powers on")
    _box(d, 190, 68, 120, 32, "Wi-Fi chooser")
    _box(d, 16, 18, 140, 36, "Demo hotspot first", fill=colors.HexColor("#1b2a22"), edge=GREEN)
    _box(d, 180, 18, 140, 36, "Else home Wi-Fi", fill=PANEL, edge=GOLD)
    _box(d, 344, 18, 140, 36, "Else blink red", fill=colors.HexColor("#2a1818"), edge=RED)
    _arrow(d, 250, 112, 250, 100)
    _arrow(d, 210, 68, 86, 54)
    _arrow(d, 250, 68, 250, 54)
    _arrow(d, 290, 68, 414, 54)
    return d


def chart_gradstop() -> Drawing:
    d = Drawing(500, 190)
    d.add(Rect(0, 0, 500, 190, fillColor=BG, strokeColor=BG))
    d.add(String(250, 174, "Gradual stop ramp (example)", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    plot = LinePlot()
    plot.x = 50
    plot.y = 30
    plot.height = 120
    plot.width = 400
    plot.data = [[(0, 25), (0.5, 20), (1.0, 15), (1.5, 10), (2.0, 5), (2.5, 0)]]
    plot.lines[0].strokeColor = GOLD
    plot.lines[0].strokeWidth = 2
    plot.lines[0].symbol = makeMarker("Circle")
    plot.lines[0].symbol.fillColor = GREEN
    plot.xValueAxis.valueMin = 0
    plot.xValueAxis.valueMax = 2.5
    plot.yValueAxis.valueMin = 0
    plot.yValueAxis.valueMax = 30
    plot.xValueAxis.labels.fontSize = 7
    plot.yValueAxis.labels.fontSize = 7
    plot.xValueAxis.labels.fillColor = CREAM
    plot.yValueAxis.labels.fillColor = CREAM
    plot.xValueAxis.strokeColor = GOLD
    plot.yValueAxis.strokeColor = GOLD
    d.add(plot)
    d.add(String(250, 12, "Time (s)  ·  throttle %   default ramp 2500 ms, then latched STOP", fontSize=7.5, fillColor=CREAM, textAnchor="middle"))
    return d


def chart_timed() -> Drawing:
    d = Drawing(500, 150)
    d.add(Rect(0, 0, 500, 150, fillColor=BG, strokeColor=BG))
    d.add(String(250, 134, "Timed pull phases (defaults)", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    phases = [
        (36, 150, GREEN, "Creep 800 ms", "12% throttle"),
        (198, 168, GOLD, "Turn 1500 ms", "10% / 35% steer"),
        (378, 96, RED, "Straight 400 ms", "0% throttle"),
    ]
    for x, w, col, lab, sub in phases:
        d.add(Rect(x, 68, w, 40, fillColor=col, strokeColor=col, rx=3, ry=3))
        d.add(String(x + w / 2, 90, lab, fontSize=7.5, fillColor=BG, textAnchor="middle", fontName="Helvetica-Bold"))
        d.add(String(x + w / 2, 76, sub, fontSize=7, fillColor=BG, textAnchor="middle"))
    d.add(String(250, 40, "Then latched STOP. Sonar interrupt (default on) aborts if any sensor is closer than 10 cm.", fontSize=8, fillColor=CREAM, textAnchor="middle"))
    d.add(String(250, 22, "If the car still reaches the wall, shorten turn time first.", fontSize=8, fillColor=GOLD, textAnchor="middle"))
    return d


def chart_ping_gap() -> Drawing:
    d = Drawing(500, 200)
    d.add(Rect(0, 0, 500, 200, fillColor=BG, strokeColor=BG))
    d.add(String(250, 184, "Ping gap trade-off", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    plot = LinePlot()
    plot.x = 50
    plot.y = 48
    plot.height = 115
    plot.width = 400
    # schematic: update rate vs crosstalk risk
    plot.data = [
        [(40, 25), (60, 16.7), (80, 12.5), (100, 10), (120, 8.3)],
        [(40, 8), (60, 4), (80, 2.5), (100, 1.8), (120, 1.2)],
    ]
    plot.lines[0].strokeColor = GREEN
    plot.lines[0].strokeWidth = 2
    plot.lines[1].strokeColor = RED
    plot.lines[1].strokeWidth = 2
    plot.xValueAxis.valueMin = 40
    plot.xValueAxis.valueMax = 120
    plot.yValueAxis.valueMin = 0
    plot.yValueAxis.valueMax = 28
    plot.xValueAxis.labels.fontSize = 7
    plot.yValueAxis.labels.fontSize = 7
    plot.xValueAxis.labels.fillColor = CREAM
    plot.yValueAxis.labels.fillColor = CREAM
    plot.xValueAxis.strokeColor = GOLD
    plot.yValueAxis.strokeColor = GOLD
    d.add(plot)
    d.add(String(140, 28, "Green: updates per second", fontSize=7.5, fillColor=GREEN, textAnchor="middle"))
    d.add(String(360, 28, "Red: crosstalk risk (sketch)", fontSize=7.5, fillColor=RED, textAnchor="middle"))
    d.add(String(250, 12, "Default ping gap 60 ms. Lower is faster; too low lets sensors hear each other.", fontSize=7.5, fillColor=CREAM, textAnchor="middle"))
    return d


def chart_slow_zone() -> Drawing:
    d = Drawing(500, 150)
    d.add(Rect(0, 0, 500, 150, fillColor=BG, strokeColor=BG))
    d.add(String(250, 134, "Front stop and slow zone (defaults)", fontSize=9, fillColor=GOLD, textAnchor="middle"))
    d.add(Rect(40, 70, 180, 28, fillColor=GREEN, strokeColor=GREEN))
    d.add(Rect(220, 70, 140, 28, fillColor=GOLD, strokeColor=GOLD))
    d.add(Rect(360, 70, 100, 28, fillColor=RED, strokeColor=RED))
    d.add(String(130, 80, "Cruise / creep", fontSize=8, fillColor=BG, textAnchor="middle", fontName="Helvetica-Bold"))
    d.add(String(290, 80, "Slow zone 20 cm", fontSize=8, fillColor=BG, textAnchor="middle", fontName="Helvetica-Bold"))
    d.add(String(410, 80, "Stop 40 cm", fontSize=8, fillColor=WHITE, textAnchor="middle", fontName="Helvetica-Bold"))
    d.add(String(40, 52, "far", fontSize=8, fillColor=CREAM, textAnchor="start"))
    d.add(String(460, 52, "close", fontSize=8, fillColor=CREAM, textAnchor="end"))
    d.add(String(250, 28, "Slowing starts at front-stop + slow zone = 60 cm. Inside the slow zone, creep drops to 50% of normal.", fontSize=8, fillColor=CREAM, textAnchor="middle"))
    d.add(String(250, 12, "At 0.374 m/s, 40 cm is about one second of travel. That is why 40 cm is the default front stop.", fontSize=8, fillColor=GOLD, textAnchor="middle"))
    return d


def _slice_image(path: Path, max_h_px: int) -> list[Path]:
    SLICE_DIR.mkdir(parents=True, exist_ok=True)
    im = PILImage.open(path).convert("RGB")
    if im.height <= max_h_px:
        return [path]
    out = []
    y = 0
    i = 0
    while y < im.height:
        crop = im.crop((0, y, im.width, min(im.height, y + max_h_px)))
        dest = SLICE_DIR / f"{path.stem}_{i}.png"
        crop.save(dest)
        out.append(dest)
        y += max_h_px
        i += 1
    return out


TAB_CROP_Y = 760  # drop repeated header/status; keep the tab panel


def _prepare_shot(path: Path) -> Path:
    SLICE_DIR.mkdir(parents=True, exist_ok=True)
    im = PILImage.open(path).convert("RGB")
    if path.name == "header.png":
        im = im.crop((0, 0, im.width, min(TAB_CROP_Y, im.height)))
    elif im.height > TAB_CROP_Y + 40:
        im = im.crop((0, TAB_CROP_Y, im.width, im.height))
    dest = SLICE_DIR / f"prep_{path.name}"
    im.save(dest)
    return dest


def shot_block(filename: str, caption: str):
    path = SHOTS / filename
    bits = []
    if not path.exists():
        bits.append(callout(f"Screenshot missing: {filename}. Recapture the live dashboard.", "warn"))
        bits.append(P(caption, "caption"))
        return bits
    path = _prepare_shot(path)
    im = PILImage.open(path)
    max_w = CONTENT_W
    max_h = 17.0 * cm
    # Split tall screenshots so each piece fits on a page with its caption.
    px_per_cm = im.width / (CONTENT_W / cm)
    max_h_px = int(max_h / cm * px_per_cm)
    slices = _slice_image(path, max_h_px)
    for i, sl in enumerate(slices):
        sim = PILImage.open(sl)
        w = max_w
        h = w * sim.height / sim.width
        img = Image(str(sl), width=w, height=h)
        label = caption if len(slices) == 1 else f"{caption} ({i + 1}/{len(slices)})"
        bits.append(KeepTogether([img, P(label, "caption")]))
    return bits


def _prepare_photo(path: Path, crop=None, max_px: int = 1600) -> Path:
    SLICE_DIR.mkdir(parents=True, exist_ok=True)
    im = PILImage.open(path).convert("RGB")
    if crop:
        im = im.crop(crop)
    im.thumbnail((max_px, max_px), PILImage.Resampling.LANCZOS)
    dest = SLICE_DIR / f"photo_{path.stem.replace(' ', '_')}.jpg"
    quality = 90 if path.suffix.lower() == ".png" else 86
    im.save(dest, quality=quality, optimize=True)
    return dest


def photo_block(path: Path, caption: str, max_h=11.5 * cm, crop=None):
    if not path.exists():
        return [callout(f"Photo missing: {path.name}", "warn"), P(caption, "caption")]
    prepared = _prepare_photo(path, crop=crop)
    im = PILImage.open(prepared)
    w = CONTENT_W
    h = w * im.height / im.width
    if h > max_h:
        h = max_h
        w = h * im.width / im.height
    img = Image(str(prepared), width=w, height=h)
    img.hAlign = "CENTER"
    return [KeepTogether([img, P(caption, "caption")])]


def car_photo_row():
    cells = []
    captions = [
        "Side three-quarter view: Pi, wiring, camera mast, power pack, and sonars.",
        "Front three-quarter view: left, centre, and right HC-SR04 sensors.",
    ]
    col_w = (CONTENT_W - 8) / 2
    for path, caption in zip(CAR_PHOTOS, captions):
        if not path.exists():
            cells.append(P(f"Photo missing: {path.name}", "caption"))
            continue
        prepared = _prepare_photo(path, max_px=1400)
        im = PILImage.open(prepared)
        w = col_w
        h = w * im.height / im.width
        cells.append([Image(str(prepared), width=w, height=h), P(caption, "caption")])
    if len(cells) < 2:
        return cells
    table_photos = Table([cells], colWidths=[col_w + 4, col_w + 4], hAlign="CENTER")
    table_photos.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return [table_photos, Spacer(1, 6)]


def tab_section(title, filename, what, why, how, configure, extra=None):
    story = [P(title, "h2")]
    story.extend(shot_block(filename, f"Live dashboard — {title}."))
    story.append(P("What it shows", "h3"))
    story.append(P(what))
    story.append(P("Why you use it", "h3"))
    story.append(P(why))
    story.append(P("How to use it", "h3"))
    story.append(P(how))
    story.append(P("How to set it", "h3"))
    story.append(P(configure))
    if extra:
        story.append(extra)
    return story


def draw_cover(canvas, doc):
    canvas.saveState()
    canvas.setFillColor(BG)
    canvas.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
    canvas.setFillColor(GOLD)
    canvas.rect(0, PAGE_H - 18, PAGE_W, 18, fill=1, stroke=0)
    canvas.rect(0, 0, PAGE_W, 18, fill=1, stroke=0)
    canvas.setFillColor(GREEN)
    canvas.rect(0, PAGE_H - 22, PAGE_W, 4, fill=1, stroke=0)
    canvas.setFillColor(GOLD)
    canvas.setFont("Times-Bold", 26)
    canvas.drawString(LEFT, PAGE_H - 4.2 * cm, "Knowledge Transfer")
    canvas.setFillColor(CREAM)
    canvas.setFont("Times-Roman", 14)
    canvas.drawString(LEFT, PAGE_H - 5.1 * cm, "Wrong-way arrow car  ·  group handbook")
    canvas.setStrokeColor(GOLD)
    canvas.setLineWidth(1)
    canvas.line(LEFT, PAGE_H - 5.5 * cm, PAGE_W - RIGHT, PAGE_H - 5.5 * cm)
    canvas.setFillColor(CREAM)
    canvas.setFont("Times-Roman", 11)
    y = PAGE_H - 6.5 * cm
    for line in [
        "For students aged 16–17 who need to operate, configure,",
        "and explain the car.",
        "",
        "Raspberry Pi 4  ·  CSI camera  ·  RP2040  ·  three sonars",
        "Dashboard on port 8088  ·  English, same as the console",
        "",
        "Keep the existing Student Project Guide as well.",
        "This handbook is the deeper transfer: parts, mechanics,",
        "procedures, and every dashboard tab.",
    ]:
        canvas.drawString(LEFT, y, line)
        y -= 16
    if BANNER.exists():
        prepared = _prepare_photo(BANNER, max_px=2000)
        banner_h = CONTENT_W * 724 / 2172
        banner_bottom = max(2.5 * cm, y - 22 - banner_h)
        canvas.drawImage(
            str(prepared),
            LEFT,
            banner_bottom,
            width=CONTENT_W,
            height=banner_h,
            preserveAspectRatio=True,
            mask="auto",
        )
    canvas.setFillColor(GOLD)
    canvas.setFont("Helvetica", 9)
    canvas.drawString(LEFT, 1.3 * cm, "Safety: wheels lifted for first tests  ·  STOP if unsure  ·  no secrets in this PDF")
    canvas.restoreState()


def draw_body(canvas, doc):
    canvas.saveState()
    canvas.setFillColor(BG)
    canvas.rect(0, PAGE_H - 12 * mm, PAGE_W, 12 * mm, fill=1, stroke=0)
    canvas.setFillColor(GOLD)
    canvas.rect(0, PAGE_H - 13.2 * mm, PAGE_W, 1.2 * mm, fill=1, stroke=0)
    canvas.setFillColor(CREAM)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(LEFT, PAGE_H - 8 * mm, "Knowledge Transfer  ·  wrong-way arrow car")
    canvas.setFillColor(BG)
    canvas.rect(0, 0, PAGE_W, 10 * mm, fill=1, stroke=0)
    canvas.setFillColor(GOLD)
    canvas.rect(0, 10 * mm, PAGE_W, 1.1 * mm, fill=1, stroke=0)
    canvas.setFillColor(CREAM)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(LEFT, 4 * mm, "Student handbook")
    canvas.drawRightString(PAGE_W - RIGHT, 4 * mm, f"{doc.page}")
    canvas.restoreState()


def build():
    story = []
    story.append(NextPageTemplate("body"))
    story.append(PageBreak())

    story.append(P("Contents", "h1"))
    for line in [
        "1. What this car does",
        "2. Parts",
        "3. How the parts talk",
        "4. Mechanics",
        "5. Procedures",
        "6. Dashboard walkthrough",
        "7. Safety and troubleshooting",
        "8. Glossary",
    ]:
        story.append(P(line, "toc"))
    story.append(Spacer(1, 8))
    story.append(
        callout(
            "<b>Safety first.</b> Lift the wheels for the first test of any manoeuvre. "
            "If you are unsure, press <b>STOP</b>. Never wire an HC-SR04 ECHO pin straight "
            "to the RP2040 — the echo is 5 V and the board pins are 3.3 V.",
            "warn",
        )
    )

    # 1
    story.append(P("1. What this car does", "h1"))
    story.append(
        P(
            "This project is a radio-control car with two computers. The <b>Raspberry Pi 4</b> "
            "looks through a CSI camera, runs a small image model, and serves a web dashboard. "
            "The <b>RP2040</b> reads the RC receiver, drives the steering servo and the motor ESC, "
            "and measures distance with three ultrasonic sensors."
        )
    )
    story.append(
        P(
            "The demo goal is simple to say and careful to run: if the camera sees a directional "
            "arrow that points the <b>wrong way</b> for several frames in a row, the car runs an "
            "<b>emergency manoeuvre</b>. The default manoeuvre is a <b>gradual stop</b>. You can "
            "also choose a sonar <b>pull-over</b> or a <b>timed pull</b>. A person can still drive "
            "with the RC transmitter, or from the dashboard joystick after Pi control is on."
        )
    )
    story.extend(
        photo_block(
            TEAM_PHOTO,
            "The project team with the car and the arrow track used for detection tests.",
            max_h=12.5 * cm,
            crop=TEAM_CROP,
        )
    )
    story.append(KeepTogether([diagram_system(), P("Figure 1. System map. The Pi thinks and talks. The RP2040 moves the car.", "caption")]))
    story.append(
        bullets(
            [
                "<b>See</b> arrows with the CSI camera and a Teachable Machine model.",
                "<b>Drive</b> from the RC transmitter in MANUAL, or from the Pi in AUTO.",
                "<b>Protect</b> with STOP, sonar fail-closed rules, and three emergency manoeuvres.",
                "<b>Watch and set</b> everything from the dashboard at port 8088.",
            ]
        )
    )

    # 2
    story.append(P("2. Parts", "h1"))
    story.append(diagram_car())
    story.append(P("Figure 2. Top view of sensors and turn lamps.", "caption"))
    story.extend(car_photo_row())
    story.append(P("2.1 Hardware", "h2"))
    story.append(
        table(
            [
                ["Part", "Job on this car"],
                ["Raspberry Pi 4", "Camera, Wi-Fi, dashboard, detection model, UART master."],
                ["CSI camera (OV5647)", "Looks forward at arrows. Ribbon cable into the Pi CSI port."],
                ["RP2040 board", "Real-time motor brain. USB on the laptop is COM4 for flashing."],
                ["RC receiver", "Steer and throttle pulses from the transmitter into GP3 and GP2."],
                ["Steer servo", "Turns the front wheels. Driven from GP4."],
                ["ESC and motor", "Electronic speed controller on GP5. Neutral is not a guaranteed brake."],
                ["3x HC-SR04", "Front, left, and right distance in centimetres."],
                ["Dual 10 kohm dividers", "Drop each 5 V ECHO to about 2.5 V before the RP2040."],
                ["Status LEDs on the Pi", "Green GPIO21 ready, yellow GPIO16 armed, red GPIO20 wrong or no Wi-Fi blink."],
                ["Turn LEDs", "GP6 left pair, GP7 right pair. Standard LEDs, 220 ohm each."],
                ["Power", "Car pack / BEC for the drive electronics. Common ground with Pi, RP2040, and sensors."],
            ],
            [4.2 * cm, 12.6 * cm],
        )
    )
    story.append(Spacer(1, 8))
    story.append(P("2.2 Pin tables", "h2"))
    story.append(
        table(
            [
                ["Signal", "Pin", "Notes"],
                ["Throttle in from RC", "GP2", "Receiver pulse. Confirmed swapped on this car."],
                ["Steer in from RC", "GP3", "Receiver pulse."],
                ["Steer servo out", "GP4", "Servo PWM."],
                ["ESC throttle out", "GP5", "Motor PWM, 900–2100 µs attach range."],
                ["Left indicators", "GP6", "LF + LR, each LED through 220 ohm to GND."],
                ["Right indicators", "GP7", "RF + RR, each LED through 220 ohm to GND."],
                ["Left sonar TRIG / ECHO", "GP8 / GP9", "ECHO through divider."],
                ["UART TX / RX", "GP12 / GP13", "Pi GPIO15 RX / GPIO14 TX, 115200 baud, common GND."],
                ["Front sonar TRIG / ECHO", "GP14 / GP15", "ECHO through divider."],
                ["Right sonar TRIG / ECHO", "GP16 / GP17", "ECHO through divider."],
            ],
            [5.2 * cm, 3.4 * cm, 8.2 * cm],
        )
    )
    story.append(Spacer(1, 6))
    story.append(
        callout(
            "<b>ECHO rule.</b> HC-SR04 VCC is 5 V. TRIG from the RP2040 is fine at 3.3 V. "
            "ECHO must go through a dual 10 kohm divider: series 10 kohm from the sensor, "
            "10 kohm to GND, tap in the middle to the GPIO. Check the divider with a meter "
            "before the first power-up.",
            "warn",
        )
    )
    story.append(P("2.3 Software you will hear named", "h2"))
    story.append(
        bullets(
            [
                "<b>BT_project_v5</b> — RP2040 firmware. Source lives in <font face='Courier'>firmware/BT_project_v5/</font>.",
                "<b>sonar-debug</b> — systemd service that runs the Flask dashboard on port 8088.",
                "<b>Teachable Machine</b> — website that trains the three-class image model.",
                "<b>wifi-chooser</b> — boot service that prefers the demo hotspot, else home Wi-Fi.",
                "<b>dashboard_settings.json</b> — saved Apply values on the Pi. Reloaded at dashboard start.",
            ]
        )
    )

    # 3
    story.append(P("3. How the parts talk", "h1"))
    story.append(
        P(
            "<b>UART</b> is a serial text link. The Pi and the RP2040 send short lines at "
            "<b>115200 baud</b>. Wiring: Pi GPIO14 TX to RP2040 GP13 RX, RP2040 GP12 TX to "
            "Pi GPIO15 RX, plus common ground. Each command ends with a newline."
        )
    )
    story.append(
        P(
            "A <b>heartbeat</b> is a repeating PING. While the Pi is in AUTO, OVERRIDE, or a "
            "Pi-driven manoeuvre, it must keep pinging. The firmware timeout is <b>250 ms</b>. "
            "If the heartbeat stops, the RP2040 treats the Pi as gone and fails safe."
        )
    )
    story.append(
        P(
            "<b>STATUS</b> is the live snapshot the dashboard shows: mode, armed flag, RC health, "
            "steer and throttle pulses, caps, sonar, detection, and indicators. "
            "<b>Refresh STATUS</b> asks for a fresh snapshot."
        )
    )
    story.append(P("3.1 Modes", "h2"))
    story.append(
        table(
            [
                ["Mode", "Who drives", "What you should know"],
                ["MANUAL", "RC transmitter", "Normal hand driving. Pi is not pulsing the ESC."],
                ["AUTO", "Pi DRIVE pulses", "Used by the joystick and timed Pi commands."],
                ["OVERRIDE", "Pi, with RC still watched", "Pi can take over without centred sticks."],
                ["PULLOVER", "RP2040 closed loop", "Sonar pull-over left or right."],
                ["GRADSTOP", "RP2040 ramp", "Throttle eases to neutral, then latched STOP."],
                ["TIMEDPULL", "RP2040 open loop", "Creep, turn, straighten, then latched STOP."],
                ["STOPPED", "Nobody", "Latched STOP. Motors stay held off until RESET."],
            ],
            [3.2 * cm, 4.4 * cm, 9.2 * cm],
        )
    )
    story.append(Spacer(1, 8))
    story.append(
        P(
            "<b>Latched STOP</b> means STOP stays on after the button or the manoeuvre ends. "
            "The car will not drive again until you press <b>RESET</b>. That is deliberate. "
            "A brief stop that cleared itself could surprise the next driver."
        )
    )
    story.append(
        P(
            "Useful UART lines, if you ever watch a serial log: "
            "<font face='Courier'>STATUS?</font>, <font face='Courier'>STOP</font>, "
            "<font face='Courier'>RESET</font>, <font face='Courier'>MODE,MANUAL</font>, "
            "<font face='Courier'>SONAR,ON</font>, <font face='Courier'>PULLOVER,LEFT</font>, "
            "<font face='Courier'>GRADSTOP</font>, <font face='Courier'>TIMEDPULL,RIGHT</font>, "
            "<font face='Courier'>INDICATOR,HAZARD</font>."
        )
    )

    # 4
    story.append(P("4. Mechanics", "h1"))
    story.append(P("4.1 Sonar ping and filter", "h2"))
    story.append(KeepTogether([diagram_sonar_path(), P("Figure 3. From ping to a trusted distance, or BLIND.", "caption")]))
    story.append(
        P(
            "Each HC-SR04 sends a sound click and times the echo. Distance is about "
            "echo-time times the speed of sound, divided by two. The firmware does not trust "
            "one raw number. It keeps a short history, takes a <b>median</b>, and then applies "
            "the safety knobs."
        )
    )
    story.append(
        bullets(
            [
                "<b>Hold time</b> (default 250 ms): after one missed ping, keep the last good distance. The three sensors share one ping cycle, so hold must cover that cycle.",
                "<b>Spike reject</b> (default 40 cm): ignore a single jump larger than this. If the new distance repeats, accept it. A real wall closing in must not be locked out.",
                "<b>Blind time</b> (default 200 ms): if a required sensor stays without a valid reading this long while moving, stop. The log line is <font face='Courier'>BLIND</font>.",
                "<b>Fail-closed</b>: missing data is treated as danger, not as “probably fine”. No echo does not mean a clear road.",
                "<b>Ping gap</b> (default 60 ms): time between pings. Faster updates versus crosstalk.",
            ]
        )
    )
    story.append(chart_ping_gap())
    story.append(P("Figure 4. Ping gap: faster updates on the left, less crosstalk on the right.", "caption"))
    story.append(chart_slow_zone())
    story.append(P("Figure 5. Pull-over slows in the gold band, then stops at 40 cm.", "caption"))

    story.append(P("4.2 Pull-over, closed loop", "h2"))
    story.append(
        P(
            "Closed loop means the car keeps measuring and correcting. Pull-over creeps forward, "
            "steers toward the chosen wall, and watches the side sonar. The side target default "
            "is <b>10 cm</b> with a <b>±2 cm</b> band. When the side reading stays in band for "
            "the stable hold (default 400 ms), the manoeuvre finishes. Front stop default is "
            "<b>40 cm</b>. Timeout default is 15 s. If front echo disappears, pull-over stops "
            "with BLIND."
        )
    )
    story.append(P("4.3 Timed pull, open loop", "h2"))
    story.append(
        P(
            "Open loop means the car follows a timed script and does not steer to a measured "
            "side gap. Default script: creep 800 ms at 12%, turn 1500 ms at 10% throttle and "
            "35% steer, straighten 400 ms at 0% throttle, then latched STOP. Sonar interrupt "
            "is on by default: any sensor closer than 10 cm, or blind past the blind time, "
            "aborts the phase."
        )
    )
    story.append(chart_timed())
    story.append(P("Figure 6. Timed pull timeline with the saved defaults.", "caption"))

    story.append(P("4.4 Gradual stop ramp", "h2"))
    story.append(
        P(
            "Gradual stop reads the current throttle and walks it to neutral over the ramp "
            "duration (default <b>2500 ms</b>). Then it latches STOP. At the measured capped "
            "speed of about 0.374 m/s, a 2.5 s ramp is a gentle stop of roughly half a metre "
            "in the ideal case. Real floors and ESC behaviour change that number. After the "
            "latch, press RESET before driving again."
        )
    )
    story.append(chart_gradstop())
    story.append(P("Figure 7. Example ramp from a 25% cap down to neutral.", "caption"))
    story.append(diagram_manoeuvres())
    story.append(P("Figure 8. The three emergency manoeuvres side by side.", "caption"))

    story.append(P("4.5 Indicators", "h2"))
    story.append(
        P(
            "Auto signals are on by default. While moving, a held steer starts the matching "
            "side blink, then the lamp stays for the hold time (default 2000 ms) after steer "
            "returns toward centre. If the car is stopped and you steer, the stopped hold "
            "(default 500 ms) applies. Blink half-period default is 400 ms, so a full blink "
            "cycle is about 0.8 s. Hazards blink both sides. Emergency policy can force "
            "hazards, the pull-over side, off, or leave the lamps alone."
        )
    )

    story.append(P("4.6 Detection streak", "h2"))
    story.append(diagram_detection())
    story.append(P("Figure 9. Wrong-way looks must repeat before an emergency starts.", "caption"))
    story.append(
        P(
            "The model answers with a class and a confidence. Classes are "
            "<font face='Courier'>frwrd</font> (correct way), <font face='Courier'>rvrs</font> "
            "(wrong way), and <font face='Courier'>Contrl</font> (empty / control). "
            "The Pi maps those to correct, wrong, and none. A look below the confidence "
            "minimum (default 0.60) is ignored. Default streak is <b>5</b> wrong looks in a "
            "row. Default process rate is every 2nd camera frame. After an emergency, "
            "cooldown (default 15 s) blocks another trigger."
        )
    )

    # 5
    story.append(P("5. Procedures", "h1"))
    story.append(diagram_boot())
    story.append(P("Figure 10. Boot Wi-Fi chooser. Red blink means the Pi is still offline.", "caption"))

    story.append(P("5.1 Power-on", "h2"))
    story.append(
        numbered(
            [
                "Place the car on a stand so the wheels are lifted, or clear a wide floor.",
                "Turn on the RC transmitter first, then power the car electronics and the Pi.",
                "Wait for the green Pi LED. That means UART and the dashboard are ready.",
                "If the red LED blinks, Wi-Fi is not connected yet. Give the chooser time.",
            ]
        )
    )

    story.append(P("5.2 Connect to the dashboard", "h2"))
    story.append(
        numbered(
            [
                "Join the same network as the Pi: the demo hotspot, or the home / lab Wi-Fi.",
                "On a phone or laptop browser open <font face='Courier'>http://kevin-car.local:8088/</font>.",
                "If the name does not resolve, use the address shown for that network. On the home LAN the fallback is often <font face='Courier'>http://192.168.1.152:8088/</font>. A phone hotspot uses DHCP, so the number can change. Prefer the <font face='Courier'>.local</font> name.",
                "Confirm the header says UART ready and the status strip is filling in.",
            ]
        )
    )
    story.append(
        callout(
            "Wi-Fi passwords and SSH private keys stay off this handbook and off the dashboard. "
            "Ask the person who maintains the Pi if you need access.",
            "ok",
        )
    )

    story.append(P("5.3 First bench checks, wheels lifted", "h2"))
    story.append(
        numbered(
            [
                "Confirm MODE is MANUAL and RC OK is 1. Move the transmitter sticks and watch STEER IN/OUT and THR IN/OUT change.",
                "Press STOP. Confirm the car latches stopped. Press RESET, then MANUAL.",
                "Open Sonar, press Sonar ON, and wave a book in front of each sensor. The three gauges should change.",
                "Press Sonar OFF when you finish ranging.",
                "Only after those checks, try a manoeuvre with wheels still lifted.",
            ]
        )
    )

    story.append(P("5.4 Sonar box test", "h2"))
    story.append(
        numbered(
            [
                "Wheels lifted. Sonar ON.",
                "Hold a flat box or book about 30 cm in front of the front sensor. The Front gauge should settle near that distance.",
                "Repeat for Left and Right. Side readings in the teens or twenties are normal if a wall or the stand is close.",
                "Remove the target. A missing echo should not invent a fake clear distance for long: hold expires, then the reading goes invalid.",
                "If a gauge stays dead, check 5 V, common ground, TRIG/ECHO pins, and the divider. Do not bypass the divider.",
            ]
        )
    )

    story.append(P("5.5 STOP and RESET", "h2"))
    story.append(
        P(
            "STOP is the red header button. Use it whenever the car does something you did not "
            "plan. RESET clears the latched STOP so MANUAL or a new manoeuvre can run. "
            "MANUAL gives the transmitter the car back. ABORT cancels pull-over, timed pull, "
            "or gradual stop if that manoeuvre is running."
        )
    )

    story.append(P("5.6 Power off the Pi", "h2"))
    story.append(
        P(
            "Use <b>Power off Pi</b> in the header and confirm the dialog. That asks the Pi to "
            "shut down cleanly. Wait until the Pi LEDs go out before you cut pack power. "
            "Yanking power can corrupt the SD card."
        )
    )

    story.append(P("5.7 Retrain the model", "h2"))
    story.append(
        numbered(
            [
                "Open Train. Start preview. This disarms Detection because only one owner can use the CSI camera.",
                "Capture bursts for <font face='Courier'>frwrd</font>, <font face='Courier'>rvrs</font>, and <font face='Courier'>Contrl</font>. Vary distance and angle a little.",
                "Download the class zips to the laptop.",
                "On Teachable Machine, make an Image project with exactly those three class names. Upload the folders. Do not train from the laptop webcam.",
                "Export <b>Tensorflow Lite → Quantized</b> and download the zip.",
                "On Train, upload that zip. Then open Detection, Arm, and watch predictions.",
            ]
        )
    )

    story.append(P("5.8 Deploy and flash, high level", "h2"))
    story.append(
        P(
            "Dashboard and Pi code are copied to the Pi project folder, then "
            "<font face='Courier'>sonar-debug</font> is restarted. RP2040 firmware is built "
            "for the generic RP2040 board and flashed over USB. After a flash, confirm UART "
            "ready on the dashboard before any driving test. Ask a teammate who has done a "
            "flash before to sit with you the first time. Exact host commands live in "
            "<font face='Courier'>COMMANDS.md</font>."
        )
    )

    # 6 Dashboard
    story.append(P("6. Dashboard walkthrough", "h1"))
    story.append(
        P(
            "The dashboard is the RC test console. The header, status strip, and Quick actions "
            "stay visible on every tab. Each setting card has a short description, a slider, "
            "a number box, then <b>Apply</b> and usually <b>Reload from board</b>. Apply sends "
            "the value and saves it in the Pi JSON file. Reload reads the live board values "
            "back, which is the right move if you are unsure what is actually active."
        )
    )
    story.extend(shot_block("header.png", "Header, status strip, Quick actions, and tab bar."))
    story.append(P("6.1 Header", "h2"))
    story.append(
        table(
            [
                ["Control", "What / why / how"],
                ["Refresh STATUS", "Asks the RP2040 for a fresh snapshot. Use it if the strip looks stale."],
                ["STOP", "Latched emergency stop. Use it whenever you are unsure."],
                ["RESET", "Clears latched STOP so the car can move again."],
                ["MANUAL", "Returns drive to the RC transmitter."],
                ["Power off Pi", "Clean shutdown after a confirm dialog. Wait before cutting power."],
            ],
            [3.6 * cm, 13.2 * cm],
        )
    )
    story.append(Spacer(1, 8))
    story.append(P("6.2 Status strip", "h2"))
    story.append(
        P(
            "The strip is the live STATUS. MODE tells you who is driving. ARMED and RC OK "
            "should be 1 before a drive test. STEER and THR show input and output pulses. "
            "CAPS F/R are the throttle caps. PULL values are the saved pull-over targets. "
            "SONAR shows ON or OFF. DETECT shows whether the camera model is armed. "
            "WRONG STREAK counts consecutive wrong looks. INDICATORS shows the lamp mode "
            "and whether auto is in charge. UPTIME is how long the dashboard has been running."
        )
    )
    story.append(P("6.3 Quick actions", "h2"))
    story.append(
        P(
            "These buttons start the common manoeuvres without changing tab: Pullover Left / "
            "Right, Timed Left / Right, Grad stop, Abort, Arm detection, and Disarm. "
            "They use the values already saved on the board. Wheels lifted for first runs. "
            "ABORT is the matching cancel. After a latched stop, RESET."
        )
    )

    story.append(P("6.4 Shared card pattern", "h2"))
    story.append(
        numbered(
            [
                "Read the card description. It states the unit and the allowed range.",
                "Move the slider or type in the number box. The live line under the card updates.",
                "Press Apply. Watch the Log tab for an OK line.",
                "Press Reload from board if you need to confirm the RP2040 accepted the value.",
                "If Apply fails, the old value stays. Do not assume the slider is already live.",
            ]
        )
    )

    story.extend(
        tab_section(
            "6.5 Sonar tab",
            "sonar.png",
            "Live filtered ranges for Front GP14/15, Left GP8/9, and Right GP16/17, plus the shared safety cards: blind time, hold time, spike reject, slow zone, slow creep, and ping gap.",
            "Use this tab to prove the sensors work and to set the safety numbers that pull-over and timed pull share. Dead gauges mean ranging is off or a sensor is not answering.",
            "Press Sonar ON. Watch the three gauges. Change a card only if you can explain the safety effect. Press Apply. Press Sonar OFF when you are done so the sensors are not pinging for no reason.",
            "Defaults: blind 200 ms, hold 250 ms, spike 40 cm, slow zone 20 cm, slow creep 50%, ping gap 60 ms. Shorter blind is safer but can stop on one bad ping. Longer hold hides a missing sensor for longer. Keep ping gap at 60 ms unless you are measuring crosstalk.",
        )
    )
    story.extend(
        tab_section(
            "6.6 Plots tab",
            "plots.png",
            "Live traces of dashboard readings. Health chips show UART, RC, sonar live count, sonar dead count, and detection confidence. You can pick series, a time window, overlay or split layout, and the Y axis.",
            "Use Monitoring or Health check when you want to see whether sonar and RC stay steady. Use Debugging when a manoeuvre misbehaves and you need throttle, mode, or streak on the same time line. Invalid sonar values appear as gaps, which is useful.",
            "Turn Sonar ON if you want distance traces. Pick a preset, then tick extra series if needed. Pause freezes the drawing; sampling continues. Clear empties the view. Download CSV saves the history. The sampler keeps about 5 minutes.",
            "Window choices are 10 s, 30 s, 60 s, and 5 min. Overlay draws every selected series on one chart. Split uses one chart per group. Auto Y fits the visible values. Manual Y uses the min and max boxes. Mode codes on the hint line: MANUAL=0, AUTO=1, STOPPED=2, OVERRIDE=3, PULLOVER=4, GRADSTOP=5, TIMEDPULL=6.",
        )
    )
    story.extend(
        tab_section(
            "6.7 Pullover tab",
            "pullover.png",
            "Closed-loop sonar pull-over. Buttons: PULLOVER LEFT, PULLOVER RIGHT, ABORT. Cards: side target, side band, front stop, creep, steer max, stable hold, timeout, plus the shared safety cards.",
            "Use this when the emergency should steer toward a wall or barrier and stop on front distance. It needs real echoes. It takes over even if the transmitter sticks are not centred.",
            "Wheels lifted for the first run. Choose LEFT or RIGHT. Watch side and front gauges. ABORT if the path is wrong. After STOP, RESET before the next drive.",
            "Defaults: side 10 cm, band 2 cm, front stop 40 cm, creep 10%, steer max 28%, stable 400 ms, timeout 15000 ms. Shared safety defaults match the Sonar tab. Raise front stop if the car is faster or the floor is slippery. Do not shrink front stop just to finish closer to a wall on the first day.",
        )
    )
    story.extend(
        tab_section(
            "6.8 Timed pull tab",
            "timedpull.png",
            "Open-loop timed pull. Buttons: TIMED LEFT, TIMED RIGHT, ABORT. Cards for sonar interrupt, interrupt distance, creep throttle and time, steer, turn throttle and time, straight throttle and time, plus shared safety.",
            "Use this when you want a repeatable script and sonar is only a safety abort, not the steering guide. It is easier to demo on a marked floor, and easier to hit a wall if turn time is too long.",
            "Wheels lifted first. Run TIMED LEFT or RIGHT. If the car still reaches the wall, shorten turn time, then turn throttle. Keep sonar interrupt enabled unless you are doing a supervised bench test.",
            "Defaults: interrupt on, 10 cm, creep 12% for 800 ms, steer 35%, turn 10% for 1500 ms, straight 0% for 400 ms. Straight throttle 0 means coast before the final latch. Shared safety cards write the same values as the Sonar tab.",
        )
    )
    story.extend(
        tab_section(
            "6.9 Grad stop tab",
            "gradstop.png",
            "Gradual stop controls. GRADUAL STOP starts the ramp. ABORT cancels it. Ramp duration is the only manoeuvre card. The hint reminds you to RESET after the latch.",
            "This is the default wrong-way emergency and the safest first manoeuvre to learn. It does not need a wall. It still needs a clear run-out, because the car keeps rolling while throttle falls.",
            "Wheels lifted, then GRADUAL STOP. Watch throttle output fall. Confirm latched STOP. Press RESET. Then MANUAL if you want the transmitter back.",
            "Default ramp is 2500 ms, range 500–10000 ms. A shorter ramp stops sooner and feels harsher. Apply after you change the duration. Detection has its own ramp card; keep the two numbers aligned unless you have a reason.",
        )
    )
    story.extend(
        tab_section(
            "6.10 Detection tab",
            "detection.png",
            "Arm CSI detection, choose the emergency action and indicator policy, and set streak, confidence, cooldown, frame skip, JPEG quality, and the reset checkboxes. Preview appears only while armed.",
            "Use this tab for the actual wrong-way demo. Green means ready, yellow means armed, red means wrong or emergency. Consecutive wrong looks run the selected action.",
            "Choose Gradual stop, Pullover, or Timed pull. Choose Hazards, Side, Off, or Keep. Apply. Arm detection. Show the camera a wrong-way arrow until the streak fills. Disarm when finished. Do not run the old live_arrow scripts while this service owns the LEDs.",
            "Defaults: emergency Gradual stop, indicators Hazards, streak 5, confidence 0.60, cooldown 15000 ms, process every 2 frames, JPEG 65, auto emergency on, preview on, none and correct reset the streak, disarm after emergency off. Side RIGHT is used if the action is Pullover or Timed pull. The live screenshot may show a different saved choice; the defaults above are the project defaults.",
        )
    )
    story.extend(
        tab_section(
            "6.11 Indicators tab",
            "indicators.png",
            "Live lamp state, source AUTO or manual, and buttons Left, Right, Hazards, Off. Cards: auto signals, hold while moving, stopped hold, blink half-period.",
            "Use this to prove GP6 and GP7 wiring and to set blink timing. Auto mode is what drivers see during normal steer. Manual buttons are for a wiring check.",
            "Press Left and confirm both left lamps. Repeat for Right, Hazards, and Off. Leave auto enabled for driving. Apply after timing changes.",
            "Defaults: auto on, hold 2000 ms, stopped hold 500 ms, blink half-period 400 ms. Each LED needs its own 220 ohm resistor. GP6 is left front and left rear. GP7 is right front and right rear.",
        )
    )
    story.extend(
        tab_section(
            "6.12 Train tab",
            "train.png",
            "CSI preview and burst capture for the three classes, download buttons, clear buttons, Teachable Machine instructions, and model upload.",
            "Use this when the camera angle or lighting changed and the model confuses arrows. Training photos must come from the car camera, not from a laptop webcam.",
            "Start preview, pick a class, Record burst, vary the view a little, download, train, export Quantized TFLite, upload the zip, then Arm on Detection.",
            "Defaults: duration 30 s, rate 2 fps, JPEG 85. Class names must stay frwrd, rvrs, and Contrl. Upload backs up the previous model and disarms detection so the next Arm reloads.",
        )
    )
    story.extend(
        tab_section(
            "6.13 Drive tab",
            "drive.png",
            "Pi control ON/OFF, forward and reverse caps, joystick pulse duration, and the virtual stick.",
            "Use this for a slow supervised drive from the laptop when the transmitter is on but you want the Pi to send capped pulses. It is not the emergency path.",
            "Wheels lifted. Pi control ON. Move the stick a little. Release the stick to coast to stop. Pi control OFF when finished. STOP still wins.",
            "Default caps are 25% forward and 25% reverse. Default pulse is 280 ms. Lower caps for a first floor test. Apply caps and Apply pulse ms are separate buttons.",
        )
    )
    story.extend(
        tab_section(
            "6.14 Log tab",
            "log.png",
            "Newest-first event log. Filters: All, Errors, Manoeuvre, Settings. Clear empties the view.",
            "Use Errors when something stopped and you need the reason. BLIND and other ERR lines use the error colour. Settings lines show the values Apply sent.",
            "After a failed manoeuvre, open Log, press Errors, and read the newest ERR line before you change cards. Manoeuvre shows start and abort lines. Settings shows CFG and SET traffic.",
            "There is nothing to tune here. Clear only hides the local view. It does not change the car.",
        )
    )

    # 7
    story.append(P("7. Safety and troubleshooting", "h1"))
    story.append(
        callout(
            "<b>Always:</b> wheels lifted for first manoeuvre tests. STOP if unsure. "
            "RESET after latched STOP. Do not wire HC-SR04 ECHO straight to the RP2040. "
            "Common ground everywhere. One 220 ohm resistor per turn LED.",
            "warn",
        )
    )
    story.append(
        table(
            [
                ["Symptom", "Likely cause", "What to do"],
                ["BLIND in the log", "A required sonar had no valid reading past blind time", "Check target, 5 V, divider, pins. Do not disable fail-closed to hide it."],
                ["No echo / dead gauge", "Sonar OFF, wiring, or a surface that swallows ultrasound", "Sonar ON, box test, confirm TRIG/ECHO and ground."],
                ["UART down", "Pi and RP2040 serial link lost", "Check GP12/GP13 wiring, common GND, and that the firmware is running."],
                ["Camera busy", "Detection and Train both want the CSI camera", "Disarm detection or stop Train preview. Only one owner."],
                ["Car will not move after a stop", "Latched STOP", "Press RESET, then MANUAL or start a new manoeuvre."],
                ["Red LED blinks at boot", "Wi-Fi chooser still offline", "Wait, check the hotspot or home Wi-Fi, then retry kevin-car.local."],
                ["GPIO busy", "Another camera or LED script is still running", "Stop the extra script. The dashboard owns the status LEDs."],
                ["Wrong-way never triggers", "Disarmed, streak too high, confidence too high, or wrong class names", "Arm, watch PRED, confirm labels frwrd / rvrs / Contrl."],
            ],
            [3.8 * cm, 6.2 * cm, 6.8 * cm],
        )
    )
    story.append(Spacer(1, 8))
    story.append(
        P(
            "If two symptoms appear together, fix UART and STOP first. A car that cannot hear "
            "the Pi, or cannot latch a stop, is not ready for a detection demo."
        )
    )

    # 8
    story.append(P("8. Glossary", "h1"))
    story.append(
        table(
            [
                ["Term", "Meaning on this car"],
                ["UART", "Serial text link between the Pi and the RP2040 at 115200 baud."],
                ["Heartbeat", "Repeating PING so the RP2040 knows the Pi is still alive. Timeout 250 ms."],
                ["STATUS", "Live snapshot of mode, RC, sonar, detection, and indicators."],
                ["Latched STOP", "Stop that stays on until RESET."],
                ["Fail-closed", "Missing or invalid sensor data causes a stop, not a guess that the path is clear."],
                ["BLIND", "Log / error name for a required sonar that stayed invalid too long."],
                ["Closed loop", "The car keeps measuring and correcting, as in sonar pull-over."],
                ["Open loop", "The car follows a timed script, as in timed pull."],
                ["ESC", "Electronic speed controller between the RP2040 throttle pulse and the motor."],
                ["CSI", "Camera ribbon interface on the Pi."],
                ["Teachable Machine", "Google site used to train the three-class arrow model."],
                ["TFLite quantized", "Small integer model format the Pi can run quickly."],
                ["Streak", "Count of consecutive wrong-way looks needed to start an emergency."],
                ["Cooldown", "Wait after an emergency before another one can fire."],
                ["Crosstalk", "One sonar hearing another sonar’s ping. More likely if ping gap is too small."],
                ["mDNS", "Local name lookup. That is why kevin-car.local can work without a fixed IP."],
                ["Apply / Reload", "Apply sends and saves a card. Reload reads the live board value back."],
            ],
            [4.0 * cm, 12.8 * cm],
        )
    )
    story.append(Spacer(1, 12))
    story.append(
        P(
            "This handbook matches firmware BT_project_v5 and the Flask console on port 8088. "
            "Rebuild it with <font face='Courier'>py -3 scripts/generate_knowledge_transfer_pdf.py</font> "
            "after a dashboard change, and recapture screenshots if the tabs move.",
            "caption",
        )
    )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc = BaseDocTemplate(
        str(OUT),
        pagesize=A4,
        title="Knowledge Transfer — Wrong-way arrow car",
        author="KevinsProject",
    )
    cover_frame = Frame(LEFT, BOTTOM, CONTENT_W, PAGE_H - TOP - BOTTOM, id="cover")
    body_frame = Frame(LEFT, BOTTOM + 2 * mm, CONTENT_W, PAGE_H - TOP - BOTTOM - 4 * mm, id="body")
    doc.addPageTemplates(
        [
            PageTemplate(id="cover", frames=[cover_frame], onPage=draw_cover),
            PageTemplate(id="body", frames=[body_frame], onPage=draw_body),
        ]
    )
    doc.build(story)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    build()
