# 2. SANJAYA at a glance

## 2.1 One page, five screens

SANJAYA is a single web page. The buttons along the top change which panels are visible; the page does not reload. The Home screen shows the whole operating picture at once.

{{screen:home}}

The top bar is the same on every screen.

{{screen:topbar}}

| Screen | What you use it for | Explained in |
|---|---|---|
| Home | Everything together: list, globe, selected object, close approaches | This chapter and Chapter 6 |
| Object Catalogue | Finding and inspecting one object | Chapter 6 |
| Conjunction Watch | Reviewing predicted close approaches | Chapter 7 |
| Intelligent Retasking | The simulated sensor experiment, Steps 1 to 7 | Chapters 8 to 11 |
| Learn SANJAYA | Built-in explanations for beginners | Chapter 13 |

## 2.2 The parts of the system

::: term Frontend, backend, client, server
The **frontend** is the part that runs in your web browser and draws the screen. The **backend** is the part that does the work behind it. A **server** is a program that waits for requests and answers them, and a **client** is whoever sends the request. In SANJAYA the browser is the client and a Python program is the server, both on the same computer.
:::

::: term API, HTTP and JSON
**HTTP** is the language browsers and servers use to talk. An **API** (Application Programming Interface) is the list of requests a server agrees to answer. **JSON** is a plain-text format for data, made of names and values, for example `{"norad_cat_id": 25544}`.
:::

{{diagram:architecture}}

Read the picture from top to bottom.

- The **browser** draws the screens. It also calculates object positions itself, so the globe keeps moving without asking the server every moment.
- The **server** (`backend/main.py`) answers API requests and hands the browser its files.
- Behind the server sit four Python packages: **ingestion** gets the data, **orbital** turns it into positions, **screening** looks for close approaches and **retasking** runs the sensor experiment.
- Data is kept in four **JSON files** in the `data/` folder. There is no database.
- The **internet** is needed only when you ask for new data.

## 2.3 One object, from download to decision

The easiest way to understand the system is to follow one object. We use NORAD 33741, a fragment of Fengyun-1C.

::: term NORAD ID
A number that identifies one object in the public catalogue. It never changes and is never reused. NORAD is the North American Aerospace Defense Command, which started the numbering.
:::

| Step | What happens | Label | Where in the code |
|---|---|---|---|
| 1 | CelesTrak publishes a record describing the orbit of 33741. SANJAYA downloads it. | [PUBLIC] | `ingestion/fetch_omm.py` |
| 2 | The record is checked and saved in `data/omm_catalogue.json`. | [PUBLIC] | `ingestion/fetch_omm.py` |
| 3 | A model calculates where 33741 is right now. The globe can draw it. | [PREDICTED] | `orbital/propagator.py`, `js/globe.js` |
| 4 | Screening finds that 33741 passes about 3.4 km from object 30802 on 7 December at 18:53:24 UTC. | [PREDICTED] | `screening/conjunction.py` |
| 5 | The experiment gives both objects an assumed uncertainty. | [SIMULATED] | `retasking/uncertainty.py` |
| 6 | A hidden velocity change of 5 m/s is added to 33741, and a detector notices that new position fixes no longer match. | [SIMULATED] | `retasking/anomaly.py` |
| 7 | A simulated ground station chooses which object to range with a laser. | [SIMULATED] | `retasking/frames.py`, `policy.py` |
| 8 | A filter uses each reading to improve the orbit estimate. | [SIMULATED] | `retasking/lidar.py`, `ekf.py` |
| 9 | The close approach is reassessed. In the default replay it moves from the Medium to the Low distance band. | [SIMULATED] | `retasking/service.py` |

Note where the line is crossed: steps 1 and 2 use public data, steps 3 and 4 are predictions, and from step 5 onwards the story is a controlled experiment built on top of those predictions.

{{diagram:lineage}}

## 2.4 Why the experiment has to be simulated

Three things that a real tracking system would have are not available to the project:

- **No uncertainty values.** The public orbital data says where an object should be, but not how accurate that is.
- **No sensor.** The team has no radar, telescope or laser station. [CONFIRM: whether the team has access to any real measurement source]
- **No known manoeuvres.** The experiment needs a case where the right answer is known, so that a detector can be scored. Inventing the change gives that known answer.

Simulation is therefore not a trick as long as it is labelled. It lets the team check the method: when you know the hidden truth, you can measure how close each method gets to it.

::: check Check yourself
1. Which part of SANJAYA calculates positions while the globe is moving?
2. Where is data stored?
3. At which step of the story of object 33741 does the data stop being a prediction and become a simulation?
4. Name two things a real tracking system has that SANJAYA has to invent.
:::
