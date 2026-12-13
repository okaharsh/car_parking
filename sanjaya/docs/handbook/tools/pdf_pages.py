"""Reads the page number of every named destination from the PDF Chrome wrote (uncompressed object dictionaries)."""

from __future__ import annotations

import json
import re
from pathlib import Path

BOOK = Path(__file__).resolve().parent.parent
data = (BOOK / "SANJAYA_Project_Handbook.pdf").read_bytes()

objects = {int(m.group(1)): m.group(2) for m in re.finditer(rb"(?m)^(\d+) 0 obj\b(.*?)endobj", data, re.S)}
catalog = next(body for body in objects.values() if re.search(rb"/Type\s*/Catalog", body))


def page_order(ref: int) -> list[int]:
    body = objects[ref]
    kids = re.search(rb"/Kids\s*\[(.*?)\]", body, re.S)
    if not kids:
        return [ref]
    return [page for kid in re.findall(rb"(\d+) 0 R", kids.group(1)) for page in page_order(int(kid))]


order = page_order(int(re.search(rb"/Pages (\d+) 0 R", catalog).group(1)))
dests = re.search(rb"/Dests (\d+) 0 R", catalog)
body = objects[int(dests.group(1))] if dests else catalog
pages = {
    name.decode(): order.index(int(ref)) + 1
    for name, ref in re.findall(rb"/(c\d+(?:-s\d+)?)\s*\[(\d+) 0 R", body)
}
(BOOK / "build" / "pages.json").write_text(json.dumps(pages), encoding="utf-8")
print(f"pages={len(order)} headings_located={len(pages)}")
