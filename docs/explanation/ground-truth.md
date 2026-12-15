---
title: Ground truth
kind: explanation
---

# Ground truth

Every sensor image comes with ground truth built from two sources. The core knows each actor's id, kind and pose from its simulation and sends them in `render.state`. The Omniverse renderer knows which pixels it drew, derives the class from the kind name (`classify_vehicle` in `pools.py`, the same rule as `vehClass` in `bridge.js`) and takes the size from the hello's per-kind sizes and the walker record's `sxz` / `sy`. The renderer joins them into label rows (`valdrada_omni/labels.py`), and `bridge.js` converts the poses to the API frame (`labelsOut`). Ground pixels that the renderer leaves unlabelled get their class from the core (`groundClasses` in `core/api/render.mjs`).

```mermaid
flowchart LR
  STATE["render.state<br/>id, kind, pose per actor"] --> R["Omniverse renderer<br/>draws, labels.py joins"]
  CAP["render.capture<br/>camera, outputs, min_pixels"] --> R
  R -->|"render.result: planes + label rows"| HUB["core/api/render.mjs"]
  HUB -->|"ground-class fill on class 0"| BR["bridge.js labelsOut"]
  BR -->|"sensor event: image + ObjectLabel rows"| PY["Python callback"]
```

## Where each fact comes from

| Fact | Source |
|---|---|
| actor id, `actor_id`, kind | core actor records in `render.state` |
| class of a label row | the renderer, from the kind name in the pool key; the core's class table gives the ids and names |
| `location`, `yaw`, `extent` of a label | the same records, converted by `labelsOut` |
| visible `bbox`, `area`, `truncated` | the renderer's instance plane |
| `occlusion`, amodal box | the renderer, a geometric estimate, opt-in |
| class of ground pixels the renderer left at 0 | the core's fill from the simulation's surface |
| RGB, depth, semantic class of drawn geometry | the renderer |

An actor that is hidden behind a tree has no label row while it has fewer than `min_pixels` visible pixels (default 30, a sensor attribute), and gets its row back when it becomes visible. The actor is still in the core.

## The five outputs

A sensor blueprint asks for one or two outputs; the core sends them to the renderer in one `render.capture` per group of sensors that share a pose.

| Sensor blueprint | Output | Format in `render.result` | Content |
|---|---|---|---|
| `sensor.camera.rgb` | `rgb` | `rgba8` | the beauty image |
| `sensor.camera.semantic_segmentation` | `semantic` | `class_u8`, 1 byte per pixel | the class id of the surface, one of the 37 in `renderer/semantic_classes.json` (`map.get_semantic_classes()`) |
| `sensor.camera.instance_segmentation` | `instance` and `labels` | `instance_rgba8`, then label rows | the object code of each pixel, and one row per visible object |
| `sensor.camera.depth` | `depth` | little-endian float32 per pixel | metres along the view axis (not the distance along the ray) |
| `sensor.camera.bounding_boxes` | `labels` | label rows | the rows without an image |

![Four panels from one camera: RGB, semantic classes, semantic tint over RGB, depth](/img/exB/ground-truth-planes.jpg)

*One camera at 1280 × 720 from `renderer/tests/acceptance/showcase.py` (view 4 in `out/showcase/`): RGB, semantic classes, semantic tint over RGB, depth (near is light, sky is black). The pedestrian, the truck and the bin cover the same pixels in all four.*

### Semantic plane

The class of every pixel of drawn geometry; two cars side by side are both `car` (19). Class 0 with a depth beyond 0.999 × `depth_max` is written as `sky` (1). The `isthing` flag of the class table marks the classes that can have instance ids; road, sidewalk and sky cannot.

### Instance plane and ids

Pixel bytes (r, g, b) hold a 24-bit code, `code = id × 3,635,641 mod 2^24`. Decode with `id = code × 5,029,001 mod 2^24` (`InstanceSegmentationImage.instance_ids()`); 0 is background or a class-only object.

- `labels.py` allocates `id` sequentially in first-seen order and keeps it for the session, per key.
- The key is the actor pool's own name: `veh:<kind>:api<id>` or `ped:api<id>` for actors you spawned through the API, `veh:<kind>:<id>` or `ped:<id>` for the core's ambient actors.
- `actor_id` in the Python `ObjectLabel` is the number after `api`; it is 0 for ambient actors. Join your own data on `actor_id`. `id` identifies pixels in one session.
- Only the vehicle and walker pools get ids. A uid at or below a pool root belongs to that actor, so wheels carry the vehicle's id. Static scenery (buildings, trees, furniture) is written as 0, class only. The whole-city export labels static scenery by class only.

### Label rows

| Field in Python | Produced by | Meaning |
|---|---|---|
| `id`, `class_id`, `class_name` | renderer | session id and class from the key |
| `actor_id` | `labelsOut` | API actor id, 0 if ambient |
| `bbox` | renderer | `[x, y, w, h]` of the visible pixels |
| `area`, `truncated` | renderer | visible pixel count, box touches the image edge |
| `location`, `yaw`, `extent` | `labelsOut` from the renderer-frame pose | ENU metres, degrees, half sizes |
| `amodal_bbox`, `occlusion` | renderer, opt-in | see below |

