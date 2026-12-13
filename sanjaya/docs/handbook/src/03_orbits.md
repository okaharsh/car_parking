# 3. Orbital mechanics primer

This chapter gives you only the physics you need to read the rest of the handbook and the code.

## 3.1 Position, velocity and state

::: term Vector, position and velocity
A **vector** is a quantity with a size and a direction. In three dimensions it is written as three numbers, one along each axis (x, y, z). **Position** says where an object is (in kilometres). **Velocity** says how fast and in which direction it moves (in kilometres per second).
:::

::: term State vector
Position and velocity written together as six numbers: x, y, z, vx, vy, vz. If you know an object's state at one instant and the forces on it, you can calculate its state at any other instant. SANJAYA calls this a *6D state*.
:::

Gravity pulls every satellite towards the centre of the Earth with a strength that falls off with the square of the distance:

```
acceleration = - mu * r / |r|^3
mu = 398600.4418 km^3/s^2     (Earth's gravitational parameter)
r  = position vector from the Earth's centre
```

## 3.2 Orbital elements

A state vector changes every second. A more convenient description uses **orbital elements**: numbers that describe the shape and orientation of the whole orbit and change only slowly.

{{diagram:orbit_elements}}

| Element (OMM field) | Plain meaning | ISS value, 7 December 2026 [PUBLIC] |
|---|---|---|
| Mean motion (`MEAN_MOTION`) | Revolutions per day. Higher means a lower orbit. | 15.4976 |
| Eccentricity (`ECCENTRICITY`) | Stretch of the ellipse; 0 is a perfect circle | 0.00073 |
| Inclination (`INCLINATION`) | Tilt of the orbit plane from the equator, in degrees | 51.63 |
| Right ascension of the ascending node, RAAN (`RA_OF_ASC_NODE`) | Direction in which the plane crosses the equator going north | 164.82 |
| Argument of pericentre (`ARG_OF_PERICENTER`) | Where the lowest point of the orbit lies within the plane | 102.86 |
| Mean anomaly (`MEAN_ANOMALY`) | Where the object is along the orbit at the epoch | 257.32 |

::: term Perigee and apogee
The lowest and highest points of an orbit around the Earth. *Pericentre* is the general word for the lowest point around any body.
:::

Two quantities follow directly from mean motion, and SANJAYA shows both in the object panel.

```
period (minutes) = 1440 / mean_motion
ISS: 1440 / 15.49760093 = 92.92 minutes

semi-major axis a = ( mu / n^2 )^(1/3),   n = mean_motion * 2*pi / 86400  (radians per second)
ISS: a is about 6796 km, so the altitude is a little over 400 km
```

::: term Semi-major axis
Half the long diameter of the ellipse. For a nearly circular orbit it is simply the radius of the orbit.
:::

The altitude shown on screen is the distance of the current predicted position from the Earth's centre minus 6371 km, the mean radius of the Earth (`deriveOrbitalParameters` in `frontend/js/orbit_math.js`).

## 3.3 Epoch and element age

::: term Epoch
The instant at which a set of orbital elements is valid. Think of it as the date stamp on a measurement of the orbit.
:::

::: term Element age
The time between the epoch and now. It is **not** the time since the file was downloaded. A file downloaded a minute ago can contain elements that are a day old.
:::

Elements go stale because the model cannot predict every force. The further you are from the epoch, the larger the likely error. SANJAYA labels each object by its element age:

| Label on screen | Element age |
|---|---|
| FRESH | less than 24 hours |
| AGING | 24 to under 48 hours |
| STALE | 48 hours or more |
| CAT | the object is listed but no position could be computed |

These limits are project settings, not an international standard.

## 3.4 Perturbations

::: term Perturbation
Any influence that makes an orbit differ from the simple ellipse of a perfectly round Earth.
:::

Two matter most in LEO.

- **J2**, the Earth's flattening. The Earth is wider at the equator than pole to pole. The extra mass around the middle slowly rotates the orbit plane and the position of perigee. `J2 = 1.08262668e-3`.
- **Atmospheric drag.** There is still a very thin atmosphere at several hundred kilometres. It removes energy, so the orbit slowly shrinks. Drag varies with solar activity and is hard to predict. In the OMM record the field `BSTAR` describes how strongly drag acts on the object.

SANJAYA uses two orbit models, for two different jobs:

