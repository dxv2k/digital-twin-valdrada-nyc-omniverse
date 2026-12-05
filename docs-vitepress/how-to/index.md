---
title: How-to guides
kind: how-to
---

# How-to guides

Recipes for a developer who already has a running simulator and a goal. Each guide starts from a sensible point,
gives numbered steps, and stops when the goal is reached. If you are new, do [Your first frame](/tutorials/first-frame)
first; if you want the reasoning behind a step, follow the links into [Explanation](/explanation/).

## Set up

- [How to install and start the simulator](/how-to/install-and-start) — the Windows release, a Linux source checkout,
  a headless server, the Python client, and the check that the server is really ready.
- [How to build from source](/how-to/build-from-source) — the development client and server, the city assets, the
  release archive and the Python wheel.

## Capture images and labels

- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth) — one synchronized capture from one
  camera pose, written as three files.
- [How to move a camera or attach it to an actor](/how-to/move-camera-and-attach) — place a camera, fly it along a
  path, or mount it on a vehicle so it follows every tick.
- [How to decode segmentation planes](/how-to/decode-segmentation) — class-id images, per-class masks, 24-bit
  instance codes and per-object masks.
- [How to get bounding boxes](/how-to/get-bounding-boxes) — visible and amodal boxes, occlusion, 3D boxes, COCO and
  KITTI exports.

## Record data

- [How to record a dataset](/how-to/record-a-dataset) — a synchronized rig, a fixed capture cadence, one file per
  frame, and the index that joins them.

## Control the scene

- [How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle) — pick a lane pose, drive manually, then hand
  the car to the traffic simulation.
- [How to control walkers](/how-to/control-walkers) — walk a pedestrian along a sidewalk route or steer one directly.

## Render in Omniverse

- [How to export the city to USD](/how-to/export-usd) — write the loaded scene as OpenUSD for Kit.
- [How to open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui) — inspect the exported scene in Isaac
  Sim before running the client.
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) — start the client against the core and capture
  a frame.
- [How to run the Omniverse checks](/how-to/run-omniverse-checks) — the M0, M1 and S4 checks against a live Kit.
- [How to choose where ground classes come from](/how-to/choose-ground-class-source) — the core's class fill or the
  renderer's own labels.

## Fix problems

- [How to fix empty semantic captures](/how-to/fix-empty-semantic-captures) — the capture arrives, but the class
  image is blank or uniform.
- [How to fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) — recover a stalled or dead Omniverse process.
- [How to fix port and uv errors](/how-to/fix-port-and-uv-errors) — a busy API port, a server that will not start,
  or a Python environment that will not build.