### Depth

`depth_max` is `min(camera far, 1000 m)` and is sent with the result. Pixels whose ray meets nothing carry it. The Python `DepthImage` falls back to 1000 m when the field is missing. Depth, RGB and semantic come from one render, checked at 2 and 1 `rt_subframes` in `docs/reports/README_M1.md`. The core also uses the depth plane for the ground fill below.

## Ground classes

The tile export has few ground meshes: asphalt, sidewalk, curb, grass, terrain, white paint, yellow paint. Gutter, bus lane, plaza and footpath are not separate meshes. The core's streamer, though, stores a surface kind per 0.5 m cell for the walkers and cars. So at startup `scene.py` removes the ground meshes' own labels in the session layer, and the core fills the ground:

```mermaid
flowchart LR
  SEM["semantic plane from Kit<br/>ground = class 0"] --> FILL["groundClasses in render.mjs"]
  DEP["depth plane"] --> FILL
  CAM["camera pos, quat, fov"] --> FILL
  FILL --> PT["world point of each class-0 pixel"]
  PT --> Q["streamer.surfaceInfoAt:<br/>surface kind within 0.3 m?"]
  Q -->|"yes: write class"| OUT["semantic plane returned to the script"]
  Q -->|"no: leave 0"| OUT
```

1. The renderer hello says `ground_classes: "core"` or `"renderer"`. Without the field `omniverse` takes the fill. A renderer that does not send depth cannot have it. `VALDRADA_GROUND_CLASSES=0` turns it off for every renderer.
2. For each pixel with class 0, `groundClasses` casts the camera ray to the depth, and asks the tile surface at that point.
3. If the surface is within 0.3 m of the point, the pixel takes the surface's class; otherwise it stays 0. Classes the renderer wrote are never changed.

| Surface kind | Class |
|---|---|
| `asphalt` | `road` (3) |
| `sidewalk` | `sidewalk` (4) |
| `busred` | `bus_lane` (10) |
| `gutter` | `gutter` (11) |
| `brick`, `plaza` | `plaza` (13) |
| `path`, `gravel` | `footpath` (14) |
| `grass`, `grassU` | `grass` (16) |
| off-street terrain | `terrain` (15) |

Curb and the white and yellow paint stay labelled by the renderer, because the surface query has no class for them. Paint on asphalt therefore reads as road only where the renderer did not label it. `--renderer-ground-labels` on the renderer keeps the renderer's ground classes and the core fills nothing.

![The renderer's own ground labels: road, sidewalk, curb, paint](/img/feat/ground-classes-renderer-labels.jpg)

*Semantic plane with the renderer's ground labels (`docs/public/img/usd/sem_2.png`): no gutter, bus lane, plaza or footpath.*

![The same classes with the core fill: gutter, plaza, footpath, terrain appear](/img/feat/ground-classes-core-fill.jpg)

*Semantic plane of the M0 run of 2026-12-04 with the fill (`out/spikes/m0/semantic.png`). A different camera; compare the class set.*

The fill costs time, reported in the capture's `timing` as `ground_ms` and `ground_px`: 1,504 ms for 530,740 filled pixels on the first tick of that run (`docs/reports/README_M0.md`). Answers are cached on a 5 cm lattice across captures. A filled pixel is an inference ("within 0.3 m of a surface of kind X"), not a drawn material, so it cannot separate paint from asphalt or resolve features smaller than the 0.5 m surface cells. [Choose a ground class source](/how-to/choose-ground-class-source) covers the decision.

## Visible and amodal boxes

The `bbox` always bounds the visible pixels. An amodal box includes the hidden part. The renderer does not render a second pass for it. Start it with `--amodal-cuboid` and set the camera attribute `amodal` above 0: `labels.py` then returns the union of the visible box and the projected 3D cuboid of the actor (from its pool pose and the kind's size), `amodal_area` as the cuboid's covered pixels (never below the visible area), and `occlusion = 1 - visible / amodal_area`. The cuboid does not know what hides it, so `occlusion` is an estimate from geometry.

## What the Omniverse renderer leaves out

| Behaviour | Detail |
|---|---|
| `roof_structure` | the rooftop units lose their labels to fit Kit's 65,533-uid table (`scene.fit_semantic_budget`), so they read as class 0. They cost 90,406 uids: 90,092 point instances plus 314 prims |
| Instance ids | vehicles and walkers only |
| Walkers | Rocketbox bodies only; the CARLA-derived `peds24` bodies are not drawn because of their licence |
| Missing output | a capture for an output the renderer cannot serve fails with `unsupported_output`, which the core reports as `needs_renderer`; it never returns a blank image |
| Transient failure | a timeout, a renderer error or a disconnect is not a capability gap; it stays in `last_tick` and the core log, and only `tick(raise_on_sensor_error=True)` raises it |

`docs/specs/omniverse-renderer-proposal.md` (annex A.2) lists the per-output coverage.

## Related

- [How to record a dataset](/how-to/record-a-dataset): which id to join on and what to save with a run.
- [Semantic classes](/reference/semantic-classes), [Instance codes](/reference/instance-codes), [Sensors](/reference/python-api/sensors).
- [Measurements](/reference/measurements), [The render protocol](/reference/render-protocol).
