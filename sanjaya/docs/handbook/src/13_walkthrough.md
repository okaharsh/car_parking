# 13. Walkthrough: the guided demo and Learn mode

This chapter follows the application in the order a new user meets it. It uses the application's own nine-step **Guided Demo**, and ties every step back to the chapter that explains it.

## 13.1 Two built-in teaching tools

**Launch Demo** (top bar) opens a dock with nine steps. Each step switches to the right screen, highlights one panel and explains four things: *what is happening*, *why*, *what to observe* and *what to do next*. It never runs a scientific operation for you; you press the buttons yourself (`frontend/js/guided_tour.js`). While it runs, a **DEMO MODE: Sensor data simulated** badge is shown in the top bar.

**Learn SANJAYA** (last item of the top menu) is a read-only guide. It has eleven short modules from the problem statement to the stated limitations, and a diagram of the platform pipeline. Opening it changes nothing in the experiment (`frontend/js/learn_sanjaya.js`).

{{screen:learn}}

## 13.2 The nine steps

| Step | Screen | What you look at | Explained in |
|---|---|---|---|
| 1 | Home | Object list, globe, selected-object panel, data status | Chapters 2, 5, 6 |
| 2 | Object Catalogue | Search, an object's elements, altitude, period, element age | Chapters 3, 6 |
| 3 | Conjunction Watch | The table of fast crossings and why an alert was listed | Chapter 7 |
| 4 | Retasking, step 1 | Pair 30802 / 33741, hidden +5 m/s change, baseline miss distances | Chapters 8, 9 |
| 5 | Retasking, step 2 | Detector: 30802 NOMINAL, 33741 ANOMALY FLAGGED | Chapter 9 |
| 6 | Retasking, step 3 | The four policy buttons | Chapter 11 |
| 7 | Retasking, step 4 | Almaty visibility and the recommended object | Chapters 10, 11 |
| 8 | Retasking, steps 5–6 | Execute observations; watch uncertainty fall | Chapter 10 |
| 9 | Retasking, step 7 | Before and after category; policy benchmark | Chapter 11 |

{{screen:demo1}}

The last step shows the dock beside the experiment. The other steps show panels that are explained, with labels, in Chapters 7 to 11.

{{demo:9}}

## 13.3 What to expect when you run it

- **Slots 0 and 1:** only 30802 is above the 15° mask; 33741 shows BELOW MASK. This is correct behaviour, not a fault.
- **Slot 2:** both are eligible and Decision Impact picks 33741.
- **After the sixth observation:** the budget is used up. Step 4A then shows VISIBLE · NO BUDGET and the button does nothing further.
- **Reset / Replay Scenario** starts the same seeded session again. Changing any scenario value has no effect until you press it.
- **Compare 8-Trial MC** takes longer than other buttons, because the server simulates all four policies on eight trials.

## 13.4 Notes for presenting

1. Do not press **Refresh** during a demonstration (Chapter 5).
2. Say "simulated" whenever you mention a measurement, and "predicted" for any position or miss distance. The screens are labelled; your words should match.
3. Present the benchmark as it is: observing helps a great deal; Decision Impact is not yet shown to beat Round Robin (Chapter 11).
4. The detector is slow (about 14 minutes after a 5 m/s change). If asked, say so.

::: warn The concept video is not evidence
The file `SANJAYA demo.mp4` is a **concept animation**. It shows radar, optical sensors, collision probabilities and a dismissed alert. **None of those exist in the application.** Never use the video, or its wording, to describe what SANJAYA does today.
:::

## 13.5 Files

| File | What to read |
|---|---|
| `frontend/js/guided_tour.js` | `GUIDED_STEPS` (the text of all nine steps), `GuidedTourController` |
| `frontend/js/learn_sanjaya.js` | The eleven learning modules and the pipeline diagram |
| `frontend/index.html` | The tour dock (`#guided-tour-dock`) and the Learn view |
| `scripts/run_demo_walkthrough.py` | Command-line version of the same ten-step story, written to `docs/evidence/demo_walkthrough_output.json` |
| `docs/DEMO_GUIDE.md` | The project's own demonstration notes |

## 13.6 How it connects

The walkthrough is the shortest route through the whole system: catalogue, screening, detection, observation, decision. Chapter 14 describes how we check that each part does what it claims.

::: check Check yourself
1. Does the Guided Demo run the experiment for you?
2. Why does 33741 show BELOW MASK in the first slot?
3. Name two things you must not say about the concept video.
4. Which button restarts the replay?
:::
