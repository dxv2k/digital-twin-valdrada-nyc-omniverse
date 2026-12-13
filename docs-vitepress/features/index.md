---
title: Features
kind: feature
---

# Features

This is the capability catalogue for the Valdrada simulator: one page per feature, each written as a description of
what the product does rather than as a tutorial. Every page states what the capability is and where it lives in the
product, shows a real frame of the feature in action, lists the controls and options a user sees, gives the Python,
protocol or command-line route to the same thing, says what to inspect when it misbehaves, and closes with limits,
defaults and honest warnings. Use it to answer “can Valdrada do this, which process serves it, and with what caveat?”;
the [tutorials](/tutorials/) and [how-to guides](/how-to/) carry the step-by-step work, the [reference](/reference/)
carries exact tables, and [explanation](/explanation/) carries the reasoning.

![A real Omniverse frame of the W 120th St and Amsterdam Ave intersection](/img/feat/index-showcase.jpg)

*A real capture from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 3, “25 m oblique”, 1280 × 720).
The camera is 28 m above Amsterdam's centre line, looking down the avenue onto the intersection; a box truck, parked
cars and pedestrians are visible, and the buildings are the exported tile content. This is the Omniverse renderer in its
default scene, a static 24-tile block; its opt-in whole-city mode loads the same kind of view anywhere in the five
boroughs.*

## Served by the core or by the renderer

Almost everything is the core's: the world, the map, actors, the clock, the traffic and pedestrian simulation, weather
state, takes and the building records work with no renderer attached. The five camera products — RGB, depth, semantic,
instance and labels — are the renderer's, and fail with `needs_renderer` when no client announces them.

| Feature | What it does | Served by |
|---|---|---|
| [World and coverage](/features/world-and-coverage) | The compiled New York city around W 120th St: tiles, ground, buildings, streaming and where the world ends; the Omniverse block by default, the whole city with the opt-in `--stream` | core + Omniverse |
| [Map and routing](/features/map-and-routing) | Waypoints, lane poses, walk routes, the road graph and a 2D map image | core |
| [Traffic](/features/traffic) | Background vehicles, ambient counts, autopilot and car-following on the loaded lanes | core |
| [Pedestrians](/features/pedestrians) | Walker banks and the pedestrian simulation: ambient crowds, API walkers, routes and manual control | core |
| [Traffic signals](/features/traffic-signals) | The 40-second signal cycle API and the signal state the renderer draws as heads | core + Omniverse |
| [Weather and time of day](/features/weather-and-time-of-day) | Day, golden, dusk and night presets plus rain state, applied by the renderer where it supports them | core + Omniverse |
| [Cameras and sensors](/features/cameras-and-sensors) | RGB, depth, semantic, instance and bounding-box cameras mounted on actors or in the world | Omniverse |
| [Depth](/features/depth) | Metric depth per pixel as float32 metres, with a declared maximum | Omniverse |
| [Semantic segmentation](/features/semantic-segmentation) | One class id per pixel from the shared class table, plus the class legend | Omniverse |
| [Instance segmentation and object labels](/features/instance-segmentation-and-labels) | Per-object instance codes and label rows with boxes, area, truncation and pose | Omniverse |
| [Bounding boxes](/features/bounding-boxes) | 2D and 3D boxes for road users, visible and amodal, with occlusion and COCO/KITTI export | Omniverse |
| [Ground classes](/features/ground-classes) | Who labels the ground: the renderer's own meshes or the core's depth-driven fill | core (fill) + Omniverse |
| [Synchronous mode and ticks](/features/synchronous-mode-and-ticks) | Fixed steps, server-side time, and the difference between synchronous and asynchronous worlds | core |
| [Spectator and camera control](/features/spectator-and-camera-control) | The spectator actor, free cameras and cameras attached to moving actors | core; pixels from Omniverse |
| [Recording takes and datasets](/features/recording) | Record an actor and its camera into a take, resample it and write a dataset | core; pixels from Omniverse |
| [Renderers](/features/renderer-backends) | The core alone and the Omniverse client, what each costs, and how one protocol keeps scripts portable | both |
| [The Omniverse renderer](/features/omniverse-renderer) | The Kit client: stage, Rocketbox walkers, capture loop and what it does not do yet | Omniverse |
| [Diagnostics and timing](/features/diagnostics-and-timing) | Where a tick's milliseconds went, which log to read, and the checks that prove health | both |
| [Configuration: flags and environment](/features/configuration) | Precedence, environment fallback, boolean rules, the prefixes, and where each component reads its settings | both |

Plus the [building records](/data/building-metadata) the core serves from `data/buildings_meta/`, which no renderer is
involved in.

The per-row evidence for the Omniverse column is [Omniverse status and open risks](/explanation/omniverse-status-and-risks),
the parity spec (`docs-vitepress/specs/omniverse-ue5-parity.md`) and the measured `README_M0`–`README_M3` runs. Where the parity table
predates the M2 or M3 work (instance, labels and the four environment presets are now served), the code and
`README_M2.md`/`README_M3.md` govern.

## What every feature page contains

1. **What it is.** One paragraph: the capability, where it lives, and which process owns it.
2. **A real frame.** A screenshot or measured figure of the feature in action, immediately after the introduction,
   with a caption naming the run that produced it and what to look at. Where the frame came from a client this branch
   no longer ships, the caption says so.
3. **General features.** Every control, option and observable the user meets, each as a short bold-named entry: name,
   meaning, constraints, default — written as a description, not as steps.
4. **Notable options.** The few options that change behaviour materially, with an example.
5. **The other routes.** Python API, wire protocol, command-line flag or environment variable, with a short snippet.
6. **Debugging.** What to read when it misbehaves: logs, timings, error codes.
7. **Limits and availability.** What serves it, what is not served, a default-conditions table and warnings.
8. **Links.** The how-to, reference and explanation pages that carry the depth.

## One scope line that applies to every feature

The API is the invariant, the renderer is the replaceable half. A capability that lives in the core — the map, the
traffic cycle, the clock, spawn and control, weather decisions, takes, the building records — works with no renderer at
all. A capability that needs pixels — RGB, depth, semantic, instance, labels — works only where the attached renderer
serves that output, and fails with `needs_renderer` instead of returning a black frame. Omniverse is the client this
branch ships; the browser and Unreal clients it used to ship are described in [Rendering clients and the
alternatives](/explanation/rendering-clients). Several CARLA surfaces are absent on every route: lidar, radar, IMU,
GNSS, collision and lane-invasion sensors, vehicle physics, the Traffic Manager, traffic lights as actors, other maps
and OpenDRIVE, batch commands and the CARLA recorder. Those absences are scope decisions, not renderer gaps.

## Related

- [Your first frame](/tutorials/first-frame) if you have not run the simulator yet.
- [How to install and start the simulator](/how-to/install-and-start) for the supported startup paths.
- [Renderers](/features/renderer-backends) for the cost and coverage profile of each route.
- [Measurements](/reference/measurements) for the numbers behind the figures.
- [What and why](/explanation/what-and-why) for why the product is split this way.
