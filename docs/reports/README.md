# Renderer reports

Measurement reports and working notes of the Omniverse renderer. They are reference documents, not site pages
(`docs/.vitepress/config.mjs` excludes `reports/**`, like `specs/**`); the pages under `docs/` cite them by path as
evidence for their numbers. They moved here from `renderer/` so that folder holds only what runs.

| File | What it records | Produced by |
|---|---|---|
| `README_M0.md` | M0: headless client, rgb + depth + semantic, ground-class fill, first-frame and cold-start times | `renderer/tests/acceptance/check_m0.py` |
| `README_M1.md` | M1 vehicles: pools, writers, the 200-tick run, cull, cost budget | `renderer/tests/acceptance/check_m1.py`, `check_pools_host.py` |
| `README_M1_walkers.md` | M1 walkers: pool, skeleton writers, gait, the Kit path | `renderer/tests/acceptance/check_m1_walkers.py`, `check_walkers_*_host.py` |
| `README_M2.md` | M2: instance segmentation, labels block, readout cost | `renderer/tests/acceptance/check_m2.py` |
| `README_M3.md` | M3: presets, exposure, weather, night emission, calibration probes | `renderer/tests/acceptance/check_m3.py`, `renderer/experiments/probes/m3_lights/` |
| `README_conformance.md` | final API conformance and gate status (2026-12-11) | `renderer/tests/acceptance/conformance_api.py`, `check_outputs_parity.py` |
| `README_dev_session.md` | the persistent dev renderer: design, measured reload times, degraded sessions | `renderer/kit_session.py`, `renderer/valdrada_omni/dev_session.py` |
| `m3_night_design.md` | design and host prototype of the M3 night emission (2026-12-07) | `export/night_windows.py` |
| `s1_report.md` | spike S1: synchronous Replicator capture loop | `renderer/experiments/spikes/s1_capture_loop.py` |
| `s2_report.md` | spike S2: semantic and instance segmentation of point-instanced props | `renderer/experiments/spikes/s2_instancer_segmentation.py` |
| `s3_report.md` | spike S3: per-tick pose write throughput | `renderer/experiments/spikes/s3_pose_throughput.py` |
| `s4_report.md` | spike S4: live walker skinning | `renderer/experiments/spikes/s4_walker_skinning.py` |
| `uid_census.md` | semantic-uid census of the 24-tile stage | `renderer/scripts/uid_census.py` |
| `usd_census.md` | prim, API and label census of the 24-tile stage | `renderer/scripts/usd_census.py` (writes it) |

Inside a report, a file is named by its bare file name: `check_*.py`, `conformance_*.py`, `showcase*.py` and `kit_dev.py` are in
`renderer/tests/`, spike scripts in `renderer/experiments/spikes/`, every other module in `renderer/valdrada_omni/`.

Dated numbers in these files are the measurements of that day; a page that quotes one names the file. Re-running a
producer does not rewrite a report except `usd_census.md`.
