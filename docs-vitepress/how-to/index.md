---
title: How-to guides
kind: how-to
---

# How-to guides

Recipes for a developer who already has a running simulator and a goal. Each guide starts from a sensible point,
gives numbered steps, and stops when the goal is reached. If you are new, do [Your first Omniverse frame](/tutorials/first-frame)
first; if you want the reasoning behind a step, follow the links into [Explanation](/explanation/).

## Set up

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/install-and-start"><img src="/img/howto/install-first-frame.jpg" width="240" alt="A loaded first frame of W 120th St and Amsterdam Ave"></a><figcaption style="font-size:13px; color:#57606a;">Install and start: a loaded first frame</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/build-from-source"><img src="/img/howto/build-dev-frame.jpg" width="240" alt="The browser three.js reference frame of the intersection"></a><figcaption style="font-size:13px; color:#57606a;">Build from source: the reference frame</figcaption></figure>
</div>

- [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer) — start the core and the Omniverse
  renderer with one command, connect a `spatialtwin` script and capture a frame. Start here for Omniverse.
- [How to install and start the simulator](/how-to/install-and-start) — the Windows release, a Linux source checkout,
  a headless server, the Python client, and the check that the server is really ready.
- [How to build from source](/how-to/build-from-source) — the development client and server, the city assets, the
  release archive and the Python wheel.
- [How to migrate to spatialtwin](/how-to/migrate-to-spatialtwin) — the `valdrada` → `spatialtwin` rename, what it
  leaves alone, and how to find or silence the alias warning.

## Capture images and labels

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/capture-rgb-semantic-depth"><img src="/img/howto/capture-planes.png" width="240" alt="RGB, semantic and depth planes of one showcase capture"></a><figcaption style="font-size:13px; color:#57606a;">Capture: three planes, one frame</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/decode-segmentation"><img src="/img/howto/decode-class-masks.png" width="240" alt="Six per-class masks from a semantic plane"></a><figcaption style="font-size:13px; color:#57606a;">Decode: per-class masks</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/get-bounding-boxes"><img src="/img/howto/boxes-2d-labels.jpg" width="240" alt="Numbered bounding boxes on a label frame"></a><figcaption style="font-size:13px; color:#57606a;">Boxes: nine labels and their legend</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/move-camera-and-attach"><img src="/img/howto/camera-chase.jpg" width="240" alt="A chase camera behind a car"></a><figcaption style="font-size:13px; color:#57606a;">Camera: the attached chase view</figcaption></figure>
</div>

- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth) — one synchronized capture from one
  camera pose, written as three files.
- [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach) — place a camera, fly it along a
  path, or mount it on a vehicle so it follows every tick.
- [How to decode segmentation planes](/how-to/decode-segmentation) — class-id images, per-class masks, 24-bit
  instance codes and per-object masks.
- [How to get bounding boxes](/how-to/get-bounding-boxes) — visible and amodal boxes, occlusion, 3D boxes, COCO and
  KITTI exports.

## Query the city

- [How to find buildings by name and use](/how-to/query-buildings) — hospitals, schools and police stations, the building
  nearest a point or under a depth pixel, and the same facts read back from a USD tile.

- [How to render a 2D map of the streets and buildings](/how-to/render-a-2d-map) — the road graph by street name, and a
  PNG map of footprints coloured by use, with street names and a legend; no renderer needed.

## Record data

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/record-a-dataset"><img src="/img/howto/record-contact-sheet.jpg" width="240" alt="A contact sheet of twenty recorded chase-camera frames"></a><figcaption style="font-size:13px; color:#57606a;">Record: twenty frames, server names</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/record-a-dataset"><img src="/img/howto/record-frame-planes.jpg" width="240" alt="RGB, semantic, instance and depth planes of one recorded frame"></a><figcaption style="font-size:13px; color:#57606a;">Record: four planes of frame 000114</figcaption></figure>
</div>

