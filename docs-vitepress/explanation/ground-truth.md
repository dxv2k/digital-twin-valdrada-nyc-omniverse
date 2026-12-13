---
title: Ground truth
kind: explanation
---

# Ground truth

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

Valdrada's ground truth is the simulator's state, not the image. The core's actor table knows every actor's id, kind,
pose, size and speed at a tick whether or not a camera sees it. A renderer contributes one thing the state cannot: which
pixels it actually drew, and where. Every label Valdrada produces is a join of those two facts, and keeping them separate
is what makes the same actor survive a renderer swap, a camera change or a take replay.

## The state is authoritative

A vehicle at a tick has an id, a kind, a pose, a speed, a wheel angle and a lamp byte in the actor table. A renderer's
label row does not create that record; it projects it. The renderer may add visibility — the pixel box, the visible
area, whether the box touches the image edge, how much of the object is occluded — but it may not add, remove, rename or
reclassify an actor. When the image and the state disagree, the state wins.

That rule covers the cases where an image is actively misleading. Temporal antialiasing smears a moving object across
several pixels, but the record's pose is the tick's pose. An actor behind a tree has no visible pixels while it is
occluded, yet it still exists in the state and returns to the labels when the sight line clears. A label smaller than
the camera's `min_pixels` (30 by default) is omitted by the label pass, not deleted from the world. And a ground pixel's
class may be an inference from depth rather than a material the renderer drew, as described below.

::: tip The split in one sentence
Identity, class and 3D pose come from the core; visibility comes from the renderer.
:::

## Four planes, four different statements

The camera outputs are often spoken of together, but they answer different questions. A semantic plane says what kind
of surface a pixel shows. An instance plane says which object a pixel belongs to. A label row summarises one object's
visible extent and pose. A depth plane says how far the surface is. Confusing them is the most common way to misread a
capture.

```mermaid
flowchart LR
  S["core state<br/>id, kind, pose, size"] --> P["projection<br/>camera pos, quat, intrinsics"]
  P --> L["label rows<br/>box, area, truncated, pose"]
  R["renderer frame<br/>semantic, instance, depth"] --> V["visibility<br/>which pixels, how many"]
  V --> L
  S --> L
```

![Four panels from the same camera: RGB, semantic classes, tinted overlay and grayscale depth](/img/exB/ground-truth-planes.jpg)

*Showcase run 2026-12-05 (`valdrada_omni/showcase.py`, view 4: `out/showcase/rgb_4.png`, `sem_4.png`,
`overlay_4.png`, `depth_4.png`), assembled from the same camera at 1280 × 720. Left to right, top to bottom: RGB,
semantic class colours, the semantic tint over RGB, and depth in metres (near is light, the sky is black). Look at the
alignment: the pedestrian, the truck and the bin occupy the same pixels in all four. The semantic plane is complete over the image, a label row is one object, and the
depth plane carries geometry but no identity.*

**Semantic segmentation** is a per-pixel class for drawn geometry. It comes from the 37-class table (ids 0–36) that the
core sends in `render.hello` and serves through `map.get_semantic_classes()`. The table is defined once in
`sim/perception/segRender.js`; Omniverse reads a verbatim export of it. A semantic plane is complete over the
image but anonymous: two cars side by side are both class `car` (19), and a class says nothing about which actor drew
the pixel. Its `is thing` flag separates objects that can receive an instance id from stuff classes such as road or sky.

**Instance segmentation** is a per-pixel object id, and only thing classes receive one. The 24-bit code is packed
little-endian into the first three bytes of an RGBA8 image, with `code = id × 3635641 mod 2^24` and the inverse
`id = code × 5029001 mod 2^24`. Ids are stable for a session but their origin differs by path: an API actor keeps its
API id in the core hub path, while the recorder's own ids start at 1,000,000 so the two spaces do not collide; 0 means
background or a stuff class. A renderer's label row also carries the more durable `actor_id`, derived from the key
(`veh:<kind>:api<id>` or `ped:api<id>`) rather than from the numeric instance id. Identity comes from `actor_id`; the
instance code identifies pixels.

**Bounding boxes and labels** are an object-level summary, not an image. `sensor.camera.bounding_boxes` returns the
labels without a plane; `sensor.camera.instance_segmentation` returns the instance image plus the same labels. One row
exists per object with at least `min_pixels` visible pixels: id, class, `actor_id`, visible `bbox` in pixels, `area`,
`truncated`, and — from the state — `location`, `yaw` and `extent` where known. The visible box bounds only the pixels
the renderer drew. This is why boxes are renderer-dependent while identity is not: a cull, a far plane or a missing
instance pass changes `area`, never the actor.

