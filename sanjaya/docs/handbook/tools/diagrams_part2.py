"""Diagrams for chapters 5 to 9. Chart values come from the stored evidence file."""

import json
import math
from pathlib import Path

from svg import MUTED, Canvas

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence" / "handbook_evidence.json"
BLUE, AMBER, GREY, TEAL = "#174a92", "#a15c00", "#6b7a89", "#0b5f5a"


def _polyline(c, points, color, width=2.0, dashed=False):
    coords = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    dash = ' stroke-dasharray="5 3"' if dashed else ""
    c.raw(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="{width}"{dash}/>')


def _axes(c, x0, y0, x1, y1, xticks, yticks, xlabel, ylabel):
    """Draw a frame and grid. xticks / yticks are (pixel, label) pairs; y0 is the bottom edge."""
    for py, label in yticks:
        c.line(x0, py, x1, py, color="#dfe5ea")
        c.text(x0 - 6, py + 3.5, label, 9.2, "end", color=MUTED)
    for px, label in xticks:
        c.line(px, y0, px, y0 + 4)
        c.text(px, y0 + 16, label, 9.2, "middle", color=MUTED)
    c.line(x0, y0, x1, y0)
    c.line(x0, y0, x0, y1)
    c.text((x0 + x1) / 2, y0 + 32, xlabel, 9.8, "middle", color=MUTED)
    c.text(x0 - 6, y1 - 10, ylabel, 9.8, "start", color=MUTED)


def refresh_flow():
    c = Canvas(680, 470)
    c.box(220, 6, 240, 40, "Refresh requested", "POST /api/refresh, for each group")
    c.box(30, 80, 250, 40, "Did this group answer 403 before?", kind="white")
    c.box(30, 152, 250, 40, "Fetched less than 2 hours ago?", kind="white")
    c.box(30, 224, 250, 40, "Download JSON or CSV", "30 second time limit", kind="public")
    c.box(30, 296, 250, 40, "Check every record", "required fields and value ranges", kind="white")
    c.box(420, 80, 240, 40, "Skip: do not ask again", "policy skip, keep cached records")
    c.box(420, 152, 240, 40, "Skip: too soon", "keep cached records")
    c.box(420, 224, 240, 40, "Failed: keep cached records", "the error is written to the status", kind="bad")
    c.arrow((250, 46), (155, 78))
    c.arrow((155, 120), (155, 150), label="no", at=(166, 139), anchor="start")
    c.arrow((155, 192), (155, 222), label="no", at=(166, 211), anchor="start")
    c.arrow((155, 264), (155, 294))
    c.arrow((280, 100), (418, 100), label="yes")
    c.arrow((280, 172), (418, 172), label="yes")
    c.arrow((280, 244), (418, 244), label="error")
    c.box(30, 368, 250, 46, "Merge by NORAD ID", "newer epoch wins, older is rejected", kind="public")
    c.arrow((155, 336), (155, 366), label="valid records", at=(166, 355), anchor="start")
    c.box(330, 348, 330, 46, "At least one group refreshed", "save, rebuild caches, screen again", kind="good")
    c.box(330, 412, 330, 46, "Nothing refreshed", "only the metadata file is rewritten")
    c.arrow((280, 384), (328, 372))
    c.arrow((280, 398), (328, 428))
    return "The refresh decision for each CelesTrak group.", c.svg()


def freshness_states():
    c = Canvas(680, 330)
    rows = [
        ("SOURCE UNAVAILABLE", "No catalogue, or no group produced a usable record", "bad"),
        ("LAST KNOWN DATA", "No position calculation in the last 120 seconds", "bad"),
        ("STALE ELEMENTS", "Even the newest element epoch is 48 hours old or more", "simulated"),
        ("DATA REFRESH DUE", "Download is 6480 s old or more (90% of 2 hours), or unknown", "simulated"),
        ("LIVE PROPAGATION", "None of the above", "good"),
    ]
    for i, (name, rule, kind) in enumerate(rows):
        y = 10 + i * 62
        c.box(30, y, 180, 42, name, kind=kind)
        c.box(250, y, 410, 42, rule, kind="white")
        c.arrow((248, y + 21), (212, y + 21), label="if", at=(230, y + 16))
        if i < 4:
            c.arrow((120, y + 42), (120, y + 60), label="otherwise", at=(128, y + 55), anchor="start")
    return "Freshness status: the rules are tried from the top and the first match wins.", c.svg()


def propagation_loop():
    c = Canvas(680, 340)
    c.box(230, 6, 220, 48, "OMM catalogue", "same records for both sides", kind="public")
    c.text(165, 84, "Python server", 11, "middle", True)
    c.text(515, 84, "Browser", 11, "middle", True)
    c.box(40, 94, 250, 48, "sgp4 library", "positions for all 2120 objects", kind="predicted")
    c.box(390, 94, 250, 48, "satellite.js", "positions for the drawn subset", kind="predicted")
    c.arrow((250, 54), (165, 78))
    c.arrow((430, 54), (515, 78))
    c.box(40, 188, 250, 48, "/api/positions", "payload cached for under 1 second")
    c.box(390, 188, 250, 48, "Every 2 seconds", "move markers, turn the Earth", kind="predicted")
    c.arrow((165, 142), (165, 186))
    c.arrow((515, 142), (515, 186))
    c.text(340, 212, "fetched every 30 s", 9.4, "middle", color=MUTED)
    c.box(390, 274, 250, 48, "Every 30 seconds", "redraw the selected orbit line")
    c.arrow((515, 236), (515, 272))
    c.box(40, 274, 250, 48, "Used for", "counts, status word, clock correction")
    c.arrow((165, 236), (165, 272))
    return "Two SGP4 implementations work from one catalogue.", c.svg()


def screening_funnel():
    c = Canvas(680, 430)
    steps = [
        (600, "2120 objects", "about 2.2 million possible pairs", "public"),
        (520, "Step 1: positions every 10 s for 4 hours", "SGP4 for the whole catalogue at once", "predicted"),
        (440, "Step 2: neighbour search at each step (k-d tree)", "keep only pairs inside the search radius", "predicted"),
        (360, "Step 3: straight-line estimate", "519 candidate pairs, 576 intervals survive", "predicted"),
        (320, "Step 4: refine the exact minimum", "bounded one-dimensional optimiser", "predicted"),
    ]
    y = 8
    for width, title, detail, kind in steps:
        c.box(340 - width / 2, y, width, 46, title, detail, kind=kind)
        if y < 260:
            c.arrow((340, y + 46), (340, y + 66))
        y += 68
    c.box(40, 362, 290, 58, "329 fast events", "relative speed at least 1 km/s", "3 High, 80 Medium, 246 Low", kind="good")
    c.box(350, 362, 290, 58, "59 slow pairs", "below 1 km/s (flying together)", "listed separately, not shown as alerts")
    c.arrow((300, 326), (200, 360))
    c.arrow((380, 326), (480, 360))
    return "The screening funnel with the counts of the stored run.", c.svg()


def tca_sampling():
    c = Canvas(680, 320)
    x0, x1, y0, y1 = 60, 650, 260, 30
    miss, speed = 0.461, 14.935
    def px(t): return x0 + (t + 8) / 16 * (x1 - x0)
    def py(d): return y0 - d / 120 * (y0 - y1)
    _axes(c, x0, y0, x1, y1,
          [(px(t), f"{t:+d}" if t else "TCA") for t in range(-8, 9, 2)],
          [(py(d), str(d)) for d in range(0, 121, 30)],
          "seconds from closest approach", "separation (km)")
    curve = [(px(-8 + i * 0.1), py(math.hypot(miss, speed * (-8 + i * 0.1)))) for i in range(161)]
    _polyline(c, curve, TEAL)
    for t, anchor, dx in [(-4, "end", -10), (6, "start", 10)]:
        d = math.hypot(miss, speed * t)
        c.circle(px(t), py(d), 5, AMBER, AMBER)
        c.text(px(t) + dx, py(d) + 4, f"10 s sample: {d:.0f} km", 10, anchor, color=AMBER)
    c.circle(px(0), py(miss), 5, "#9a2f1f", "#9a2f1f")
    c.text(px(0) + 14, py(miss) - 24, "true minimum 0.46 km", 10, "start", True, "#9a2f1f")
    c.arrow((px(0) + 12, py(miss) - 20), (px(0) + 5, py(miss) - 6))
    return ("Why samples are not enough. An illustration using the speed (14.94 km/s) and miss distance (0.46 km) of the closest "
            "stored event: two samples 10 s apart can both be tens of kilometres away from the real minimum."), c.svg()


def covariance_growth():
    data = json.loads(EVIDENCE.read_text(encoding="utf-8"))
    points_a = data["covariance_growth"]["object_a"]["points"]
    minutes = [p["minutes"] for p in points_a]
    sigma = [p["sigma_ric_km"] for p in points_a]
    c = Canvas(680, 320)
    x0, x1, y0, y1 = 60, 560, 260, 30
    def px(t): return x0 + t / 30 * (x1 - x0)
    def py(v): return y0 - v / 8 * (y0 - y1)
    _axes(c, x0, y0, x1, y1, [(px(t), str(t)) for t in minutes], [(py(v), str(v)) for v in range(0, 9, 2)],
          "minutes after the start of the experiment", "position uncertainty, 1 sigma (km)")
    for index, (name, color, dashed) in enumerate([("Radial", BLUE, False), ("In-track", AMBER, False), ("Cross-track", GREY, True)]):
        points = [(px(t), py(s[index])) for t, s in zip(minutes, sigma)]
        _polyline(c, points, color, dashed=dashed)
        for x, y in points:
            c.circle(x, y, 2.6, color, color)
        c.text(points[-1][0] + 8, points[-1][1] + 4, f"{name} {sigma[-1][index]:.1f} km", 10, color=color)
    return "Simulated uncertainty of object 30802 over the 30-minute arc, with no observations and no process noise.", c.svg()


def nis_series():
    data = json.loads(EVIDENCE.read_text(encoding="utf-8"))["demo_detector_series"]
    threshold = 12.144258814567582
    c = Canvas(680, 330)
    x0, x1, y0, y1 = 60, 560, 268, 30
    def px(t): return x0 + t / 1500 * (x1 - x0)
    def py(v): return y0 - v / 32 * (y0 - y1)
    _axes(c, x0, y0, x1, y1, [(px(t), str(t)) for t in range(0, 1501, 300)], [(py(v), str(v)) for v in range(0, 33, 8)],
          "seconds after the start of the experiment", "NIS (no unit)")
    c.line(px(300), y0, px(300), y1, color="#9a2f1f", dashed=True)
    c.text(px(300) + 5, y1 + 12, "hidden velocity change (33741)", 9.6, color="#9a2f1f")
    c.line(x0, py(threshold), x1, py(threshold), color="#17202b", dashed=True)
    c.text(x1 + 6, py(threshold) + 4, "threshold 12.14", 10)
    for key, color, name in [("object_a", BLUE, "30802 (control)"), ("object_b", AMBER, "33741")]:
        s = data[key]
        points = [(px(t), py(v)) for t, v in zip(s["offsets"], s["nis"])]
        _polyline(c, points, color)
        for (x, y), v in zip(points, s["nis"]):
            c.circle(x, y, 3, color if v > threshold else "#ffffff", color, 1.4)
        c.text(points[-1][0] + 8, points[-1][1] + 4, name, 10, color=color)
    tx, ty = px(1140), py(13.15)
    c.arrow((tx - 80, ty - 52), (tx - 4, ty - 7))
    c.text(tx - 82, ty - 56, "third value in a row above: flagged at 1140 s", 9.8, "middle")
    return "The simulated detector in the demonstration replay. Filled dots are above the threshold.", c.svg()


def anomaly_tree():
    c = Canvas(680, 300)
    c.box(220, 6, 240, 44, "New position fix", "compute NIS for this time step", kind="simulated")
    c.box(220, 84, 240, 40, "NIS above the threshold?", kind="white")
    c.arrow((340, 50), (340, 82))
    c.box(40, 160, 220, 40, "Reset the counter to zero", kind="plain")
    c.box(420, 160, 220, 40, "Add one to the counter", kind="plain")
    c.arrow((260, 124), (160, 158), label="no", at=(196, 136))
    c.arrow((420, 124), (520, 158), label="yes", at=(488, 136))
    c.box(420, 236, 220, 46, "Counter reaches 3", "PERSISTENT_MANOEUVRE", kind="bad")
    c.arrow((530, 200), (530, 234))
    c.box(30, 236, 170, 46, "At the end: none high", "NO_ANOMALY", kind="good")
    c.box(214, 236, 190, 46, "Some high, never 3", "ISOLATED_OUTLIER", kind="simulated")
    c.arrow((110, 200), (110, 234))
    c.arrow((190, 200), (290, 234))
    return "The detector's decision rule. One high value alone can never raise the flag.", c.svg()


DIAGRAMS = {
    "refresh_flow": refresh_flow,
    "freshness_states": freshness_states,
    "propagation_loop": propagation_loop,
    "screening_funnel": screening_funnel,
    "tca_sampling": tca_sampling,
    "covariance_growth": covariance_growth,
    "nis_series": nis_series,
    "anomaly_tree": anomaly_tree,
}
