# 1. The problem: Space Domain Awareness

## 1.1 How to read this handbook

The chapters are written to be read in order. Each one uses words defined in the chapters before it. Most technical chapters follow the same pattern:

1. **What it means** in plain words.
2. **Why we use it**, the problem it solves.
3. **How we implemented it**, first the method and then the equations.
4. **Files and technologies**, so you can open the code.
5. **On screen**, labelled screenshots with every important box and button explained.
6. **How it connects** to the rest of the system.
7. **Check yourself** questions, with answers in the appendix.

Three coloured labels appear throughout. Learn them now, because they are the most important habit this project teaches.

| Label | Meaning | Example in SANJAYA |
|---|---|---|
| [PUBLIC] | Real data downloaded from a public provider | The orbital elements of 2120 objects from CelesTrak |
| [PREDICTED] | Calculated from public data by a physics model | A position on the globe, a predicted closest approach |
| [SIMULATED] | Invented by the software under stated assumptions, for an experiment | A laser range reading, an uncertainty value, a velocity change |

::: warn The one sentence to remember
Nothing in SANJAYA is a real sensor measurement. The orbital data is real and public. Everything about the sensor experiment is simulated.
:::

A yellow mark such as [CONFIRM: example] means the fact is not recorded anywhere in the project. The team has to fill it in. The handbook does not guess.

## 1.2 Orbits and the objects in them

::: term Orbit
The repeating path of an object around a larger body under gravity. A satellite in orbit is falling towards the Earth all the time, but it moves sideways so fast that the ground curves away beneath it.
:::

::: term LEO (Low Earth Orbit)
Orbits below about 2000 km altitude. All the objects used in SANJAYA's experiment are in LEO, at roughly 750 to 900 km.
:::

::: term Satellite and debris
A **satellite** here means a spacecraft or a station that was put into orbit on purpose. **Debris** means anything in orbit that no longer has a function: fragments of broken satellites, spent rocket parts, lost hardware.
:::

An object in LEO travels at about 7.5 km every second and goes round the Earth in 90 to 110 minutes. Two objects can cross each other from very different directions, so their speed *relative to each other* can reach about 15 km per second. In SANJAYA's demonstration pair it is 14.65 km per second. At that speed, even a fragment of a few centimetres can destroy a working spacecraft, and every destruction creates more fragments.

## 1.3 Where the debris in this project comes from

SANJAYA's catalogue is built from four CelesTrak groups. The group names tell you where the objects came from.

| CelesTrak group | Records used | Origin of the group |
|---|---|---|
| `fengyun-1c-debris` | 1992 | Fragments of the Chinese weather satellite Fengyun-1C, destroyed in an anti-satellite test in January 2007 |
| `iridium-33-debris` | 108 | Fragments of the Iridium 33 communications satellite after it collided with the defunct Cosmos 2251 in February 2009 |
| `cosmos-1408-debris` | 2 | Remaining fragments of Cosmos 1408, destroyed in an anti-satellite test in November 2021 |
| `stations` | 18 | Crewed space stations and the objects listed with them |

::: source
The record counts are from `data/omm_metadata.json` [PUBLIC]. The historical events in the last column are general public background, not something SANJAYA computes. Check them against a primary source such as NASA's Orbital Debris Program Office before quoting them formally.
:::

## 1.4 What Space Domain Awareness is

::: term Space Domain Awareness (SDA)
Knowing what is in orbit, where it is, where it is going, how sure we are, and what that means for the people who must act. An older, narrower name is Space Situational Awareness.
:::

SDA is a loop rather than a single picture, because every answer gets older by the minute.

{{diagram:sda_loop}}

::: term Sensor
Any instrument that measures something about an object: a radar, a telescope (called an *optical* sensor), or a laser ranging station (called **LiDAR**, Light Detection and Ranging).
:::

::: term Tracking, catalogue and tasking
**Tracking** is following one object by measuring it repeatedly. A **catalogue** is the list of known objects with the data needed to predict them. **Tasking** is deciding what a sensor should look at, and **retasking** is changing that decision when something new happens.
:::

## 1.5 The decision an operator faces

An operator responsible for a satellite is not interested in 2000 dots for their own sake. The questions are practical:

- Will something come close to my object soon?
- When exactly, and how close?
- How much do I trust that number?
- Has anything behaved unexpectedly, so that the old prediction is no longer valid?
- My sensor has only a few minutes of viewing time. Where should I point it?

::: term Conjunction
A predicted close approach between two objects in space. A conjunction is not a collision. It is a warning that two paths come near each other and deserve a look.
:::

The last question in the list is the one SANJAYA focuses on. Sensor time is limited: a ground station can only see an object while it is above the horizon, one narrow laser can only point at one object at a time, and the passes are short.

## 1.6 What SANJAYA does about it

SANJAYA is a prototype that runs on one computer. It does five things.

1. Downloads public orbital data and shows 2120 objects, with a 3D globe. [PUBLIC] [PREDICTED]
2. Searches all pairs of objects for close approaches inside a time window. [PREDICTED]
3. Watches one chosen pair for a sudden unexplained velocity change. [SIMULATED]
4. Simulates laser range measurements from one ground station and updates the estimate of each orbit. [SIMULATED]
5. Compares four rules for choosing which object to observe next. [SIMULATED]

::: idea The core idea, in the project's own words
"We don't spend sensor time on certainty. We spend it on decisions." This means an observation is valuable when it can change what we conclude about a close approach, not only when it makes some number smaller.
:::

::: warn What is not claimed
SANJAYA does not use machine learning, does not calculate a collision probability, does not use real sensor data and does not command any spacecraft. In the tests stored with the project, the "decision" rule has **not** been shown to be better than simply alternating between the two objects when six observations are available. Chapter 11 shows the numbers.
:::

## 1.7 Who the user would be

The screens are designed around a space-surveillance analyst: someone who looks at the catalogue, reviews predicted close approaches and decides where limited sensor time goes. The Learn page and the Guided Demo exist for newcomers. [CONFIRM: the intended user or customer, if the team has defined one more precisely]

::: check Check yourself
1. Why is a conjunction not the same as a collision?
2. Name the five stages of the SDA loop.
3. Which of the three data labels applies to a laser range reading in SANJAYA?
4. What can SANJAYA do that a simple list of satellites cannot?
:::
