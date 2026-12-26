# Frozen Closed-Loop Geometry Fixture, 9 December 2026

Contains the 8 evenly spaced relative-velocity conjunction events from the committed
December 9 screening baseline (`data/conjunction_events.json` at commit `6f6b5a8` /
`4413645`) and their 16 corresponding unmodified CelesTrak OMM records from
`tests/fixtures/live_snapshot_20261209/omm_catalogue.json.gz`.

Used by `tests/test_closed_loop.py` so deterministic tests do not depend on
mutable live runtime `data/conjunction_events.json` or `data/omm_catalogue.json`.
