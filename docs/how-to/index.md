---
title: How-to guides
kind: how-to
---

# How-to guides

Each guide below does one task with `spatialtwin`, the core (`core/serve.mjs`) or the Omniverse renderer
(`renderer/run_omniverse.py`). If you have not run anything yet, start with
[Your first Omniverse frame](/tutorials/first-frame); for the reasons behind a step, see
[Explanation](/explanation/).

```mermaid
flowchart LR
  A["Get the USD export<br/>get-the-usd-assets or export-usd"] --> B["Start core + renderer<br/>run-omniverse-renderer"]
  B --> C["Control the scene<br/>spawn-and-drive-vehicle, control-walkers"]
  B --> D["Capture<br/>capture-rgb-semantic-depth"]
  C --> D
  D --> E["Decode and label<br/>decode-segmentation, get-bounding-boxes"]
  D --> F["Record<br/>record-a-dataset"]
  K["Core only, no renderer<br/>node core/serve.mjs"] --> G["query-buildings, render-a-2d-map"]
```

## Set up

- [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer): start the core and the renderer with
  `run_omniverse.py`, connect a `spatialtwin` script and capture a frame. Start here for Omniverse.
- [How to install and start the simulator](/how-to/install-and-start): start the core and the renderer, install the
  Python client, and check that the city is loaded.
- [How to build from source](/how-to/build-from-source): run the core and the exporters from a checkout, run the checks, and
  build the Python wheel and the docs site.
- [How to migrate to spatialtwin](/how-to/migrate-to-spatialtwin): rename `valdrada` imports to `spatialtwin`, and find
  or silence the deprecation warning.
- [How to port a CARLA script to Valdrada](/how-to/port-a-carla-script): run a CARLA 0.9.15 or 0.9.16 script against
  `spatialtwin`.

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/install-and-start"><img src="/img/howto/install-first-frame.jpg" width="240" alt="A loaded first frame of W 120th St and Amsterdam Ave"></a><figcaption style="font-size:13px; color:#57606a;">Install and start: a loaded first frame</figcaption></figure>
</div>

## Capture images and labels

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/capture-rgb-semantic-depth"><img src="/img/howto/capture-planes.png" width="240" alt="RGB, semantic and depth planes of one showcase capture"></a><figcaption style="font-size:13px; color:#57606a;">Capture: three planes, one frame</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/decode-segmentation"><img src="/img/howto/decode-class-masks.png" width="240" alt="Six per-class masks from a semantic plane"></a><figcaption style="font-size:13px; color:#57606a;">Decode: per-class masks</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/get-bounding-boxes"><img src="/img/howto/boxes-2d-labels.jpg" width="240" alt="Numbered bounding boxes on a label frame"></a><figcaption style="font-size:13px; color:#57606a;">Boxes: nine labels and their legend</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/move-camera-and-attach"><img src="/img/howto/camera-chase.jpg" width="240" alt="A chase camera behind a car"></a><figcaption style="font-size:13px; color:#57606a;">Camera: the attached chase view</figcaption></figure>
</div>

- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth): three cameras at one pose, one
  `world.tick()`, three image files from the same frame.
- [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach): place a camera, move it along a
  path, or mount it on a vehicle so it follows every tick.
- [How to decode segmentation planes](/how-to/decode-segmentation): class-id images to per-class masks, and 24-bit
  instance codes to per-object masks.
- [How to get bounding boxes](/how-to/get-bounding-boxes): visible and amodal 2D boxes, occlusion, 3D boxes, and
  COCO and KITTI export.

## Query the city (no renderer needed)

- [How to find buildings by name, use and place](/how-to/query-buildings): every hospital, school or police station,
  the building nearest a point or under a depth pixel, and the same facts read from a USD tile.
- [How to render a 2D map of the streets and buildings](/how-to/render-a-2d-map): the road graph by street name, and a
  PNG of footprints coloured by use with street names and a legend.

## Record data

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/record-a-dataset"><img src="/img/howto/record-frame-planes.jpg" width="240" alt="One recorded frame: RGB, semantic, instance and depth planes"></a><figcaption style="font-size:13px; color:#57606a;">Record: one frame, four planes</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/record-a-dataset"><img src="/img/howto/record-frame-planes.jpg" width="240" alt="RGB, semantic, instance and depth planes of one recorded frame"></a><figcaption style="font-size:13px; color:#57606a;">Record: four planes of frame 000114</figcaption></figure>
</div>

