# Handbook drafting progress (paused 9 December 2026)

Plan: `HANDBOOK_BLUEPRINT.md` (chapter topics, screenshots, diagrams, wording rules).

## Instructions from the owner (9 December 2026)
Wait for the owner's go-ahead before writing anything more.

- Complete handbook: **80 to 85 pages maximum, including appendices**.
- Preserve the 37 pages already drafted; do not rewrite existing chapters unnecessarily.
- Avoid repetition and unrelated theory.
- Keep detailed, labelled screenshots and practical implementation explanations.
- Explain concepts from scratch at professional technical depth.
- Cover what we built, how we built it, technologies, competition requirements, extra work,
  missing features and the upcoming roadmap.
- Prioritise understanding over page count, without exceeding the limit.

Page budget: 43 to 48 pages remain. Suggested split: ch7 5, ch8 3, ch9 5, ch10 6, ch11 9,
ch12 3, ch13 4, ch14 2, ch15 3, ch16 3, appendices 4 (about 47). Check the count after each build.
Chapter 6 is complete, so writing resumes at chapter 7.

## Status (updated)
All 17 chapter files written; PDF builds to 85 pages (limit 85). Technical and visual review done once. Adding text now needs matching cuts.

## Done (earlier notes below are history)
- Labelled screenshots (`screenshots/manifest.json`), PDF pipeline (`tools/`), regenerated evidence (`evidence/handbook_evidence.json`).
- Chapters 1 to 6 in `src/`.
- Diagrams for chapters 1 to 9 (`tools/diagrams_part1.py`, `diagrams_part2.py`).

## Next
1. `src/07_conjunctions.md`: screens conjunctions, alert, alertdemo; diagrams screening_funnel, tca_sampling.
   Mention that the alert text for Low says "25 km screening radius" but the screener threshold is 10 km (do not change code).
2. `src/08_uncertainty.md` (rt_baseline, covariance_growth) and `src/09_anomaly.md` (rt_scenario, rt_anomaly, nis_series, anomaly_tree).
   The demo replay uses the 25-minute threshold 12.144; the sensitivity sweep uses the 30-minute threshold 13.145.
3. Chapters 10 to 16 and appendices (glossary, file index, commands, evaluator Q&A including the "Check yourself" answers, credits).
   Diagrams for 10 to 16 go in `tools/diagrams_part3.py`.
4. Technical review against the code, then visual review of every page. Chapter 5 onward has not been rendered or looked at yet.

## Rules that still apply
- Documentation only: no application code changes, no commit without approval.
- Never click Refresh or overwrite the stored 7 December conjunction events.
- Foreground commands only. Port 8765 server belongs to the user.
- Keep [CONFIRM: ...] placeholders; do not invent team details or design reasons.

## Build
    node docs/handbook/tools/render_pdf.mjs
    (page images for review: docs/handbook/tools/pdf_to_png.ps1)
