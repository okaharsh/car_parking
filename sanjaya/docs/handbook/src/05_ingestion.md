# 5. Getting the data: ingestion and freshness

Everything SANJAYA shows starts with a list of orbits. This chapter explains where that list comes from, how it is checked, how it is stored, and how the application tells you how old it is.

## 5.1 What it means

::: term Ingestion
Bringing data from outside into your own system: download it, check it, and store it in a form the rest of the program can use.
:::

::: term Catalogue
A list of known space objects with the numbers that describe each orbit. SANJAYA's catalogue is one file, `data/omm_catalogue.json`, with 2120 records.
:::

::: term OMM (Orbit Mean-Elements Message)
A standard format, defined by the CCSDS space-data standards body, for publishing orbital elements. Each record has named fields such as `EPOCH` and `MEAN_MOTION`. It replaces the old two-line text format (TLE), which packed the same information into fixed character columns.
:::

::: term JSON and CSV
Two plain-text data formats. **JSON** stores named values and lists, for example `{"NORAD_CAT_ID": 25544}`. **CSV** stores a table with one row per line and commas between columns.
:::

::: term NORAD catalogue number
A number that identifies one tracked object, for example 25544 for the International Space Station. SANJAYA uses it as the unique key of every record. The **international designator** (`OBJECT_ID`, for example 1998-067A) says in which launch the object went up.
:::

## 5.2 Where the data comes from [PUBLIC]

The main source is **CelesTrak**, a public website that republishes orbital elements. SANJAYA asks it for five named *groups* of objects (`DEFAULT_GROUPS` in `backend/ingestion/fetch_omm.py`).

| Group | What it holds | Records in the stored catalogue |
|---|---|---|
| `stations` | Space stations and visiting vehicles | 18 |
| `active` | All active satellites | 0 (the server answered HTTP 403) |
| `cosmos-1408-debris` | Fragments of Cosmos 1408 | 2 |
| `fengyun-1c-debris` | Fragments of Fengyun-1C | 1992 |
| `iridium-33-debris` | Fragments of Iridium 33 | 108 |
| **Total** | | **2120** |

::: warn What this catalogue is not
It is **not** a complete picture of space. Because the `active` group was refused, the catalogue contains almost no working satellites. It is mostly Fengyun-1C debris. A conjunction that SANJAYA does not list may still exist with an object that is not loaded.
:::

::: term HTTP status code
Every web request is answered with a three-digit number. **200** means success. **403** means "forbidden": the server understood the request and refused it. **429** means "too many requests".
:::

The address that is requested has this shape:

```
https://celestrak.org/NORAD/elements/gp.php?GROUP={group}&FORMAT=json
```

`GP` stands for *General Perturbations*, the family of orbit models to which SGP4 belongs.

## 5.3 One record, field by field

Here are three real records from the stored catalogue.

| Field | ISS (25544) | Debris 30802 | Debris 33741 |
|---|---|---|---|
| `EPOCH` (7 December 2026) | 00:05:39 | 05:25:59 | 04:39:10 |
| `MEAN_MOTION` (revolutions per day) | 15.49760093 | 14.35158316 | 14.12035540 |
| `ECCENTRICITY` | 0.00073365 | 0.00177336 | 0.0122499 |
| `INCLINATION` (degrees) | 51.6301 | 98.8345 | 98.558 |

Objects 30802 and 33741 are two Fengyun-1C fragments. You will meet them again: they are the demonstration pair of the sensor experiment.

Ten fields are required before a record is accepted (`REQUIRED_FIELDS`): `OBJECT_NAME`, `OBJECT_ID`, `EPOCH`, `MEAN_MOTION`, `ECCENTRICITY`, `INCLINATION`, `RA_OF_ASC_NODE`, `ARG_OF_PERICENTER`, `MEAN_ANOMALY`, `NORAD_CAT_ID`. Their meanings are in Chapter 3.

## 5.4 Why we check and why we cache

::: idea The principle
Data from the internet is not trusted until it is checked, and a failed download must never destroy the data you already have.
:::

**Why check.** One broken number can crash a calculation or, worse, give a believable but wrong position.

**Why cache.** A **cache** is a saved local copy. It lets the application start and run without the internet, it keeps a demonstration repeatable, and it avoids asking a free public service for the same file again and again. CelesTrak asks users not to poll more often than its data changes.

## 5.5 How we implemented it

{{diagram:refresh_flow}}

**Step 1: download one group.** `fetch_group` asks for JSON, with a 30-second time limit. CSV is the other format it can read (`parse_csv_records`).

**Step 2: respect the source.** Two rules protect CelesTrak.

- A group fetched less than 7200 seconds (2 hours) ago is skipped and the reason is recorded (`MIN_CELESTRAK_UPDATE_SECONDS`).
- A group that once answered 403 is **not asked again**. This is why the screen shows `403 POLICY SKIP` for the `active` group.

**Step 3: validate each record.** `validate_record` rejects a record when a required field is missing, a number is not finite, the eccentricity is not in the range 0 ≤ e < 1, the mean motion is not positive, or the epoch cannot be read.

**Step 4: merge.** The same object can appear in two groups. `merge_records` joins records by NORAD number:

- the record with the **newer epoch** wins, and an older one is rejected;
- the names of all groups that contained the object are kept in `SOURCE_GROUPS`;
- if `OBJECT_TYPE` is missing it is set to `UNKNOWN`;
- disagreements are counted as `duplicate_conflicts` in the metadata.