| Model | Includes | Used for | Why |
|---|---|---|---|
| SGP4 | J2 and further gravity terms, a simple drag model | Catalogue, globe, screening | It is the model the public elements are made for |
| Cowell + J2 | Central gravity and J2 only, integrated step by step | The sensor experiment | The filter needs to start from a state vector and propagate uncertainty |

::: warn Never mix them up
Public OMM elements are *mean* elements fitted to SGP4. Feeding them into a different model without SGP4 would give wrong positions. SANJAYA therefore always uses SGP4 to get a starting state, and only then, for short arcs of at most 30 minutes, switches to Cowell + J2. Chapter 8 measures the difference.
:::

## 3.5 Reference frames

::: term Reference frame
A choice of origin and axes. The same satellite has different coordinates in different frames, just as the same shop is "3 km north of me" and also has a latitude and longitude.
:::

SANJAYA uses four.

{{diagram:frames}}

- **TEME** (True Equator, Mean Equinox) is the frame in which SGP4 gives its answers. Its origin is the Earth's centre and its axes do not rotate with the Earth.
- **Earth-fixed** coordinates rotate with the Earth, so a ground station has constant coordinates. The code calls it ECEF or PEF.
- **SEZ** (South, East, Zenith) is centred on the ground station. It answers "which direction do I look, and how high above the horizon?"
- **RIC** (Radial, In-track, Cross-track) travels with the object. Orbit errors have a clear shape in this frame: usually largest in-track, because a small timing error moves the object forwards or backwards along its path.

## 3.6 Time: UTC and sidereal time

::: term UTC
Coordinated Universal Time, the world's reference clock time. Every time in SANJAYA is UTC. India Standard Time is UTC plus 5 hours 30 minutes.
:::

::: term GMST (Greenwich Mean Sidereal Time)
The angle through which the Earth has turned relative to the stars. It is what converts TEME coordinates into Earth-fixed coordinates.
:::

The conversion is a rotation about the Earth's axis by the GMST angle θ:

```
x_fixed =  cos(θ) * x_teme + sin(θ) * y_teme
y_fixed = -sin(θ) * x_teme + cos(θ) * y_teme
z_fixed =  z_teme
```

::: warn What this simplification leaves out
`backend/retasking/frames.py` uses UTC to compute GMST. It ignores the small difference between UTC and the Earth's true rotation time (UT1, up to 0.9 s, about 418 m at the equator) and the slight wobble of the Earth's axis (polar motion, about 10 m). This is acceptable here because the simulated measurements and the filter both use exactly the same function. It would not be acceptable for processing real laser data.
:::

## 3.7 Files and technologies

| File | Functions to read | What they do |
|---|---|---|
| `backend/orbital/propagator.py` | `parse_epoch`, `_as_omm_fields`, `_sgp4_result`, `propagate_record` | Read epochs, run SGP4, return TEME states |
| `backend/retasking/frames.py` | `gmst_radians`, `teme_to_ecef_matrix`, `ecef_to_sez_matrix`, `geodetic_to_ecef_km`, `compute_pointing_geometry` | Frame rotations and station geometry |
| `backend/retasking/uncertainty.py` | `ric_to_teme_matrix`, `teme_to_ric_matrix` | Build the RIC axes from position and velocity |
| `frontend/js/orbit_math.js` | `gmstRadians`, `temeToFixedCartesian`, `temeKmToSceneCoords`, `deriveOrbitalParameters` | The same ideas in the browser |

Libraries: `sgp4` 2.27 (Python), `satellite.js` 6.0.2 (browser), NumPy 2.5.5.

The RIC axes are built from the state itself:

```
R = r / |r|                  (away from the Earth)
C = (r x v) / |r x v|        (perpendicular to the orbit plane)
I = C x R                    (completes the set; close to the direction of travel)
```

::: term Cross product
Written `a x b`. It produces a vector at right angles to both a and b.
:::

## 3.8 On screen

Selecting an object shows its elements, its predicted position and velocity, and the age of its elements.

{{screen:selected}}

## 3.9 How it connects

The OMM record (Chapter 5) supplies the elements. SGP4 turns them into TEME states, which the globe (Chapter 6) draws and the screener (Chapter 7) compares. The experiment (Chapters 8 to 11) starts from an SGP4 state and uses all four frames.

::: check Check yourself
1. What is the difference between element age and download age?
2. What is TEME, and why does SANJAYA need to convert out of it?
3. Why is the catalogue propagated with SGP4 and not with Cowell + J2?
4. What two Earth-rotation details does the code ignore?
:::
