"""All handbook diagrams. Each function returns (caption, svg). Add new ones to the part modules."""

from __future__ import annotations

import diagrams_part1
import diagrams_part2
import diagrams_part3

DIAGRAMS = {}
TABLES = {}
for module in (diagrams_part1, diagrams_part2, diagrams_part3):
    DIAGRAMS.update(module.DIAGRAMS)
    TABLES.update(getattr(module, "TABLES", {}))