![Label rows are a join of core state, camera projection and renderer visibility](/diagrams/exB-label-join.svg)

*The label join in detail. The core supplies identity, class, pose and extent; the camera supplies the projection and
the `min_pixels` threshold; the renderer supplies only the pixels it drew, from which the visible box, area,
truncation and occlusion come. Look at the four rules at the bottom: a sub-threshold object is omitted but not
deleted, an ambient actor reports `actor_id: 0`, and a missing output is `unsupported_output`, never a guessed
label. The state row is not optional: it is where `actor_id`, the class and the API-frame pose come from.*

**Depth** is one little-endian float32 per pixel, in metres along the camera's view axis rather than Euclidean range.
Pixels whose ray meets no geometry carry `depth_max`, sent per capture; the Python class falls back to 1000 m only when
the field is absent. Depth is geometry evidence with no identity in it. It is also an input to the core's ground fill,
which is why a depth plane that lags the colour frame changes ground classes, not just the depth a consumer downloads.

## Ground classes and why the core fills them

A renderer has two ways to give the ground semantic classes. It can label its own ground meshes, or it can leave them
unlabelled and let the core fill class-0 pixels from the simulation's surface. The choice is per renderer and declared in
`render.hello` as `ground_classes`: `"core"` or `true` asks for the fill, `"renderer"` or `false` opts out. Without the
field, `unreal` and `omniverse` opt in by default (`GROUND_DEFAULT` in `core/api/render.mjs`); other renderers do not.
A renderer that does not announce depth gets no fill, because the fill needs the frame's depth.

The reason the core can do something the renderer cannot is the source data. The tile export splits ground into a few
soups: asphalt, sidewalk, curb, grass, terrain, white paint, yellow paint. Gutter, bus lane, plaza, footpath and
detectable warning are not separate meshes there, so a renderer that labels those soups can only produce road or
sidewalk. The core's streamer, by contrast, has a surface kind per 0.5 m cell and answers the surface query the walkers
and cars use. The fill casts each class-0 pixel through the camera into that surface and accepts the surface's class only
when the point is within 0.3 m of it. It maps asphalt to `road`, gutter to `gutter`, `busred` to `bus_lane`, sidewalk to
`sidewalk`, brick and plaza to `plaza`, path and gravel to `footpath`, grass kinds to `grass`, and off-street terrain to
`terrain`. Painted markings are not part of the surface, so paint reads as road unless the renderer labelled it.

The fill writes only class 0. Any class the renderer returned is kept, including curb and paint that the Omniverse export
deliberately leaves labelled. That produces a useful asymmetry: Unreal and Omniverse can both show gutter, plaza and
footpath, but the export's curb and paint classes come from the meshes. The fill has a cost, reported as `ground_ms` and
`ground_px`: on the 2026-12-04 M0 run it paid 1,504 ms for 530,740 filled pixels on the first tick, and close views are
cheap while high or far views are not.

![Which ground pixels the renderer labels and which the core fills](/diagrams/exB-ground-planes.svg)

*Which plane is filled by whom. The renderer labels the ground meshes it draws; the core casts a camera ray into its
0.5 m surface lattice and fills only pixels the renderer left as class 0, and only when the hit is within 0.3 m of the
surface. Look at the asymmetry: gutter, bus lane, plaza and footpath are filled because the tile soups merge them;
curb and paint stay renderer-labelled because the surface query has no such class. The cost box is the warning: the
fill tracks new 5 cm cells, not pixels, so a 25 m or 80 m view is seconds, not milliseconds.*

The philosophical point is that a filled pixel is an inference, not a measurement: "this point is within 0.3 m of the
simulation's surface, and that surface is a road". It is a good inference because it uses the same surface query that
places actors, but it is weaker than a material the renderer drew. If a dataset must distinguish paint from asphalt, or
a kerb from a gutter at sub-cell resolution, the fill alone will not do it. `VALDRADA_GROUND_CLASSES=0` disables the pass
for every renderer, and the how-to on
[choosing a ground class source](/how-to/choose-ground-class-source) covers the operational choice.

## Visible and amodal

A visible box is always available: it bounds the pixels of that object that survive occlusion and culling. An amodal box
is the object's full extent including the parts another object hides. Valdrada does not infer amodal geometry from the
visible silhouette. On the browser and Unreal, `amodal = N` on the camera asks the renderer to measure the N largest
objects in view by rendering each one alone and comparing areas; `occlusion` is then
`1 - visible area / amodal area`.

That design has three consequences worth knowing. The N largest objects are counted across all classes, so buildings and
trees often consume slots before cars and pedestrians do. The work is not free — the browser build spends about 5 ms per
amodal object per capture. And the result is renderer-specific: Unreal's occlusion ignores other road users, while
Omniverse's M2 path adds no second render; under `--amodal-cuboid` it unions the visible-pixel box with the projected
3D cuboid, so `occlusion` is geometric and approximate (`README_M2.md`). Neither is wrong about identity; they measure
different visibility.

