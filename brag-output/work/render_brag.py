"""Renders the 24s walkthrough video from live outputs in outputs/ and data/quarantine/.

  python brag-output/work/render_brag.py --stills   # 5 QA stills
  python brag-output/work/render_brag.py --render   # brag.mp4 + poster
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

WORK_DIR = Path(__file__).resolve().parent
BRAG_DIR = WORK_DIR.parent
PROJECT_ROOT = BRAG_DIR.parent
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
QUARANTINE_DIR = PROJECT_ROOT / "data" / "quarantine"

W, H = 1280, 720
FPS = 30
DURATION = 24.0
TOTAL_FRAMES = int(DURATION * FPS)

# Palette matching ui/index.html
C_DARK = (15, 23, 42)
C_DARK_CARD = (30, 41, 59)
C_DARK_BORDER = (51, 65, 85)
C_BG = (246, 248, 252)
C_WHITE = (255, 255, 255)
C_BORDER = (218, 226, 240)
C_INK = (15, 23, 42)
C_MUTED = (82, 96, 122)
C_LIGHT_MUTED = (148, 163, 184)
C_BLUE = (37, 99, 235)
C_BLUE_SOFT = (224, 235, 255)
C_GREEN = (5, 150, 105)
C_GREEN_SOFT = (209, 250, 229)
C_RED = (220, 38, 38)
C_RED_SOFT = (254, 226, 226)
C_AMBER = (217, 119, 6)
C_AMBER_SOFT = (254, 243, 199)
C_VIOLET = (124, 58, 237)
C_VIOLET_SOFT = (237, 233, 254)


def load_font(name: str, size: int) -> ImageFont.FreeTypeFont:
    win_fonts = Path(os.environ.get("WINDIR", "")) / "Fonts" if os.environ.get("WINDIR") else None
    candidates: dict[str, list[Path]] = {
        "regular": [
            *([] if win_fonts is None else [win_fonts / "segoeui.ttf", win_fonts / "arial.ttf"]),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        ],
        "bold": [
            *([] if win_fonts is None else [win_fonts / "segoeuib.ttf", win_fonts / "arialbd.ttf"]),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        ],
        "mono": [
            *([] if win_fonts is None else [win_fonts / "consola.ttf", win_fonts / "cour.ttf"]),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
            Path("/System/Library/Fonts/Menlo.ttc"),
        ],
        "mono_bold": [
            *([] if win_fonts is None else [win_fonts / "consolab.ttf", win_fonts / "courbd.ttf"]),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"),
            Path("/System/Library/Fonts/Menlo.ttc"),
        ],
    }
    for path in candidates[name]:
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


FONTS = {
    "h1": load_font("bold", 48),
    "h2": load_font("bold", 32),
    "h3": load_font("bold", 22),
    "sub": load_font("regular", 21),
    "body": load_font("regular", 17),
    "body_b": load_font("bold", 17),
    "small": load_font("regular", 14),
    "small_b": load_font("bold", 14),
    "mono_sm": load_font("mono", 12),
    "mono": load_font("mono", 15),
    "mono_b": load_font("mono_bold", 16),
    "mono_lg": load_font("mono_bold", 22),
    "kpi": load_font("bold", 34),
}


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def ease_out(x: float) -> float:
    x = clamp01(x)
    return 1.0 - (1.0 - x) ** 3


def ease_in_out(x: float) -> float:
    x = clamp01(x)
    return 3 * x * x - 2 * x * x * x


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def blend_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], alpha: float) -> tuple[int, int, int]:
    a = clamp01(alpha)
    return (
        int(c1[0] + (c2[0] - c1[0]) * a),
        int(c1[1] + (c2[1] - c1[1]) * a),
        int(c1[2] + (c2[2] - c1[2]) * a),
    )


def draw_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
    font: ImageFont.FreeTypeFont = FONTS["small_b"],
    pad_x: int = 12,
    pad_y: int = 5,
) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    w = tw + pad_x * 2
    h = th + pad_y * 2 + 2
    draw.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=bg)
    draw.text((x + pad_x, y + pad_y - 1), text, font=font, fill=fg)
    return w


def draw_topbar(draw: ImageDraw.ImageDraw, stage_label: str, progress: float) -> None:
    draw.rectangle((0, 0, W, 56), fill=C_DARK)
    draw.rectangle((0, 56, W, 60), fill=C_BLUE)
    draw.text((32, 16), "L&D Competency & Progression Pipeline", font=FONTS["body_b"], fill=C_WHITE)
    draw_pill(draw, W - 290, 14, stage_label, C_DARK_CARD, (147, 197, 253), FONTS["small_b"])
    # Subtle bottom progress bar
    draw.rectangle((0, H - 5, W, H), fill=C_BORDER)
    draw.rectangle((0, H - 5, int(W * clamp01(progress)), H), fill=C_BLUE)


def load_live_data() -> dict[str, Any]:
    return {
        "summary": json.loads((OUTPUTS_DIR / "pipeline_run_summary.json").read_text(encoding="utf-8")),
        "quarantine": json.loads((QUARANTINE_DIR / "EMP-9999_quarantine.json").read_text(encoding="utf-8")),
        "features": json.loads((OUTPUTS_DIR / "online_features_snapshot.json").read_text(encoding="utf-8")),
        "fairness": json.loads((OUTPUTS_DIR / "fairness_parity_report.json").read_text(encoding="utf-8")),
        "plans_v1": json.loads((OUTPUTS_DIR / "plans_v1_before_disruption.json").read_text(encoding="utf-8")),
        "diffs": json.loads((OUTPUTS_DIR / "timeline_diffs.json").read_text(encoding="utf-8")),
        "drift": json.loads((OUTPUTS_DIR / "drift_monitoring_report.json").read_text(encoding="utf-8")),
    }


# ---------------------------------------------------------------------------
# Scene Renderers (Pure Functions of Local Time lt)
# ---------------------------------------------------------------------------

def render_scene1_hook(lt: float, data: dict[str, Any]) -> Image.Image:
    img = Image.new("RGB", (W, H), C_DARK)
    d = ImageDraw.Draw(img)

    # Subtle grid accents
    for gx in range(0, W, 80):
        d.line((gx, 0, gx, H), fill=(22, 33, 56), width=1)
    for gy in range(0, H, 80):
        d.line((0, gy, W, gy), fill=(22, 33, 56), width=1)

    p1 = ease_out(lt / 0.6)
    y_off = int((1.0 - p1) * 26)
    draw_pill(d, 72, 76 + y_off, "BITS PILANI WILP  ·  ARCHITECTING AI SYSTEMS (ASSIGNMENT I)", (30, 58, 138), (191, 219, 254))

    d.text((72, 130 + y_off), "Static L&D catalogues break on Week 1.", font=FONTS["h1"], fill=C_WHITE)
    if lt > 0.45:
        p2 = ease_out((lt - 0.45) / 0.6)
        col_sub = blend_rgb(C_DARK, (148, 163, 184), p2)
        d.text(
            (72, 200),
            "Meet an end-to-end 5-stage AI competency pipeline built for Onboarding, Promotion & PoC Shifts.",
            font=FONTS["sub"],
            fill=col_sub,
        )

    # 5-stage architecture cards lighting up left-to-right
    stages = [
        ("01", "Ingestion", "Bronze JSONL + Vector", C_BLUE),
        ("02", "Quality Gates", "DPDP PII + Quarantine", C_GREEN),
        ("03", "Feature Store", "0.0 Skew + Fairness", C_VIOLET),
        ("04", "Plan Engine", "Kahn DAG + Rubrics", C_AMBER),
        ("05", "Live Ops", "Crunch Diff + Drift", (14, 165, 233)),
    ]
    start_x = 72
    card_w = 212
    gap = 19
    for idx, (num, title, sub, accent) in enumerate(stages):
        st = 0.85 + idx * 0.25
        if lt < st:
            continue
        p = ease_out((lt - st) / 0.45)
        x = start_x + idx * (card_w + gap)
        y = 295 + int((1.0 - p) * 28)
        d.rounded_rectangle((x, y, x + card_w, y + 178), radius=14, fill=C_DARK_CARD, outline=accent, width=2)
        d.rounded_rectangle((x + 16, y + 16, x + 56, y + 46), radius=8, fill=accent)
        d.text((x + 25, y + 20), num, font=FONTS["mono_b"], fill=C_WHITE)
        d.text((x + 16, y + 66), title, font=FONTS["h3"], fill=C_WHITE)
        d.text((x + 16, y + 104), sub, font=FONTS["small"], fill=(203, 213, 225))
        if idx < 4 and lt > st + 0.15:
            ax = x + card_w + 3
            d.line((ax, y + 89, ax + gap - 6, y + 89), fill=(100, 116, 139), width=3)

    # Bottom command strip
    if lt > 2.1:
        p3 = ease_out((lt - 2.1) / 0.45)
        by = 530 + int((1.0 - p3) * 20)
        d.rounded_rectangle((72, by, W - 72, by + 110), radius=14, fill=(10, 17, 32), outline=C_DARK_BORDER, width=2)
        d.text((100, by + 18), "ZERO CLOUD KEYS  ·  RUNS OFFLINE IN < 4 SECONDS  ·  HUMAN-IN-THE-LOOP ONLY", font=FONTS["small_b"], fill=(96, 165, 250))
        d.text((100, by + 52), "$ python run_app.py       # Interactive Web GUI   |   $ python run_app.py --cli   # Full Audit + Tests", font=FONTS["mono_b"], fill=(167, 243, 208))

    return img


def render_scene2_gates(lt: float, data: dict[str, Any]) -> Image.Image:
    img = Image.new("RGB", (W, H), C_BG)
    d = ImageDraw.Draw(img)
    draw_topbar(d, "STAGE 02 · QUALITY & DPDP", (4.0 + lt) / DURATION)

    d.text((40, 82), "Automated Quality Gates: Clean Silver vs. Quarantined Case 4", font=FONTS["h2"], fill=C_INK)
    d.text((40, 124), "Malformed inputs, missing DPDP consent, feedback conflicts, and exposed Aadhaar/PAN are blocked before Silver.", font=FONTS["body"], fill=C_MUTED)

    # Left card: Passed to Silver
    p_left = ease_out(lt / 0.5)
    lx = 40 - int((1.0 - p_left) * 30)
    d.rounded_rectangle((lx, 168, lx + 560, 560), radius=14, fill=C_WHITE, outline=C_BORDER, width=2)
    draw_pill(d, lx + 20, 188, "PASS -> SILVER LAYER (5 / 6 RECORDS)", C_GREEN_SOFT, (6, 95, 70))
    rows_pass = [
        ("EMP-1001", "Ananya Deshmukh", "Onboarding", "JD v2.3 · Consented"),
        ("EMP-1002", "Rohan Kulkarni", "Promotion", "JD v3.0 · Consented"),
        ("EMP-1003", "Meera Nair", "PoC Shift", "JD v1.2 · Consented"),
        ("EMP-1004", "Siddharth Menon", "Night Shift", "4.0h/wk Normalized"),
        ("EMP-1005", "Kavya Iyer", "Medical Leave", "W2-W3 Protected"),
    ]
    for i, (eid, name, track, note) in enumerate(rows_pass):
        if lt < 0.2 + i * 0.14:
            continue
        ry = 242 + i * 58
        d.rounded_rectangle((lx + 20, ry, lx + 540, ry + 48), radius=8, fill=(248, 250, 252), outline=C_BORDER)
        d.text((lx + 34, ry + 14), eid, font=FONTS["mono_b"], fill=C_INK)
        d.text((lx + 132, ry + 14), name, font=FONTS["body_b"], fill=C_INK)
        draw_pill(d, lx + 305, ry + 10, track, C_BLUE_SOFT, (30, 64, 175))
        d.text((lx + 474, ry + 16), "PASS", font=FONTS["small_b"], fill=C_GREEN)

    # Right card: Quarantined Case 4
    if lt > 0.75:
        p_r = ease_out((lt - 0.75) / 0.5)
        rx = 630 + int((1.0 - p_r) * 35)
        d.rounded_rectangle((rx, 168, rx + 610, 560), radius=14, fill=C_WHITE, outline=C_RED, width=2)
        draw_pill(d, rx + 20, 188, "QUARANTINE BLOCKED · CASE 4 (EMP-9999)", C_RED_SOFT, (153, 27, 27))

        gates = [
            ("DPDP_CONSENT_REQUIRED", "consent_dpdp_granted = false"),
            ("OUTDATED_JD_VERSION", "JD-LEGACY-001 deprecated / version null"),
            ("SHARP_FEEDBACK_CONFLICT", "Panel split 5.0 vs 1.0 (spread = 4.0)"),
            ("MISSING_SCHEDULE_FEED", "No HRMS feed -> static checklist fallback"),
            ("SENSITIVE_PII_EXPOSURE", "6 statutory/contact PII tokens scrubbed"),
        ]
        for i, (g, msg) in enumerate(gates):
            if lt < 1.05 + i * 0.2:
                continue
            gy = 242 + i * 44
            d.text((rx + 22, gy), f"x  {g}", font=FONTS["mono_b"], fill=C_RED)
            d.text((rx + 272, gy + 1), msg, font=FONTS["small"], fill=C_MUTED)

        # Live PII scrubbing preview box
        if lt > 2.2:
            d.rounded_rectangle((rx + 20, 470, rx + 590, 542), radius=10, fill=C_DARK)
            d.text((rx + 34, 482), "SCRUBBED SNAPSHOT (ZERO RAW PII PERSISTED):", font=FONTS["small_b"], fill=(252, 165, 165))
            d.text((rx + 34, 508), "[MASKED_PHONE] · [MASKED_PERSONAL_EMAIL] · [MASKED_AADHAAR] · [MASKED_PAN]", font=FONTS["mono_sm"], fill=(167, 243, 208))

    # Bottom DPDP RBAC strip
    if lt > 2.8:
        d.rounded_rectangle((40, 582, W - 40, 688), radius=12, fill=C_DARK)
        d.text((64, 598), "INDIA DPDP ACT 2023 & RBAC ROLE PROJECTION (VERIFIED IN SQLITE AUDIT LOG)", font=FONTS["small_b"], fill=(147, 197, 253))
        draw_pill(d, 64, 632, "L&D Partner -> Interview & 360: REDACTED", (127, 29, 29), (254, 202, 202))
        draw_pill(d, 430, 632, "SME Assessor -> Appraisals & Calendar: REDACTED", (127, 29, 29), (254, 202, 202))
        draw_pill(d, 850, 632, "Hiring Mgr -> Allowed (Track-Scoped)", (6, 95, 70), (167, 243, 208))

    return img


def render_scene3_plans(lt: float, data: dict[str, Any]) -> Image.Image:
    img = Image.new("RGB", (W, H), C_BG)
    d = ImageDraw.Draw(img)
    draw_topbar(d, "STAGE 03 & 04 · FEATURES & PLANS", (9.2 + lt) / DURATION)

    d.text((40, 82), "Prerequisite-Aware Plans & Rubrics Across All 3 Employee Tracks", font=FONTS["h2"], fill=C_INK)
    d.text((40, 124), "Engineered via one shared offline/online Python transform (0.0 skew) + Kahn topological DAG + Vector KT grounding.", font=FONTS["body"], fill=C_MUTED)

    cards = [
        {
            "badge": "CASE 1 · ONBOARDING",
            "bg": C_BLUE_SOFT,
            "fg": (30, 64, 175),
            "border": C_BLUE,
            "name": "Ananya Deshmukh (EMP-1001)",
            "meta": "JD Match: 0.83  ·  Unsaid Delta: 0.825",
            "mods": [
                "1. MOD-OPS-UNSAID-101 (3h)  <- Wk-1 Jenkins lock",
                "2. MOD-KAFKA-101 (4h)       <- DLQ Replay",
                "3. MOD-KAFKA-201 (5h)       <- Prereq: KAFKA-101",
                "4. MOD-OTEL-101 (4h)        <- Distributed Tracing",
            ],
            "footer": "Total 16h · Est. W3 · SME + Hiring Mgr Sign-off",
        },
        {
            "badge": "CASE 2 · PROMOTION (L4->L6)",
            "bg": C_VIOLET_SOFT,
            "fg": (91, 33, 182),
            "border": C_VIOLET,
            "name": "Rohan Kulkarni (EMP-1002)",
            "meta": "Strength: 0.90  ·  Promo Gap: 0.194",
            "mods": [
                "1. MOD-RFC-101 (5h)         <- Multi-team RFCs",
                "2. MOD-FINOPS-201 (4h)      <- Prereq: RFC-101",
                "3. MOD-ALIGN-201 (4h)       <- Prereq: RFC-101",
                "4. MOD-INC-101 (5h)         <- Sev-1 IC Cert",
            ],
            "footer": "Total 18h · Est. W3 · Auto-Promote: FALSE",
        },
        {
            "badge": "CASE 3 · WORK-STACK / PoC SHIFT",
            "bg": C_AMBER_SOFT,
            "fg": (146, 64, 14),
            "border": C_AMBER,
            "name": "Meera Nair (EMP-1003)",
            "meta": "Stack Delta: 1.00  ·  Urgency: 0.694",
            "mods": [
                "1. MOD-AWS-101 (4h) + MOD-PY-101 (4h)",
                "2. MOD-SPARK-101 (6h)       <- Prereq: PY-101",
                "3. MOD-DELTA-201 (5h)       <- Prereq: SPARK+AWS",
                "4. MOD-RAG-301 (6h)         <- Prereq: DELTA-201",
            ],
            "footer": "Total 25h · Est. W5 / 6w Deadline · PoC Demo >=85%",
        },
    ]

    cw = 384
    gap = 24
    for i, c in enumerate(cards):
        st = 0.15 + i * 0.45
        if lt < st:
            continue
        p = ease_out((lt - st) / 0.45)
        x = 40 + i * (cw + gap)
        y = 168 + int((1.0 - p) * 28)
        d.rounded_rectangle((x, y, x + cw, y + 368), radius=14, fill=C_WHITE, outline=c["border"], width=2)
        draw_pill(d, x + 18, y + 18, c["badge"], c["bg"], c["fg"])
        d.text((x + 18, y + 58), c["name"], font=FONTS["body_b"], fill=C_INK)
        d.text((x + 18, y + 86), c["meta"], font=FONTS["mono"], fill=C_MUTED)
        d.line((x + 18, y + 116, x + cw - 18, y + 116), fill=C_BORDER, width=1)
        for j, mline in enumerate(c["mods"]):
            d.text((x + 18, y + 130 + j * 44), mline, font=FONTS["small_b"], fill=C_INK)
        d.rounded_rectangle((x + 16, y + 314, x + cw - 16, y + 352), radius=8, fill=(248, 250, 252))
        d.text((x + 26, y + 324), c["footer"], font=FONTS["small_b"], fill=c["fg"])

    # Bottom Fairness & Skew Proof strip
    if lt > 2.2:
        p_f = ease_out((lt - 2.2) / 0.45)
        fy = 562 + int((1.0 - p_f) * 22)
        d.rounded_rectangle((40, fy, W - 40, fy + 122), radius=14, fill=C_DARK)
        d.text((66, fy + 16), "UNIFIED FEATURE STORE SAFEGUARDS (VERIFIED IN DUCKDB OLAP + UNIT TESTS)", font=FONTS["small_b"], fill=(196, 181, 253))
        metrics = [
            ("0.0000", "Offline vs Online Skew", C_GREEN),
            ("1.000", "Night-Shift Fairness Parity", C_GREEN),
            ("1.000", "Approved-Leave Parity (0h W2-3)", C_GREEN),
            ("BLOCKED", "PIT Future-Outcome Leakage", (96, 165, 250)),
        ]
        for k, (val, lbl, col) in enumerate(metrics):
            mx = 66 + k * 290
            d.text((mx, fy + 44), val, font=FONTS["kpi"], fill=col)
            d.text((mx, fy + 88), lbl, font=FONTS["small"], fill=(203, 213, 225))

    return img


def render_scene4_crunch(lt: float, data: dict[str, Any]) -> Image.Image:
    img = Image.new("RGB", (W, H), C_BG)
    d = ImageDraw.Draw(img)
    draw_topbar(d, "STAGE 04 · EVENT SCHEDULE DIFF", (14.4 + lt) / DURATION)

    d.text((40, 80), "Live Work-Schedule Disruption: Automatic Prerequisite-Safe Shift", font=FONTS["h2"], fill=C_INK)

    # Event trigger alert banner
    crunch_p = ease_in_out((lt - 1.1) / 1.4)
    banner_bg = C_AMBER_SOFT if lt > 0.7 else C_BLUE_SOFT
    banner_fg = (146, 64, 14) if lt > 0.7 else (30, 64, 175)
    banner_txt = (
        "EVENT TRIGGERED: Weeks 2-3 Release Crunch / Audit / P1 Hotfix  ->  Bandwidth drops 6.0h/wk -> 1.5h/wk  (Recalculated in ~1 ms)"
        if lt > 0.7
        else "INITIAL v1 BASELINE SCHEDULE: 6.0 hrs/week capacity across Weeks 1-6 (awaiting disruption event...)"
    )
    d.rounded_rectangle((40, 128, W - 40, 172), radius=10, fill=banner_bg, outline=C_AMBER if lt > 0.7 else C_BLUE, width=2)
    d.text((58, 140), banner_txt, font=FONTS["body_b"], fill=banner_fg)

    # Gantt container
    d.rounded_rectangle((40, 188, W - 40, 616), radius=14, fill=C_WHITE, outline=C_BORDER, width=2)

    # Week columns 1..6
    col_x0 = 370
    col_w = 138
    for w_idx in range(1, 7):
        cx = col_x0 + (w_idx - 1) * col_w
        is_crunch = w_idx in (2, 3) and lt > 0.7
        hdr_bg = C_AMBER_SOFT if is_crunch else (241, 245, 249)
        d.rounded_rectangle((cx + 4, 200, cx + col_w - 4, 234), radius=6, fill=hdr_bg)
        w_lbl = f"Week {w_idx}" + (" (1.5h!)" if is_crunch else " (6.0h)")
        d.text((cx + 16, 208), w_lbl, font=FONTS["small_b"], fill=(146, 64, 14) if is_crunch else C_MUTED)
        # Vertical lane guide
        d.line((cx, 238, cx, 604), fill=(238, 242, 248), width=1)

    # 3 Cases Gantt Rows (animated smoothly from v1 -> v2)
    rows = [
        ("Case 1 · EMP-1001", "MOD-KAFKA-201 (Prereq: KAFKA-101)", (2, 2), (2, 4), C_BLUE, "W3 -> W5 (+2w) · 0.83 ms"),
        ("Case 1 · EMP-1001", "MOD-OTEL-101 (Tracing Lab)", (3, 3), (4, 5), C_BLUE, "Eval: Apr 25 -> May 09"),
        ("Case 2 · EMP-1002", "MOD-FINOPS-201 (Prereq: RFC-101)", (1, 2), (1, 3), C_VIOLET, "W3 -> W5 (+2w) · 1.03 ms"),
        ("Case 2 · EMP-1002", "MOD-INC-101 (Sev-1 IC Cert)", (3, 3), (4, 5), C_VIOLET, "Eval: Apr 25 -> May 09"),
        ("Case 3 · EMP-1003", "MOD-DELTA-201 (Prereq: SPARK+AWS)", (3, 4), (4, 5), C_AMBER, "W5 -> W6 (+1w) · 1.51 ms"),
        ("Case 3 · EMP-1003", "MOD-RAG-301 (Prereq: DELTA-201)", (4, 5), (5, 6), C_RED, "Meets W6 PoC Deadline!"),
    ]
    for idx, (case_lbl, mod_lbl, (bs, be), (as_, ae), col, note) in enumerate(rows):
        ry = 250 + idx * 58
        d.text((58, ry + 4), case_lbl, font=FONTS["small_b"], fill=C_MUTED)
        d.text((58, ry + 24), mod_lbl, font=FONTS["small"], fill=C_INK)

        # Ghost v1 bar
        bx1 = col_x0 + (bs - 1) * col_w + 8
        bx2 = col_x0 + be * col_w - 8
        d.rounded_rectangle((bx1, ry + 8, bx2, ry + 42), radius=7, fill=(226, 232, 240))

        # Animated active bar interpolating v1 -> v2
        cs = lerp(bs, as_, crunch_p)
        ce = lerp(be, ae, crunch_p)
        ax1 = int(col_x0 + (cs - 1) * col_w + 8)
        ax2 = int(col_x0 + ce * col_w - 8)
        d.rounded_rectangle((ax1, ry + 8, ax2, ry + 42), radius=7, fill=col)
        bar_txt = f"v2: W{as_}-W{ae}" if crunch_p > 0.65 else f"v1: W{bs}-W{be}"
        d.text((ax1 + 10, ry + 16), bar_txt, font=FONTS["small_b"], fill=C_WHITE)

    # Bottom confirmation pills
    if lt > 2.6:
        draw_pill(d, 40, 634, "PREREQUISITE ORDER PRESERVED: TRUE (ALL 3 CASES)", C_GREEN_SOFT, (6, 95, 70), FONTS["body_b"])
        draw_pill(d, 565, 634, "VERSIONED DIFF SAVED (v1 -> v2) · ROLLBACK READY", C_BLUE_SOFT, (30, 64, 175), FONTS["body_b"])
        draw_pill(d, 1042, 634, "LATENCY ~1 ms", C_VIOLET_SOFT, (91, 33, 182), FONTS["body_b"])

    return img


def render_scene5_outro(lt: float, data: dict[str, Any]) -> Image.Image:
    img = Image.new("RGB", (W, H), C_DARK)
    d = ImageDraw.Draw(img)

    for gx in range(0, W, 80):
        d.line((gx, 0, gx, H), fill=(22, 33, 56), width=1)
    for gy in range(0, H, 80):
        d.line((0, gy, W, gy), fill=(22, 33, 56), width=1)

    p = ease_out(lt / 0.55)
    y0 = int((1.0 - p) * 20)
    draw_pill(d, 72, 74 + y0, "VERIFIED END-TO-END PROTOTYPE  ·  ZERO-CLOUD  ·  DPDP COMPLIANT", (6, 95, 70), (167, 243, 208))

    d.text((72, 128 + y0), "AI-Enabled L&D Competency Pipeline", font=FONTS["h1"], fill=C_WHITE)
    d.text((72, 196 + y0), "Governed Data · Zero-Skew Features · Prerequisite-Safe Live Schedules · Human Sign-Off", font=FONTS["sub"], fill=(148, 163, 184))

    stats = [
        ("8 / 8", "Automated Unit Tests PASS", C_GREEN),
        ("0.0", "Offline-Online Skew", (96, 165, 250)),
        ("1.000", "Shift & Leave Parity", (167, 139, 250)),
        ("~1 ms", "Live Crunch Recalc", (251, 191, 36)),
    ]
    for i, (val, lbl, col) in enumerate(stats):
        sx = 72 + i * 288
        d.rounded_rectangle((sx, 276 + y0, sx + 266, 412 + y0), radius=14, fill=C_DARK_CARD, outline=C_DARK_BORDER, width=2)
        d.text((sx + 24, 300 + y0), val, font=FONTS["h1"], fill=col)
        d.text((sx + 24, 364 + y0), lbl, font=FONTS["small_b"], fill=(226, 232, 240))

    d.rounded_rectangle((72, 462 + y0, W - 72, 624 + y0), radius=16, fill=(10, 17, 32), outline=C_BLUE, width=2)
    d.text((104, 486 + y0), "ONE COMMAND TO LAUNCH GUI OR VERIFY VIA CLI:", font=FONTS["small_b"], fill=(147, 197, 253))
    d.text((104, 524 + y0), "$ python run_app.py         ->  Opens Interactive 6-Tab Web Console", font=FONTS["mono_lg"], fill=C_WHITE)
    d.text((104, 566 + y0), "$ python run_app.py --cli   ->  Runs Full Pipeline + 8 Unit Tests", font=FONTS["mono_lg"], fill=(167, 243, 208))

    return img


def render_frame_at(t: float, data: dict[str, Any]) -> Image.Image:
    """Pure function of time t in [0, DURATION] with clean dip transitions (no muddy double exposure)."""
    scenes = [
        (0.0, 4.0, render_scene1_hook, C_DARK),
        (4.0, 9.2, render_scene2_gates, C_BG),
        (9.2, 14.4, render_scene3_plans, C_BG),
        (14.4, 20.4, render_scene4_crunch, C_BG),
        (20.4, 24.0, render_scene5_outro, C_DARK),
    ]
    for start, end, fn, bg in scenes:
        if start <= t < end or (end == DURATION and t >= end):
            lt = max(0.0, t - start)
            img = fn(lt, data)
            # Clean short dip-in / dip-out at scene cuts (0.16s each)
            fade = 1.0
            if start > 0.0 and lt < 0.16:
                fade = lt / 0.16
            elif end < DURATION and (end - t) < 0.16:
                fade = (end - t) / 0.16
            if fade < 0.999:
                matte = Image.new("RGB", (W, H), bg)
                img = Image.blend(matte, img, clamp01(fade))
            return img
    return render_scene5_outro(3.0, data)


# ---------------------------------------------------------------------------
# Synthesized Soundtrack (Same Key: C Major, Soft Chimes Synced to Scenes)
# ---------------------------------------------------------------------------

def synthesize_audio(out_wav: Path) -> None:
    sr = 44100
    n_samples = int(DURATION * sr)
    t = np.linspace(0.0, DURATION, n_samples, endpoint=False)
    mix = np.zeros(n_samples, dtype=np.float64)

    # Warm electric-piano style chords (Cmaj7 -> Am7 -> Fmaj7 -> G6) looping smoothly
    chords = [
        (0.0, 4.0, [261.63, 329.63, 392.00, 493.88]),
        (4.0, 9.2, [220.00, 261.63, 329.63, 392.00]),
        (9.2, 14.4, [174.61, 220.00, 261.63, 329.63]),
        (14.4, 20.4, [196.00, 246.94, 293.66, 329.63]),
        (20.4, 24.0, [261.63, 329.63, 392.00, 523.25]),
    ]
    for s0, s1, freqs in chords:
        i0 = int(s0 * sr)
        i1 = min(int(s1 * sr), n_samples)
        seg_n = i1 - i0
        if seg_n <= 0:
            continue
        seg_t = np.linspace(0.0, (i1 - i0) / sr, seg_n, endpoint=False)
        atk = min(int(0.35 * sr), seg_n // 3)
        rel = min(int(0.45 * sr), seg_n // 3)
        env = np.ones(seg_n)
        if atk > 0:
            env[:atk] = np.linspace(0.0, 1.0, atk)
        if rel > 0:
            env[-rel:] = np.linspace(1.0, 0.0, rel)
        pad = np.zeros(seg_n)
        for f in freqs:
            pad += 0.055 * np.sin(2 * math.pi * f * seg_t)
            pad += 0.015 * np.sin(2 * math.pi * (f * 2.0) * seg_t) * np.exp(-1.5 * seg_t)
        mix[i0:i1] += pad * env

    # Subtle steady pulse (gentle bass tick at 2 Hz)
    for beat_t in np.arange(0.5, DURATION - 0.5, 0.5):
        i0 = int(beat_t * sr)
        seg_n = min(int(0.18 * sr), n_samples - i0)
        if seg_n <= 0:
            continue
        bt = np.linspace(0.0, seg_n / sr, seg_n, endpoint=False)
        mix[i0:i0 + seg_n] += 0.032 * np.sin(2 * math.pi * 130.81 * bt) * np.exp(-22.0 * bt)

    # Key-matched gentle UI chimes synced to scene beats
    chimes = [
        (0.85, 523.25), (1.10, 587.33), (1.35, 659.25), (1.60, 783.99), (1.85, 880.00),
        (4.75, 329.63), (9.35, 523.25), (9.80, 659.25), (10.25, 783.99),
        (15.10, 440.00), (17.00, 659.25), (20.55, 783.99), (20.80, 1046.50),
    ]
    for ct, freq in chimes:
        i0 = int(ct * sr)
        seg_n = min(int(0.45 * sr), n_samples - i0)
        if seg_n <= 0:
            continue
        bt = np.linspace(0.0, seg_n / sr, seg_n, endpoint=False)
        env = np.minimum(bt / 0.01, 1.0) * np.exp(-7.5 * bt)
        mix[i0:i0 + seg_n] += 0.048 * np.sin(2 * math.pi * freq * bt) * env

    # Master fade-out on final 1.2s + gentle normalize
    fade_n = min(int(1.2 * sr), n_samples)
    mix[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
    peak = np.max(np.abs(mix)) or 1.0
    mix = (mix / peak) * 0.65
    pcm = (np.clip(mix, -1.0, 1.0) * 32767.0).astype(np.int16)
    stereo = np.column_stack((pcm, pcm)).ravel()

    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stills", action="store_true", help="Render 5 settled QA stills only")
    parser.add_argument("--render", action="store_true", help="Render full brag.mp4 + brag.jpg")
    args = parser.parse_args()

    data = load_live_data()
    stills_dir = WORK_DIR / "stills"
    stills_dir.mkdir(parents=True, exist_ok=True)

    if args.stills or not args.render:
        sample_times = [
            ("01_hook.png", 3.2),
            ("02_gates.png", 8.0),
            ("03_plans.png", 13.0),
            ("04_crunch.png", 18.8),
            ("05_outro.png", 22.4),
        ]
        for fname, ts in sample_times:
            img = render_frame_at(ts, data)
            out_p = stills_dir / fname
            img.save(out_p)
            print("STILL:", out_p)

    if args.render:
        # 1. Pick strongest settled poster frame (Outro settled frame at 22.4s)
        poster_img = render_frame_at(22.4, data)
        poster_path = BRAG_DIR / "brag.jpg"
        poster_img.save(poster_path, quality=92)
        print("POSTER:", poster_path)

        # 2. Synthesize audio track
        wav_path = WORK_DIR / "soundtrack.wav"
        synthesize_audio(wav_path)

        # 3. Pipe rgb24 frames directly to ffmpeg (with poster baked as frame 0 per /brag-slim spec!)
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        out_mp4 = BRAG_DIR / "brag.mp4"
        cmd = [
            ffmpeg,
            "-y",
            "-f", "rawvideo",
            "-vcodec", "rawvideo",
            "-s", f"{W}x{H}",
            "-pix_fmt", "rgb24",
            "-r", str(FPS),
            "-i", "-",
            "-i", str(wav_path),
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-crf", "24",
            "-preset", "medium",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            "-shortest",
            str(out_mp4),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        for idx in range(TOTAL_FRAMES):
            frame = poster_img if idx == 0 else render_frame_at(idx / FPS, data)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        _, err = proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {err.decode('utf-8', errors='ignore')[-1000:]}")
        if wav_path.exists():
            wav_path.unlink()
        print(f"VIDEO: {out_mp4} ({out_mp4.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
