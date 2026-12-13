"""Tiny SVG drawing helper for the handbook diagrams. Raises if a label would overflow its box."""

from __future__ import annotations

import html

INK = "#17202b"
MUTED = "#4a5a68"
KINDS = {
    "public": ("#dbe8fb", "#174a92"),
    "predicted": ("#d5f0ee", "#0b5f5a"),
    "simulated": ("#ffe9bd", "#8a5a00"),
    "plain": ("#f1f4f6", "#5d6b78"),
    "bad": ("#fbe0dc", "#9a2f1f"),
    "good": ("#e0f2e5", "#2c6b43"),
    "white": ("#ffffff", "#5d6b78"),
}
_MARKERS = (
    '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
    'orient="auto-start-reverse"><path d="M0 1L10 5L0 9z" fill="#4a5a68"/></marker></defs>'
)


def width_of(text: str, size: float, bold: bool = False) -> float:
    return len(text) * size * (0.56 if bold else 0.515)


class Canvas:
    def __init__(self, width: int = 680, height: int = 300) -> None:
        self.width, self.height = width, height
        self.parts: list[str] = []

    def raw(self, markup: str) -> None:
        self.parts.append(markup)

    def text(self, x, y, value, size=11, anchor="start", bold=False, color=INK, italic=False) -> None:
        weight = ' font-weight="700"' if bold else ""
        style = ' font-style="italic"' if italic else ""
        self.parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" fill="{color}"{weight}{style}>'
            f"{html.escape(value)}</text>"
        )

    def rect(self, x, y, w, h, kind="plain", rx=5, dashed=False) -> None:
        fill, stroke = KINDS[kind]
        dash = ' stroke-dasharray="5 3"' if dashed else ""
        self.parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="1.2"{dash}/>'
        )

    def box(self, x, y, w, h, title, *lines, kind="plain", size=10.2, dashed=False) -> None:
        for value, bold, s in [(title, True, size + 0.8)] + [(l, False, size) for l in lines]:
            assert width_of(value, s, bold) <= w - 6, f"label too wide for box: {value!r} ({w}px)"
        self.rect(x, y, w, h, kind, dashed=dashed)
        step = size + 3.6
        top = y + (h - step * (len(lines) + 1)) / 2 + size
        assert step * (len(lines) + 1) <= h, f"box too short: {title!r}"
        self.text(x + w / 2, round(top, 1), title, size + 0.8, "middle", True)
        for i, value in enumerate(lines, 1):
            self.text(x + w / 2, round(top + i * step, 1), value, size, "middle")

    def line(self, x1, y1, x2, y2, color=MUTED, width=1.2, dashed=False, arrow=False) -> None:
        dash = ' stroke-dasharray="5 3"' if dashed else ""
        head = ' marker-end="url(#ah)"' if arrow else ""
        self.parts.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{width}"{dash}{head}/>'
        )

    def arrow(self, *points, label="", at=None, dashed=False, anchor="middle", size=9.4, both=False) -> None:
        """Polyline arrow through the given (x, y) points."""
        coords = " ".join(f"{x},{y}" for x, y in points)
        dash = ' stroke-dasharray="5 3"' if dashed else ""
        start = ' marker-start="url(#ah)"' if both else ""
        self.parts.append(
            f'<polyline points="{coords}" fill="none" stroke="{MUTED}" stroke-width="1.4"{dash} '
            f'marker-end="url(#ah)"{start}/>'
        )
        if label:
            if at is None:
                (x1, y1), (x2, y2) = points[0], points[1]
                at = ((x1 + x2) / 2, (y1 + y2) / 2 - 4)
            self.text(at[0], at[1], label, size, anchor, color=MUTED)

    def circle(self, x, y, r, fill="#ffffff", stroke=MUTED, width=1.2, dashed=False) -> None:
        dash = ' stroke-dasharray="4 3"' if dashed else ""
        self.parts.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{width}"{dash}/>')

    def path(self, d, stroke=MUTED, width=1.2, fill="none", dashed=False, arrow=False, opacity=1.0) -> None:
        dash = ' stroke-dasharray="5 3"' if dashed else ""
        head = ' marker-end="url(#ah)"' if arrow else ""
        self.parts.append(
            f'<path d="{d}" fill="{fill}" fill-opacity="{opacity}" stroke="{stroke}" stroke-width="{width}"{dash}{head}/>'
        )

    def key(self, x, y, *kinds) -> None:
        names = {"public": "PUBLIC data", "predicted": "PREDICTED by a model", "simulated": "SIMULATED", "plain": "software / people"}
        for kind in kinds:
            self.rect(x, y - 9, 12, 11, kind, rx=2)
            self.text(x + 17, y, names[kind], 9.4, color=MUTED)
            x += 30 + width_of(names[kind], 9.4)

    def svg(self) -> str:
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" width="{self.width}" '
            f'font-family="Segoe UI, Arial, sans-serif">{_MARKERS}{"".join(self.parts)}</svg>'
        )