- [How to record a dataset](/how-to/record-a-dataset) — a synchronized rig, a fixed capture cadence, one file per
  frame, and the index that joins them.

## Control the scene

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/spawn-and-drive-vehicle"><img src="/img/howto/drive-chase.jpg" width="240" alt="A chase view behind an autopilot taxi"></a><figcaption style="font-size:13px; color:#57606a;">Drive: the autopilot taxi from behind</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/control-walkers"><img src="/img/howto/walkers-showcase.jpg" width="240" alt="Four API walkers on a sidewalk"></a><figcaption style="font-size:13px; color:#57606a;">Walkers: four API walkers approaching</figcaption></figure>
</div>

- [How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle) — pick a lane pose, drive manually, then hand
  the car to the traffic simulation.
- [How to control walkers](/how-to/control-walkers) — walk a pedestrian along a sidewalk route or steer one directly.

## Render in Omniverse

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/run-omniverse-renderer"><img src="/img/omni/showcase-view3-rgb.jpg" width="240" alt="A showcase view rendered by Omniverse Kit"></a><figcaption style="font-size:13px; color:#57606a;">Render: a Kit showcase frame</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/run-omniverse-checks"><img src="/img/omni/s4-walkers-rgb.jpg" width="240" alt="Rocketbox walkers rendered by Kit"></a><figcaption style="font-size:13px; color:#57606a;">Checks: the S4 walker render</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/open-in-omniverse-gui"><img src="/img/omni/tutorial-first-frame-rgb.jpg" width="240" alt="The tutorial first frame rendered by Kit"></a><figcaption style="font-size:13px; color:#57606a;">GUI: the tutorial first frame</figcaption></figure>
</div>

- [How to export the city to USD](/how-to/export-usd) — write the loaded scene as OpenUSD for Kit.
- [How to get the prebuilt USD assets](/how-to/get-the-usd-assets) — download and verify the exported `out/usd/` (the
  24-tile block) from the public Hugging Face dataset or the Google Drive zip instead of running the exporters, and
  publish a new revision.
- [How to get the whole-city USD export](/how-to/get-the-whole-city-usd) — the 150 district stages and the master stage
  of all 3,532 tiles (Hugging Face, 10.1 GB): fetch one district or everything, open it in Isaac Sim, what the streaming
  renderer needs.
- [How to open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui) — inspect the exported scene in Isaac
  Sim before running the client.
- [How to run the Omniverse checks](/how-to/run-omniverse-checks) — the M0 to M3, outputs, pose-change and actor checks
  against a live Kit, and the host checks.
- [How to iterate with the dev-kit session](/how-to/iterate-with-the-dev-kit-session) — reload the renderer code in a
  running Kit in seconds instead of restarting it.
- [How to choose where ground classes come from](/how-to/choose-ground-class-source) — the core's class fill or the
  renderer's own labels.

## Fix problems

<div style="display:flex; gap:14px; flex-wrap:wrap; margin:10px 0 18px;">
<figure style="margin:0; width:240px;"><a href="/how-to/fix-empty-semantic-captures"><img src="/img/howto/capture-semantic.png" width="240" alt="A semantic plane with distinct class colours"></a><figcaption style="font-size:13px; color:#57606a;">Empty semantic: what a filled plane looks like</figcaption></figure>
<figure style="margin:0; width:240px;"><a href="/how-to/fix-port-and-uv-errors"><img src="/img/howto/install-first-frame.jpg" width="240" alt="A loaded first frame from a running server"></a><figcaption style="font-size:13px; color:#57606a;">Port and uv: a server that did start</figcaption></figure>
</div>

- [How to fix empty semantic captures](/how-to/fix-empty-semantic-captures) — the capture arrives, but the class
  image is blank or uniform.
- [How to fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) — recover a stalled or dead Omniverse process.
- [How to fix port and uv errors](/how-to/fix-port-and-uv-errors) — a busy API port, a server that will not start,
  or a Python environment that will not build.
