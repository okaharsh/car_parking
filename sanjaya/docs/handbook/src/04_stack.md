# 4. Technology stack and how to run it

## 4.1 What each technology is and why it is there

::: term Library and framework
A **library** is code written by others that your program calls when it needs it. A **framework** is a larger structure that calls *your* code and dictates how the program is organised.
:::

SANJAYA uses libraries and no application framework.

| Technology | Version | What it is | What SANJAYA uses it for |
|---|---|---|---|
| Python | 3.12.10 | Programming language | The whole backend |
| NumPy | 2.5.5 | Fast arrays and linear algebra | Catalogue-wide calculations, matrices in the filter |
| SciPy | 1.18.1 | Scientific routines | `cKDTree` neighbour search, DOP853 integrator, bounded minimiser, Sobol points |
| sgp4 | 2.27 | The standard SGP4 orbit model | Positions from OMM elements |
| requests | 2.34.2 | HTTP client | Downloading from CelesTrak, optional Space-Track and N2YO |
| pytest | 9.2.0 | Test runner | Python tests |
| `http.server` | part of Python | A small web server | `ThreadingHTTPServer` for the API and the page files |
| JavaScript ES modules | browser | The browser's programming language, split into files | All screen logic, with no build step |
| Three.js | r170 | 3D graphics library | The globe |
| satellite.js | 6.0.2 | SGP4 for JavaScript | Live motion in the browser |
| Node.js | 24.17.0 | Runs JavaScript outside a browser | Only for the frontend tests (`node:test`) |
| Inter, IBM Plex Mono, `earth.glb` | | Fonts and a 3D Earth model (CC BY 4.0, by Akshat) | Appearance |

::: term Vendored
A library is *vendored* when a copy of its files is stored inside the project. Three.js, satellite.js and the fonts are vendored in `frontend/vendor/`, so the page does not need to fetch anything from the internet to run.
:::

The unversioned list in `requirements.txt` is: `sgp4`, `numpy`, `scipy`, `requests`, `pytest`. The versions above are what was installed when this handbook was written.

## 4.2 Choices a newcomer usually asks about

The code shows *what* was chosen. The project does not record *why*, so the reasons below are labelled as readings of the code that the team must confirm.

| Choice | What it gives in practice | Team's actual reason |
|---|---|---|
| Python's built-in server instead of a web framework | One less dependency; runs anywhere Python runs | [CONFIRM: why the standard-library server] |
| Plain JavaScript instead of a UI framework | No build step: edit a file and reload | [CONFIRM: why plain JavaScript] |
| JSON files instead of a database | Easy to open and inspect; enough for one user | [CONFIRM: why no database] |
| Local execution | Works without cloud accounts; data stays on the machine | The brief asks for an on-premises solution (Chapter 15) |

## 4.3 Deployment

{{diagram:deployment}}

::: term Host and port
The **host** is the computer's address and the **port** is a numbered door on it. `127.0.0.1` always means "this same computer", so by default nobody else on the network can reach SANJAYA.
:::

## 4.4 Running it

All commands are run in PowerShell from the project folder `D:\SANJAYA`.

**First-time setup** (needs the internet once, to download the libraries):

```
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

::: term Virtual environment
A private folder (`.venv`) holding the Python libraries for one project, so projects do not interfere with each other.
:::

**Start the demonstration:**

```
.\scripts\launch_demo.ps1
```

The script first runs a **preflight check** (`scripts/check_demo_env.py`), which confirms that the five libraries import and that the catalogue, event file, page, Earth model and server file exist. Its output on 9 December was:

```
SANJAYA preflight OK | Python 3.12.10 | root=D:\SANJAYA | modules=sgp4,numpy,scipy,requests,pytest
Starting SANJAYA Mission Control on http://127.0.0.1:8765/frontend/
```

Then open `http://127.0.0.1:8765/frontend/` in a browser. Stop the server with Ctrl+C in the same window.

**Other port or host:** set the environment variables `SANJAYA_PORT` or `SANJAYA_HOST` before starting.

**Run the tests:**

```
.\.venv\Scripts\python.exe -m pytest -q
node --test (Get-ChildItem tests\*.mjs).FullName
```

::: warn Do not press Refresh before a demonstration
The stored close approaches belong to the 7 December replay window. A successful refresh downloads new elements and re-runs screening from the current time, which overwrites that stored result, and the demonstration pair need not appear in the new one.
:::

## 4.5 If something goes wrong

| What you see | Likely cause | What to do |
|---|---|---|
| "Virtual environment Python not found" | `.venv` does not exist | Run the two setup commands |
| "Missing Python modules" | Libraries not installed in `.venv` | Run the `pip install` command again |
| The browser cannot connect | Server not running, or another port | Check the terminal; open the address it prints |
| "Address already in use" in the terminal | A server is already running on that port | Use that server, or set `SANJAYA_PORT` to another number |
| Retasking panels stay empty | The page was served without the Python API | Start it with `launch_demo.ps1`, not by opening the HTML file |
| "3D view unavailable" | The browser has no WebGL support | Try another browser or computer |

::: term WebGL
The browser's interface to the graphics card, used to draw 3D scenes.
:::

## 4.6 Does it work without the internet?

The page references no external files, and only a data refresh contacts outside services. This follows from reading the code. A full rehearsal with the network disconnected has **not** been performed; do one before the event.

::: check Check yourself
1. What does the preflight check test?
2. What does `127.0.0.1` mean, and why does it matter for security?
3. Which technology is only needed for testing?
4. Why can pressing Refresh damage a planned demonstration?
:::