## What changes between renderers, and why

The contract fixes what a renderer may say, not how it draws. The label-relevant differences follow from that.

- **Ground source.** Unreal leaves whole ground meshes unlabelled and takes the core fill; Omniverse releases its ground
  labels to the core too, by default, after opening the stage; the browser page labels its own ground in-process. The
  filled classes are finer than the tile soups, but curb and paint stay renderer-labelled in the Omniverse path.
- **Instance and label coverage.** Unreal serves instance and labels for road users, with buildings, trees and street
  furniture returning class only. Omniverse also serves all five planes since M2 (`capture.py:30`), but only pool
  actor roots get per-instance ids; its static scenery is class 0. When a renderer cannot serve an output, the
  core maps that to `needs_renderer`, delivers the sensors of a mixed group that it did serve, and makes
  `world.tick()` raise for the label sensor instead of leaving it silently without a frame. A transient capture
  failure (a timeout, a renderer error
  or a disconnect) is not a capability gap: it stays in `last_tick` and the core log, and only
  `tick(raise_on_sensor_error=True)` raises it. A capture is rejected rather than guessed.
- **Rooftop clutter.** Omniverse releases the `roof_structure` labels (about 90,000 point instances) to fit Kit's
  65,533-uid semantic table, so rooftop units read as class 0 there. Unreal and the page still class them.
- **Walkers.** Omniverse draws Rocketbox bodies only (MIT) and never references the CARLA-derived peds24 bodies, whose
  MetaHuman-derived parts restrict dataset use. Unreal and the page draw the photoreal crowd. Ids and the `pedestrian`
  class are the same; appearance and apparel differ.
- **Depth timing.** The S4 rig's depth annotator returned the previous capture while RGB and semantic were current.
  Pose checks therefore use the semantic plane or read depth one step later. The M1 vehicle check tolerates the effect at
  0.5 m over 94 % of not-occluded ticks; the effect on an API consumer's depth is not characterised.
- **Look.** Night lighting, rain, lamp illumination and path tracing differ by renderer. These change the RGB a human
  would compare against, not the labels, unless a renderer's visibility pass changes with them.

The two clients that bracket the range are the browser page and the Omniverse client. They are not two settings of one
renderer; the differences below are the ones a dataset consumer can observe.

| Surface | Browser three.js | Omniverse Kit |
|---|---|---|
| Ground classes | labels its own ground meshes in-process | releases the tile ground labels and takes the core fill by default; curb and paint stay renderer-labelled |
| Instance and labels | all five planes, including instance and boxes | all five since M2; instance ids only for pool road users, static scenery class 0 (class-only labels on the whole-city export); amodal off by default |
| Rooftop clutter | `roof_structure` remains labelled | released in the session layer to fit 65,533 uids; reads as class 0 |
| Walkers | the photoreal crowd, including the CARLA-derived bodies | Rocketbox bodies only; a CARLA variant is substituted, never drawn |
| Depth | in-process; the S4 depth finding is specific to the Kit rig | the S4 rig returned the previous capture while RGB and semantic were current; the API effect is unmeasured |
| Look and attachability | WebGL2 authoring tool; no `render.hello`/`render.state`, so it cannot attach to the headless core | Kit RTX; a live protocol renderer, one sensor group at a time, the static 24-tile block by default or the whole city with the opt-in `--stream` |

The table is a difference list, not a ranking. The browser page is the reference for materials and the simulation; the
Omniverse client is the narrower USD-ecosystem implementation, and its gaps are stated rather than smoothed over.

Annex A.2 of `docs-vitepress/specs/omniverse-renderer-proposal.md` is the authoritative per-surface coverage list. Its conformance
rule matters more than any individual row: a call a renderer cannot serve must fail with the documented error, never
hang or return a silent black frame. A missing output is therefore detectable in a pipeline, which is the property a
dataset consumer needs.

## What this means for a dataset

The operational rules that follow from the split — which id to join on, how to treat filled classes, and what to
record with each run — are in [How to record a dataset](/how-to/record-a-dataset).

The state remains the reference through all of it. The practical encoding of the class table, the instance code and the
label fields lives in [Semantic classes](/reference/semantic-classes), [Instance codes](/reference/instance-codes) and
[Sensors](/reference/python-api/sensors); the measured costs are in [Measurements](/reference/measurements). For how the
core and a renderer exchange state and frames, see [Rendering clients and the alternatives](/explanation/rendering-clients)
and [The render protocol](/reference/render-protocol).