**Step 5: save.** `save_catalogue` writes the records, and a second file, `data/omm_metadata.json`, records what happened.

::: term Metadata
Data about data: when it was downloaded, from which group, how many records were valid, and what failed.
:::

For every group the metadata holds the number received, valid and invalid, the HTTP status, whether it was forbidden, the element epoch, any error and the time of the last success. For the whole file it holds the retrieval time, the record counts and the range of epochs.

## 5.6 Optional sources

Two further services are supported. Both are **optional**, both need an account of your own, and neither is needed to run the demonstration.

| Service | File | Used for | Settings (environment variables) |
|---|---|---|---|
| Space-Track | `backend/ingestion/spacetrack.py` | Fallback source of orbital elements, used only if CelesTrak refreshed nothing | `SPACETRACK_IDENTITY` (or `SPACETRACK_USER`, `SPACETRACK_USERNAME`) and `SPACETRACK_PASSWORD` |
| N2YO | `backend/ingestion/n2yo.py` | Independent position cross-check for one object | `N2YO_API_KEY` |

::: term Environment variable
A named setting held by the operating system and read by a program when it runs. Secrets are kept there so that they never appear in the source code.
:::

Details worth knowing:

- Credentials and keys are read only by the Python server. They are never sent to the browser.
- The Space-Track client waits at least 3600 seconds between element queries.
- **Conjunction Data Messages (CDMs)**, which carry real collision-risk information, are deliberately **not** downloaded.
- The N2YO client stops itself at 900 requests per hour, below the service's limit of 1,000. It converts the returned latitude, longitude and altitude to Earth-fixed x, y, z so that it can be compared with SGP4. It never replaces SANJAYA's own positions.

## 5.7 Freshness: how old is what you see?

There are three different "times", and mixing them up is the most common beginner mistake.

| Time | Question it answers | Value in the stored data |
|---|---|---|
| Retrieval time | When did we download the file? | 7 December 2026, 16:35:05 UTC |
| Element epoch | For which instant are these orbit numbers valid? | Newest 12:54 on 7 December; oldest 7 November |
| Propagation time | For which instant was a position calculated? | Every few seconds while the app runs |

At the start of the stored screening window (17:00 UTC on 7 December) the element ages were:

| Class | Age | Objects |
|---|---|---|
| FRESH | under 24 hours | 894 |
| AGING | 24 to under 48 hours | 507 |
| STALE | 48 hours or more | 719 |

The oldest elements were about 30 days old (714 hours).

::: warn This matters
About one third of the catalogue was already stale when it was screened. Positions for those objects can be wrong by many kilometres. Results involving them deserve less trust, and the application does not hide their age.
:::

### The overall status word

The top bar shows one status for the whole system. `compute_freshness` in `backend/main.py` chooses it. The browser repeats the same logic in `computeGlobalFreshnessState` (`frontend/js/orbit_math.js`) so that the status still updates between server calls.

{{diagram:freshness_states}}

::: warn "LIVE PROPAGATION" does not mean live tracking
It means that positions are being **calculated** for the current time from elements that are not too old. No sensor is watching these objects.
:::

## 5.8 On screen

{{screen:globebar}}

The *Timestamps* button on that strip opens the panel below.

{{screen:freshness}}

### The Refresh button

The refresh button in the top bar sends `POST /api/refresh`. The browser waits at least 15 seconds between clicks. On the server, `refresh_catalogue` then:

1. runs the download steps of the figure above;
2. tries Space-Track only if nothing was refreshed and credentials are configured;
3. if something was refreshed, saves the catalogue, rebuilds the SGP4 cache, **screens the whole catalogue again from the current time** and saves the new events;
4. if screening fails, keeps the old events.

::: warn Before a demonstration
A successful refresh **replaces** `data/conjunction_events.json` with results for the current time. The 7 December replay, the demonstration pair's alert and the numbers in this handbook come from the stored file. Do not click Refresh on your demonstration copy, or back up the `data` folder first.
:::

## 5.9 Files and technologies

| File | What to read |
|---|---|
| `backend/ingestion/fetch_omm.py` | `fetch_catalogue`, `fetch_group`, `validate_record`, `merge_records`, `save_catalogue`, `load_cached_catalogue`, `main` |
| `backend/ingestion/spacetrack.py` | Optional authenticated fallback |
| `backend/ingestion/n2yo.py` | `N2YOComparator`, `geodetic_to_ecef_km` |
| `backend/main.py` | `refresh_catalogue`, `compute_freshness`, `compute_object_freshness_counts` |
| `frontend/js/orbit_math.js` | `classifyObjectFreshness`, `computeGlobalFreshnessState` |
| `data/omm_catalogue.json`, `data/omm_metadata.json` | The stored records and the download report |
| `tests/test_fetch_omm.py` | Automated checks of validation and merging |

Technologies: Python standard library (`json`, `csv`, `datetime`) and the `requests` library for HTTP.

The download can also be run on its own:

```
.venv\Scripts\python.exe -m backend.ingestion.fetch_omm
```

## 5.10 How it connects

The catalogue is the input of everything else. SGP4 reads it to make positions (Chapter 6), the screener reads it to find close approaches (Chapter 7), and the sensor experiment takes the two demonstration records from it (Chapters 8 to 11).

::: check Check yourself
1. Why does the catalogue contain almost no active satellites?
2. What happens to the stored data if a download fails?
3. Which of the three times (retrieval, epoch, propagation) decides whether an object is STALE?
4. Why should you not click Refresh just before a demonstration?
:::
