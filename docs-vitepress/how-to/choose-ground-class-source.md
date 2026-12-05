---
title: How to choose where ground classes come from
kind: how-to
---

# How to choose where ground classes come from

Ground pixels in a semantic capture can be labelled two ways. By default the core fills them from the simulation's
surface query, which yields the finer road classes. You can instead keep the labels the USD export already carries and
tell the core to fill nothing. This changes only the ground; buildings, vegetation and actors are unaffected.

## Default: the core fills the ground

Do nothing. `kit_host.py` opens the stage, removes the labels from the ground meshes and the `Roads/R*` meshes in the
session layer (the files on disk are untouched), and connects without a `ground_classes` field. The core treats
`omniverse` as opted in, asks for a depth plane with every semantic capture, and fills the unlabelled ground pixels
from the simulation's surface.

The renderer log confirms it:

```text
[m0] ground     : released grass …, road …, sidewalk …, terrain … on … ground prims (session layer); kept Curb, PaintWhite, PaintYellow labelled; the core fills the released pixels from the simulation's surface
```

The `Curb`, `PaintWhite` and `PaintYellow` prims keep the export's labels (classes `curb`, `road_marking`,
`lane_marking_yellow`). The fill adds the finer classes the export lacks — `gutter`, `bus_lane`, `plaza` and
`footpath` — and relabels the released pixels with them. [Ground truth](/explanation/ground-truth) explains the
surface mapping and why it is an inference.

## Keep the renderer's own labels

Pass the flag to the renderer, from the repository root so `$PWD` is the tree to mount:

```bash
docker run --rm --name omni-renderer --network host --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py \
  --host 127.0.0.1 --port 2000 --renderer-ground-labels
```

or append `-e VALDADA_RENDERER_GROUND_LABELS=1` to that `docker run` line. The environment variable accepts `1`,
`true`, `yes` or `on`.

With compose, add the environment for one run:

```bash
docker compose -f tools/usd/omniverse/docker/docker-compose.yml run --rm \
  -e VALDADA_RENDERER_GROUND_LABELS=1 renderer
```

The renderer then logs:

```text
[m0] ground     : --renderer-ground-labels: keeping the renderer's ground classes (the core fills nothing)
```

and its hello carries `ground_classes: "renderer"`, so the core adds no depth plane and runs no fill. The semantic
plane carries `road`, `sidewalk`, `grass` and `terrain` from the export, plus `curb`, `road_marking` and
`lane_marking_yellow`.

If you write your own Kit host, the flag alone is not enough: after building the `RendererClient`, call
`scene.hello_with_renderer_ground_labels(client)` so the hello says `renderer`.

## Turn the fill off for every renderer

The core has a master switch:

```bash
env -u DISPLAY VALDRADA_GROUND_CLASSES=0 node tools/core/serve.mjs --port 2000 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

With it the core never fills, whichever value the hello declares. It is the blunt instrument; prefer the renderer flag
when only this backend should change.

## Check which mode is active

- Renderer log: `ground : released …` is the core-fill default; `ground : --renderer-ground-labels: …` is the
  renderer's own labels.
- Renderer hello line in its log: `ground_classes renderer` when it opted out.
- `check_ground_classes.py` exercises every hello value (core, renderer, booleans, unknown, no depth output) against
  the real core without Kit. It prints `N/M checks passed`.
- `check_m1.py --ground-labels core` and `--ground-labels renderer` run the vehicle check under each mode.

::: warning Costs, not just classes
The core fill cost about 1.5 s on its first tick and pushed M0's p95 over the 250 ms bar; that is why the M1 vehicle
check defaults to the renderer's own labels and measures the fill separately. If you need the finer ground classes
under a latency budget, fill them outside the capture or accept the spike. The numbers are in
[Measurements](/reference/measurements).
:::

Why the split exists at all, and how the fill uses depth and the surface query, is [Omniverse
design](/explanation/omniverse-design). The hello field and the class table are in [Omniverse client
modules](/reference/omniverse-client) and [Semantic classes](/reference/semantic-classes).
