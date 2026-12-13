# 6. Propagation, catalogue and the 3D globe

Chapter 5 gave us a list of orbits. This chapter explains how SANJAYA turns that list into positions for "right now", how the catalogue screen lets you find an object, and how the 3D Earth is drawn.

## 6.1 What it means

::: term Propagation
Calculating where an object will be (or was) at a chosen time, starting from a known description of its orbit. A **propagator** is the program that does it.
:::

::: term SGP4 (Simplified General Perturbations 4)
The standard propagator for public orbital elements. Input: one OMM record and a time. Output: position and velocity in the TEME frame, or an error code.
:::

**Why SGP4 and nothing else for the catalogue.** Public elements are fitted *to this model*. They are averages with certain wobbles removed, and SGP4 puts those wobbles back. Using the same numbers in another model gives the wrong answer.

Everything this chapter produces is [PREDICTED]. No position on the globe was measured.

## 6.2 How we implemented it: on the server

`backend/orbital/propagator.py` does the work for one object.

1. `_as_omm_fields` turns a catalogue record into the text fields that the `sgp4` library expects.
2. `initialize` fills a **Satrec** object. *Satrec* means "satellite record": the library's internal, ready-to-use form of one orbit.
3. `_sgp4_result` converts the time into a **Julian date** and calls SGP4.
4. A non-zero error code, or a number that is not finite, marks the object as failed instead of drawing it in a wrong place.

::: term Julian date
Time written as a single count of days since a fixed day far in the past. Astronomers use it because subtracting two dates becomes ordinary subtraction. The library takes it in two parts (whole and fraction) to keep precision.
:::

The service in `backend/main.py` keeps one Satrec per object in memory, so each orbit is prepared only once (`_rebuild_satrec_cache`). `propagate_current_positions` runs all of them for the current time and keeps the answer for just under one second, so that several requests arriving together do not repeat the work.

The script can also be run on its own. It then calculates each object at its epoch, now, +30 and +60 minutes, plus one sample per minute from 90 minutes before to 90 minutes after, and writes `data/orbital_positions.json`.

## 6.3 How we implemented it: in the browser

The browser does not wait for the server to move the dots. It has its own SGP4, the JavaScript library **satellite.js** 6.0.2, and calculates positions itself.

{{diagram:propagation_loop}}

**Why twice?** Moving markers every 2 seconds by asking the server would mean a large download each time. Calculating locally is smooth and keeps working if the server is briefly busy.

**Clock correction.** Your computer's clock may be wrong. The browser reads the server's time, remembers the difference, and adds it to its own clock (`clockOffsetMs` in `frontend/js/app.js`).

**Static fallback.** If there is no Python server and the page is only being served as files, `app.js` reads the stored `data/*.json` files directly. You can then browse, but the buttons that need the server do not work.

## 6.4 The catalogue screen

### Finding an object

The list filters by name or NORAD number and by category. To keep the page responsive, at most 300 rows are shown at once (`frontend/js/dashboard.js`).

### How the category is decided

`classifyCatalogueRecord` in `orbit_math.js`:

1. if the record has an `OBJECT_TYPE` other than `UNKNOWN`, use it;
2. otherwise look at the groups the record came from: a group with "debris" in its name means **Debris**; `stations` or `active` means **Satellite**;
3. otherwise **Unclassified**.

::: warn A category is a label of origin
SANJAYA has not looked at the object. "Debris" means "this record arrived in a debris group".
:::

### What the details panel calculates

| Shown value | How it is obtained |
|---|---|
| Position x, y, z and velocity | SGP4, in TEME, for the current time |
| Altitude | Length of the position vector minus 6371 km |
| Period | 1440 divided by the mean motion, in minutes |
| Element age and status | Now minus `EPOCH` |

{{screen:left}}

{{screen:search}}

## 6.5 The 3D globe

::: term Three.js and WebGL
**WebGL** is the browser's built-in way of drawing 3D graphics on the graphics card. **Three.js** (version r170 here) is a library that makes WebGL much easier to use: you create a scene, put objects and a camera in it, and ask it to draw.
:::

All of it is in `frontend/js/globe.js`.

### Scale and coordinates

One unit in the 3D scene equals 1000 km, so the Earth has a radius of 6.371 units. The scene is the **TEME inertial frame**: the satellites' coordinates are used almost directly, and it is the **Earth model that is turned** by the GMST angle to be under them correctly (`_alignEarthToReferenceEpoch`).

