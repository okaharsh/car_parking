# Frozen live-catalogue snapshot, 9 December 2026

Copied from the committed `data/` files at commit 4413645 so that tests do not
read the live SQLite store, which ingestion changes.

- `omm_catalogue.json.gz`: the 3114 public CelesTrak GP records, unaltered.
- `omm_metadata.json`: their retrieval metadata, unaltered.
- `conjunction_events.json`: the screening run's metadata only; the event list
  is left empty because no test reads it.

Do not regenerate from live data.
