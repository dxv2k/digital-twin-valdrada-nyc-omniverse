---
title: Features
kind: feature
---

# Features

Which program serves each capability: your script talks to the core over one port, and the renderer attaches to the same port.

```mermaid
flowchart LR
  S["your Python script<br/>(spatialtwin)"] -- "JSON requests, one port" --> C
  subgraph core ["core (Node.js): works with no renderer attached"]
    C["world, map, traffic, pedestrians,<br/>signals, weather values, clock,<br/>spectator, takes, building records"]
  end
  subgraph renderer ["Omniverse renderer: attaches to the core"]
    R["RGB, depth, semantic, instance,<br/>labels from camera captures"]
  end
  C -- "render.state, render.capture" --> R
  R -- "render.result" --> C
  C -- "sensor events" --> S
```

The five camera outputs come from the renderer. With no renderer attached, `cam.listen()` itself raises `needs_renderer`; everything else in the tables below runs on the core alone.

![An Omniverse frame of the W 120th St and Amsterdam Ave intersection](/img/feat/index-showcase.jpg)

*A capture from the 2026-12-05 showcase run (`renderer/tests/acceptance/showcase.py`, view 3, "25 m oblique", 1280 × 720, fov 70°): the camera is 25 m above and 35 m diagonally off the junction (API z = 28.2 m), looking down onto the intersection. The buildings are exported tile content from the default 24-tile block; the box truck, parked cars and pedestrians are the core's actors.*

## The world and the simulation

| Feature | What you get | Served by |
|---|---|---|
| [World and coverage](/features/world-and-coverage) | The compiled city: tiles, ground, buildings, where the world ends; a 24-tile block in Omniverse by default, the whole city with `--stream` | core, renderer |
| [Map and routing](/features/map-and-routing) | Waypoints, lane poses, walk routes, the road graph and a 2D map image | core |
| [Traffic](/features/traffic) | Background vehicles, ambient counts, autopilot and car following on the loaded lanes | core |
| [Pedestrians](/features/pedestrians) | Ambient crowds, API-spawned walkers, routes and manual control | core, renderer draws them |
| [Traffic signals](/features/traffic-signals) | The 40-second signal cycle and its API; the renderer draws the signal heads | core, renderer |
| [Weather and time of day](/features/weather-and-time-of-day) | The presets `day`, `golden`, `dusk`, `night` and a `rain` value; the renderer applies the presets and does not draw rain | core, renderer |
| [Synchronous mode and ticks](/features/synchronous-mode-and-ticks) | Fixed steps on `world.tick()`; synchronous against asynchronous worlds | core |
| [Spectator and camera control](/features/spectator-and-camera-control) | The spectator actor, free cameras and cameras attached to moving actors | core, renderer draws |
| [Recording takes and datasets](/features/recording) | A take of an actor and its camera; resampling it; writing a dataset | core, renderer for pixels |
| Building records (see [Building metadata](/data/building-metadata)) | Name, use, class, BIN and BBL of a building from `data/data/buildings_meta/` | core |

## Camera outputs

| Feature | What you get | Served by |
|---|---|---|
| [Cameras and sensors](/features/cameras-and-sensors) | The five camera blueprints, mounted on an actor or free in the world | renderer |
| [Depth](/features/depth) | `float32` metres per pixel with a stated maximum | renderer |
| [Semantic segmentation](/features/semantic-segmentation) | One class id per pixel from the shared class table, and the legend | renderer |
| [Instance segmentation and object labels](/features/instance-segmentation-and-labels) | An instance code per pixel and one label row per object: box, area, truncation, pose | renderer, rows completed by the core |
| [Bounding boxes](/features/bounding-boxes) | 2D and 3D boxes for road users, visible and amodal, with occlusion; COCO and KITTI export | renderer, rows completed by the core |
| [Ground classes](/features/ground-classes) | Class ids for road, sidewalk, grass and other ground pixels: filled by the core from depth (default) or labelled by the renderer | core, renderer |

## Programs and settings

| Feature | What you get | Served by |
|---|---|---|
| [Renderers](/features/renderer-backends) | The two setups: the core alone (no pixels) and the core with the Omniverse renderer attached; what each provides and costs | core, renderer |
| [The Omniverse renderer](/features/omniverse-renderer) | The Kit process: stage, Rocketbox walkers, capture loop and what it does not serve | renderer |
| [Diagnostics and timing](/features/diagnostics-and-timing) | The `timing` object of each tick, the logs to read, the checks that show health | core, renderer |
| [Configuration: flags and environment](/features/configuration) | Flag and environment-variable precedence and where each program reads its settings | core, renderer |

## Absent features

The `spatialtwin` API has no lidar, no detection radar (`sensor.other.radar`), no IMU, GNSS, collision or lane-invasion sensors, no vehicle physics, no Traffic Manager, no traffic lights as actors, no other maps or OpenDRIVE, no batch commands and no CARLA recorder, whichever renderer is attached.

## Where to go next

- [Your first Omniverse frame](/tutorials/first-frame): run the core and the renderer and capture an image.
- [Install and start the simulator](/how-to/install-and-start): the startup paths.
- [Measurements](/reference/measurements): the timings behind the figures on these pages.
- [The simulation core](/explanation/simulation-core): what the core does each tick.
