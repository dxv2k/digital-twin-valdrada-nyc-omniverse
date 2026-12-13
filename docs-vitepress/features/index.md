---
title: Features
kind: feature
---

# Features

This is the capability catalogue for the Valdrada simulator: one page per feature, each written as a description of
what the product does rather than as a tutorial. Every page states what the capability is and where it lives in the
product, shows a real frame of the feature in action, lists the controls and options a user sees, gives the Python,
protocol or command-line route to the same thing, says what to inspect when it misbehaves, and closes with limits,
defaults and honest warnings. Use it to answer “can Valdrada do this, on which backend, and with what caveat?”; the
[tutorials](/tutorials/) and [how-to guides](/how-to/) carry the step-by-step work, the [reference](/reference/) carries
exact tables, and [explanation](/explanation/) carries the reasoning.

![The features section mapped to the three renderers: browser three.js, Unreal 5 and Omniverse Kit](/diagrams/feat-index-map.svg)

*The nineteen capability pages against the three live clients. A filled mark means a Python script gets the whole
feature end to end, a half mark means it is served with a condition or a visible gap, an open mark means it is not
served, and a dash means the question does not apply to that client. Read down a column to see a backend's profile;
read across a row to see what moving a script to another renderer costs.*

![A real Omniverse frame of the W 120th St and Amsterdam Ave intersection](/img/feat/index-showcase.jpg)

*A real capture from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 3, “25 m oblique”, 1280 × 720).
The camera is 28 m above Amsterdam's centre line, looking down the avenue onto the intersection; a box truck, parked
cars and pedestrians are visible, and the buildings are the exported tile content, not MetaHuman or Unreal output. This
is the Omniverse renderer in its default scene, a static 24-tile block; its opt-in whole-city mode loads the same kind of view anywhere in the five boroughs.*

## World and the map

| Feature | What it does | Browser | Unreal 5 | Omniverse |
|---|---|:---:|:---:|:---:|
| [World and coverage](/features/world-and-coverage) | The compiled New York city around W 120th St: tiles, ground, buildings, streaming and where the world ends; on Omniverse the 24-tile block by default, the whole city with the opt-in `--stream` | ● | ● | ◐ |
| [Map and routing](/features/map-and-routing) | Waypoints, lane poses, walk routes and geolocation queried from the loaded city | ● | ● | ● |
| [Traffic](/features/traffic) | Background vehicles, ambient counts, autopilot and car-following on the loaded lanes | ● | ● | ◐ |
| [Pedestrians](/features/pedestrians) | Walker banks and the pedestrian simulation: ambient crowds, API walkers, routes and manual control | ● | ● | ◐ |
| [Traffic signals](/features/traffic-signals) | The 40-second signal cycle API and the signal heads the browser lights | ● | ◐ | ◐ |
| [Weather and time of day](/features/weather-and-time-of-day) | Day, golden, dusk and night presets plus rain, applied by each renderer that supports them | ● | ◐ | ◐ |

## Sensors and labels

| Feature | What it does | Browser | Unreal 5 | Omniverse |
|---|---|:---:|:---:|:---:|
| [Cameras and sensors](/features/cameras-and-sensors) | RGB, depth, semantic, instance and bounding-box cameras mounted on actors or in the world | ● | ● | ◐ |
| [Depth](/features/depth) | Metric depth per pixel as float32 metres, with a declared maximum | ● | ● | ● |
| [Semantic segmentation](/features/semantic-segmentation) | One class id per pixel from the shared class table, plus the class legend | ● | ● | ◐ |
| [Instance segmentation and object labels](/features/instance-segmentation-and-labels) | Per-object instance codes and label rows with boxes, area, truncation and pose | ● | ● | ● |
| [Bounding boxes](/features/bounding-boxes) | 2D and 3D boxes for road users, visible and amodal, with occlusion and COCO/KITTI export | ● | ● | ● |
| [Ground classes](/features/ground-classes) | Who labels the ground: the renderer's own meshes or the core's depth-driven fill | — | ● | ● |

## Time, control and data

