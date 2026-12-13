"""Diagrams for chapters 1 to 4."""

from svg import MUTED, Canvas


def sda_loop():
    c = Canvas(680, 300)
    c.box(260, 8, 160, 52, "1. Observe", "sensors measure objects", kind="simulated")
    c.box(480, 82, 170, 52, "2. Estimate", "where is it, how sure?", kind="simulated")
    c.box(420, 200, 170, 52, "3. Predict", "where will it be?", kind="predicted")
    c.box(90, 200, 170, 52, "4. Decide", "is the approach a concern?", kind="predicted")
    c.box(30, 82, 170, 52, "5. Retask", "what to observe next?", kind="simulated")
    c.arrow((420, 40), (550, 80))
    c.arrow((570, 134), (520, 198))
    c.arrow((418, 226), (262, 226))
    c.arrow((160, 198), (115, 136))
    c.arrow((140, 80), (258, 40))
    c.text(340, 128, "Space Domain Awareness", 13, "middle", True)
    c.text(340, 146, "is a loop, not a one-time picture", 10.5, "middle", color=MUTED)
    c.key(150, 288, "predicted", "simulated")
    return "The Space Domain Awareness loop. Colours show how SANJAYA handles each stage.", c.svg()


def architecture():
    c = Canvas(680, 430)
    c.text(8, 16, "Web browser (your screen)", 11, bold=True)
    c.rect(8, 24, 664, 112, "white")
    for i, (name, a, b) in enumerate([
        ("app.js", "start-up, timers,", "server sync"),
        ("dashboard.js", "list, details,", "conjunctions"),
        ("globe.js", "3D Earth", "(Three.js)"),
        ("retasking.js", "experiment", "panels"),
        ("guided_tour.js", "9-step demo", "learn_sanjaya.js"),
    ]):
        c.box(18 + i * 130, 40, 122, 80, name, a, b, kind="plain")
    c.arrow((340, 138), (340, 184), both=True, label="HTTP requests, JSON answers", at=(436, 165))
    c.text(8, 180, "Python server (backend/main.py)", 11, bold=True)
    c.rect(8, 188, 664, 150, "white")
    c.box(18, 198, 644, 34, "SanjayaService and the HTTP handler", kind="plain")
    for i, (name, a, b, kind) in enumerate([
        ("ingestion/", "download and check", "orbital elements", "public"),
        ("orbital/", "SGP4 positions", "at a given time", "predicted"),
        ("screening/", "find predicted", "close approaches", "predicted"),
        ("retasking/", "simulated sensor", "experiment", "simulated"),
    ]):
        c.box(18 + i * 163, 248, 155, 78, name, a, b, kind=kind)
        c.arrow((95 + i * 163, 232), (95 + i * 163, 246))
    c.box(18, 366, 300, 54, "data/*.json files", "catalogue, metadata, positions, events", kind="plain")
    c.box(362, 366, 300, 54, "Internet (only for refresh)", "CelesTrak; optional Space-Track, N2YO", kind="public", dashed=True)
    c.arrow((168, 340), (168, 364), both=True)
    c.arrow((510, 364), (510, 340), dashed=True)
    return "System architecture: one browser page, one Python process and four JSON files.", c.svg()


def lineage():
    c = Canvas(680, 372)
    c.box(210, 8, 260, 46, "CelesTrak OMM records", "orbital elements of 2120 objects", kind="public")
    c.box(60, 100, 170, 56, "SGP4 positions", "globe, object details", kind="predicted")
    c.box(255, 100, 170, 56, "Screening", "TCA and miss distance", kind="predicted")
    c.box(450, 100, 170, 56, "Cowell + J2 path", "experiment's orbit model", kind="predicted")
    c.arrow((250, 54), (145, 98))
    c.arrow((340, 54), (340, 98))
    c.arrow((430, 54), (535, 98))
    c.line(8, 188, 672, 188, color="#8a5a00", dashed=True)
    c.text(340, 183, "below this line, every sensor value is invented under stated assumptions", 9.4, "middle", color="#8a5a00")
    c.box(20, 210, 200, 56, "Starting uncertainty", "covariance profile", kind="simulated")
    c.box(240, 210, 200, 56, "Hidden velocity change", "and 3D position fixes", kind="simulated")
    c.box(460, 210, 200, 56, "Laser range readings", "from the Almaty station", kind="simulated")
    c.box(240, 300, 200, 46, "Filter and policies", "estimates, entropy, choice", kind="simulated")
    c.arrow((535, 156), (535, 208))
    c.arrow((120, 266), (238, 318))
    c.arrow((340, 266), (340, 298))
    c.arrow((560, 266), (442, 318))
    c.key(150, 366, "public", "predicted", "simulated")
    return "Data lineage: what is real, what is predicted and what is simulated.", c.svg()