- [How to record a dataset](/how-to/record-a-dataset): a synchronized camera rig, a fixed capture interval, one file
  per frame and an index that joins them.

## Simulate sensors

- [How to run the radio renderer](/how-to/run-the-radio-renderer): start the core with the Sionna RT radio renderer and
  estimate a patient's breathing and heart rates from a simulated UWB radar.
- [How to render rays and radio maps](/how-to/render-rays-and-radio-maps): draw the Sionna RT propagation paths and a
  path-gain map of the radar test room, a saved capture, Sionna's Munich scene or your own Mitsuba XML scene.

## Control the scene

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/spawn-and-drive-vehicle"><img src="/img/howto/drive-chase.jpg" width="240" alt="A chase view behind an autopilot taxi"></a><figcaption style="font-size:13px; color:#57606a;">Drive: the autopilot taxi from behind</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/control-walkers"><img src="/img/howto/walkers-showcase.jpg" width="240" alt="Four API walkers on a sidewalk"></a><figcaption style="font-size:13px; color:#57606a;">Walkers: four API walkers approaching</figcaption></figure>
</div>

- [How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle): spawn on a lane, drive with throttle and brake,
  then hand the car to the traffic simulation with a planned turn.
- [How to control walkers](/how-to/control-walkers): walk a pedestrian along a sidewalk route, or steer one directly.

## Render in Omniverse

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/run-omniverse-renderer"><img src="/img/omni/showcase-view3-rgb.jpg" width="240" alt="A showcase view rendered by Omniverse Kit"></a><figcaption style="font-size:13px; color:#57606a;">Render: a Kit showcase frame</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/run-omniverse-checks"><img src="/img/omni/s4-walkers-rgb.jpg" width="240" alt="Rocketbox walkers rendered by Kit"></a><figcaption style="font-size:13px; color:#57606a;">Checks: the S4 walker render</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/open-in-omniverse-gui"><img src="/img/omni/tutorial-first-frame-rgb.jpg" width="240" alt="The tutorial first frame rendered by Kit"></a><figcaption style="font-size:13px; color:#57606a;">GUI: the tutorial first frame</figcaption></figure>
</div>

- [How to export the city to USD](/how-to/export-usd): write the loaded city as OpenUSD for Kit.
- [How to get the prebuilt USD assets](/how-to/get-the-usd-assets): download and verify the 24-tile `out/usd/` from the
  Hugging Face dataset or the Google Drive zip instead of running the exporters, and publish a new revision.
- [How to get the whole-city USD export](/how-to/get-the-whole-city-usd): the 149 district stages and the master stage
  of all 3,532 near tiles (Hugging Face, 10.1 GB); fetch one district or everything, and open it in Isaac Sim.
- [How to open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui): view the exported scene in Isaac Sim,
  without the core.
- [How to run the Omniverse checks](/how-to/run-omniverse-checks): the M0 to M3, outputs, pose-change and actor checks
  against a live Kit, and the Kit-free host checks.
- [How to iterate with the dev-kit session](/how-to/iterate-with-the-dev-kit-session): reload the renderer code in a
  running Kit in seconds instead of restarting it.
- [How to choose where ground classes come from](/how-to/choose-ground-class-source): the core's fill from the
  simulation's surface map, or the labels stored in the USD export.

## Fix problems

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/fix-empty-semantic-captures"><img src="/img/howto/capture-semantic.png" width="240" alt="A semantic plane with distinct class colours"></a><figcaption style="font-size:13px; color:#57606a;">Empty semantic: what a filled plane looks like</figcaption></figure>
</div>

| Symptom | Guide |
|---|---|
| a capture is black, or the semantic plane is all class 0 | [How to fix empty semantic captures](/how-to/fix-empty-semantic-captures) |
| Kit is silent for minutes, the container exits, Ctrl-C does not stop it | [How to fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) |
| `EADDRINUSE`, `already listens`, `uv` I/O error, docs build I/O error | [How to fix port and uv errors](/how-to/fix-port-and-uv-errors) |