| Feature | What it does | Browser | Unreal 5 | Omniverse |
|---|---|:---:|:---:|:---:|
| [Synchronous mode and ticks](/features/synchronous-mode-and-ticks) | Fixed steps, server-side time, and the difference between synchronous and asynchronous worlds | ● | ● | ● |
| [Spectator and camera control](/features/spectator-and-camera-control) | The spectator actor, window view, free cameras and cameras attached to moving actors | ● | ● | ◐ |
| [Recording takes and datasets](/features/recording) | Record an actor and its camera into a take, resample it and write a dataset | ● | ● | ● |

## Renderers

| Feature | What it does | Browser | Unreal 5 | Omniverse |
|---|---|:---:|:---:|:---:|
| [Renderer backends](/features/renderer-backends) | The three live clients, what each costs, and how one protocol keeps scripts portable | ● | ● | ● |
| [The Omniverse renderer](/features/omniverse-renderer) | The Kit client: stage, Rocketbox walkers, capture loop and what it does not do yet | ○ | ○ | ● |

## Operating the simulator

| Feature | What it does | Browser | Unreal 5 | Omniverse |
|---|---|:---:|:---:|:---:|
| [Diagnostics and timing](/features/diagnostics-and-timing) | Where a tick's milliseconds went, which log to read, and the checks that prove health | ● | ● | ● |
| [Configuration: flags and environment](/features/configuration) | Precedence, environment fallback, boolean rules, the two prefixes, and where each component reads its settings | ● | ● | ● |

**Marks.** ● served end to end · ◐ served with a condition or a visible gap · ○ not served · — not applicable.

The section has twenty files: these nineteen capability pages and this index. The per-row evidence is
[the Omniverse/UE5 parity table](/explanation/omniverse-status-and-risks) and the measured
`README_M0`–`README_M3` runs. Where the parity table predates the M2 or M3 work (instance, labels and the four
environment presets are now served by Omniverse), the code and `README_M2.md`/`README_M3.md` govern.

## What every feature page contains

1. **What it is.** One paragraph: the capability, where it lives, and which process owns it.
2. **A real frame.** A screenshot or measured figure of the feature in action, immediately after the introduction,
   with a caption naming the run that produced it and what to look at.
3. **General features.** Every control, option and observable the user meets, each as a short bold-named entry: name,
   meaning, constraints, default — written as a description, not as steps.
4. **Notable options.** The few options that change behaviour materially, with an example.
5. **The other routes.** Python API, wire protocol, command-line flag or environment variable, with a short snippet.
6. **Debugging.** What to read when it misbehaves: logs, timings, error codes.
7. **Limits and availability.** Which backend serves it, what is not served, a default-conditions table and warnings.
8. **Links.** The how-to, reference and explanation pages that carry the depth.

## One scope line that applies to every feature

The API is the invariant, the renderer is the replaceable half. A capability that lives in the core — the map, the
traffic cycle, the clock, spawn and control, weather decisions, takes — works on every client because every client
connects to the same core. A capability that needs pixels — RGB, depth, semantic, instance, labels — works only where
the attached renderer serves that output, and fails with `needs_renderer` instead of returning a black frame. The
browser page is the authoring and reference client; Unreal 5 is the production renderer with the widest sensor set;
Omniverse is the USD-ecosystem client with a narrower, measured scope. Several CARLA surfaces are absent on every
backend: lidar, radar, IMU, GNSS, collision and lane-invasion sensors, vehicle physics, the Traffic Manager, traffic
lights as actors, other maps and OpenDRIVE, batch commands and the CARLA recorder. Those absences are scope decisions,
not renderer gaps.

## Related

- [Your first frame](/tutorials/first-frame) if you have not run the simulator yet.
- [How to install and start the simulator](/how-to/install-and-start) for the supported startup paths.
- [Renderer backends](/features/renderer-backends) for the cost and coverage profile of each client.
- [Measurements](/reference/measurements) for the numbers behind the figures.
- [What and why](/explanation/what-and-why) for why the product is split this way.