def orbit_elements():
    c = Canvas(680, 292)
    # Left: shape of the orbit in its own plane.
    c.text(170, 16, "Shape and position (inside the orbit plane)", 11, "middle", True)
    c.raw('<ellipse cx="165" cy="145" rx="130" ry="92" fill="none" stroke="#0b5f5a" stroke-width="1.8"/>')
    c.circle(103, 145, 34, "#cfe3f7", "#174a92")
    c.text(103, 149, "Earth", 10, "middle")
    c.line(35, 145, 295, 145, dashed=True)
    c.circle(35, 145, 4, "#17202b")
    c.text(22, 134, "perigee", 9.6)
    c.circle(295, 145, 4, "#17202b")
    c.text(318, 134, "apogee", 9.6, "end")
    c.circle(100, 66, 5, "#b97a12")
    c.text(92, 52, "satellite", 9.6, "middle")
    c.line(103, 145, 100, 68, color="#b97a12")
    c.path("M 73 145 A 30 30 0 0 1 102 115", stroke="#b97a12")
    c.text(110, 100, "true anomaly", 9.4, color="#8a5a00")
    c.text(165, 262, "Eccentricity: how stretched the ellipse is (0 = circle).", 9.8, "middle", color=MUTED)
    c.text(165, 278, "Mean motion: how many laps per day.", 9.8, "middle", color=MUTED)
    # Right: orientation of the plane.
    c.text(510, 16, "Orientation (how the plane is tilted)", 11, "middle", True)
    c.circle(510, 145, 60, "#cfe3f7", "#174a92")
    c.raw('<ellipse cx="510" cy="145" rx="140" ry="30" fill="none" stroke="#174a92" stroke-width="1" stroke-dasharray="5 3"/>')
    c.raw('<ellipse cx="510" cy="145" rx="130" ry="46" fill="none" stroke="#0b5f5a" stroke-width="1.8" transform="rotate(-34 510 145)"/>')
    c.text(662, 175, "equator", 9.6, "end", color="#174a92")
    c.text(632, 56, "orbit plane", 9.6, color="#0b5f5a")
    c.arrow((510, 145), (655, 145))
    c.text(668, 140, "reference direction", 9.2, "end", color=MUTED)
    c.path("M 578 145 A 68 68 0 0 0 566 107", stroke="#b97a12", width=1.6)
    c.text(584, 104, "inclination", 9.6, color="#8a5a00")
    c.text(510, 262, "Inclination: tilt from the equator.", 9.8, "middle", color=MUTED)
    c.text(510, 278, "RAAN: where the plane crosses the equator going north.", 9.8, "middle", color=MUTED)
    return "The orbital elements stored in an OMM record (schematic, not to scale).", c.svg()


def frames():
    c = Canvas(680, 298)
    c.box(24, 60, 180, 78, "TEME", "origin: Earth centre", "axes do not spin with Earth", "SGP4 output is here", kind="predicted")
    c.box(250, 60, 180, 78, "Earth-fixed (PEF)", "origin: Earth centre", "axes spin with Earth", "the station sits still here")
    c.box(476, 60, 180, 78, "SEZ", "origin: ground station", "South, East, Zenith", "gives elevation and azimuth")
    c.arrow((206, 99), (248, 99))
    c.arrow((432, 99), (474, 99))
    c.text(227, 36, "rotate by GMST", 9.8, "middle", color=MUTED)
    c.text(227, 49, "teme_to_ecef_matrix", 9.2, "middle", color=MUTED)
    c.text(453, 36, "tilt to the station", 9.8, "middle", color=MUTED)
    c.text(453, 49, "ecef_to_sez_matrix", 9.2, "middle", color=MUTED)
    c.box(24, 200, 180, 78, "RIC", "origin: the object itself", "Radial, In-track, Cross-track", "used for uncertainty", kind="simulated")
    c.arrow((114, 198), (114, 140), label="ric_to_teme_matrix", at=(172, 172))
    # RIC sketch
    c.path("M 270 270 Q 420 170 600 262", stroke="#0b5f5a", width=1.8)
    c.circle(432, 213, 6, "#b97a12")
    c.arrow((432, 213), (432, 160))
    c.arrow((432, 213), (508, 222))
    c.arrow((432, 213), (385, 246))
    c.text(440, 164, "R: away from Earth", 9.8)
    c.text(512, 214, "I: direction of travel", 9.8)
    c.text(385, 288, "C: sideways, out of the orbit plane", 9.8, "middle")
    c.text(612, 278, "orbit", 9.8, "end", color="#0b5f5a")
    return "The four reference frames used by SANJAYA.", c.svg()


def deployment():
    c = Canvas(680, 230)
    c.rect(8, 22, 500, 196, "white")
    c.text(16, 16, "One computer (Windows laptop)", 11, bold=True)
    c.box(26, 48, 200, 70, "Web browser", "http://127.0.0.1:8765", "/frontend/")
    c.box(290, 48, 200, 70, "python -m backend.main", "ThreadingHTTPServer", "API and static files")
    c.arrow((228, 83), (288, 83), both=True)
    c.box(26, 148, 200, 54, "frontend/ folder", "page, scripts, fonts, Earth model")
    c.box(290, 148, 200, 54, "data/ folder", "four JSON files, no database")
    c.arrow((126, 146), (300, 120))
    c.arrow((390, 120), (390, 146), both=True)
    c.box(546, 48, 126, 70, "Internet", "needed only for", "data refresh", kind="public", dashed=True)
    c.arrow((492, 83), (544, 83), dashed=True)
    return "Deployment: everything runs on one machine.", c.svg()


DIAGRAMS = {
    "sda_loop": sda_loop,
    "architecture": architecture,
    "lineage": lineage,
    "orbit_elements": orbit_elements,
    "frames": frames,
    "deployment": deployment,
}