Three.js treats the y axis as "up", while astronomy treats z as "up" (the North Pole). The conversion is one line:

```
scene (x, y, z) = ( x_teme, z_teme, -y_teme ) / 1000
```

(`temeKmToSceneCoords` in `orbit_math.js`).

**Why an inertial scene?** In this frame an orbit is a smooth, nearly closed ellipse. In an Earth-fixed scene the same path would twist around the globe.

### Which objects are drawn

Drawing 2120 markers would be cluttered, and most would be Fengyun debris. The globe therefore draws about 80 (`DEFAULT_DISPLAY_LIMIT`), chosen by `_selectDisplaySubset`:

- all space-station group objects;
- all Cosmos 1408 debris in the file;
- 20 Iridium 33 fragments, spread evenly through the list;
- 40 Fengyun-1C fragments, spread evenly.

Any object that you select, or that belongs to a selected alert, is added even if it is not in this subset (`_ensureObjectPlotted`).

::: warn The globe is a sample
The number of dots is a display choice, not the number of objects in orbit or even in the catalogue. Screening (Chapter 7) uses **all** records.
:::

### Markers, labels and selection

| Marker colour | Meaning |
|---|---|
| Cyan | Satellite or station |
| Sand | Debris |
| Grey-blue | Unclassified |
| Bright cyan, larger | Selected object |
| Violet, larger | Object in the selected conjunction |

Each marker is a **sprite**: a small flat picture that always faces the camera and keeps the same size on screen when you zoom. Hovering shows a tooltip and clicking selects. A mouse movement of more than 5 pixels counts as dragging the globe, not as a click. Labels of objects hidden behind the Earth are suppressed (`_isOccludedByEarth`).

The camera can rotate and zoom but not pan. The distance is limited to between 1.18 and 8.8 Earth radii, so you can neither fly into the planet nor lose it.

If the Earth model file cannot be loaded, a simple grid globe is drawn instead, so the application still works.

### The orbit line

`generateSgp4TemeOrbit` calculates the line by running SGP4 at many future instants and joining the points.

- The window can be 1 orbit, 2 orbits, 6 hours or 12 hours.
- Between 360 and 1800 points are used.
- The line stops if SGP4 returns nonsense: a point below about 99% of the Earth's radius, or a jump of more than 600 km between two points.
- The two ends are **not** joined. A real orbit under perturbations does not return to exactly the same point, and closing the line artificially would hide that.
- The line is recalculated every 30 seconds so that the marker stays on it.

A selected object gets one cyan line. A selected alert gets two lines, violet and amber.

## 6.6 On screen

{{screen:globe}}

## 6.7 Files and technologies

| File | What to read |
|---|---|
| `backend/orbital/propagator.py` | `propagate_record`, `_sgp4_result`, `propagate_catalogue`, `main` |
| `backend/main.py` | `propagate_current_positions`, `_rebuild_satrec_cache` |
| `frontend/js/app.js` | Start-up, the 2-second and 30-second timers, static fallback |
| `frontend/js/dashboard.js` | `selectObject`, `updatePositionsOnly`, `refreshSelectedTelemetry`, list and filters |
| `frontend/js/globe.js` | `plotObjects`, `updateLivePositions`, `showTrajectory`, `highlightObjects`, `_selectDisplaySubset` |
| `frontend/js/orbit_math.js` | `classifyCatalogueRecord`, `deriveOrbitalParameters`, `temeKmToSceneCoords`, `generateSgp4TemeOrbit` |
| `frontend/index.html`, `frontend/css/` | Page structure and styling |
| `tests/test_propagator.py`, `tests/test_orbit_closure.py` | Automated checks |

Technologies: `sgp4` (Python), `satellite.js`, Three.js with OrbitControls, plain JavaScript modules, HTML and CSS. There is no build step: the browser loads the files as they are.

## 6.8 How it connects

The globe is the shared picture for the whole application. The conjunction screen (Chapter 7) asks it to highlight two objects and their paths. The experiment (Chapters 8 to 11) is shown beside it. Its numbers, however, come from the server, not from the globe.

::: check Check yourself
1. Why are there two SGP4 implementations?
2. Why is the Earth model rotated instead of the satellites?
3. The globe shows about 80 markers. How many objects are screened?
4. What does a violet marker mean?
:::
