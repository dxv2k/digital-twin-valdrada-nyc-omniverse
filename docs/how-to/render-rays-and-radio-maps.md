---
title: How to render rays and radio maps
kind: how-to
---

# How to render rays and radio maps

Goal: write a PNG of a scene seen from above, with the Sionna RT propagation paths as lines, a radio map (path gain in
dB) painted on a horizontal plane and a colour bar. The scene is the UWB radar test room, a saved capture of a running
simulation, Sionna's Munich scene, or a Mitsuba XML scene such as one tile of New York City.

```mermaid
flowchart LR
  A["test room"] --> V["python -m radio.visualize"]
  B["radio renderer<br/>--save-captures"] -- "capture_*.json" --> V
  C["Munich scene"] --> V
  E["city tile"] -- "tile_to_mitsuba.py" --> D["Mitsuba XML"]
  D --> V
  V --> P["PNG: paths, radio map, colour bar"]
```

The tool renders on the CPU on purpose: on NVIDIA driver 555 the CUDA render of the picture aborts. A figure of
1600 x 1000 pixels at 128 samples per pixel takes about 1 minute (in the container: room 52 s, Munich 53 s, city tile
57 s).

## Prerequisites

- A checkout of this repository.
- For Docker: Docker with Compose. Drawing needs no GPU.
- For the host: Python 3.12 with `pip install sionna-rt==2.2.1 numpy`, and the LLVM library (on Debian and Ubuntu, the
  `libllvm` package). If Dr.Jit does not find it, set `DRJIT_LIBLLVM_PATH` to the `libLLVM` file.
- For a saved capture: what [How to run the radio renderer](/how-to/run-the-radio-renderer) needs, with its NVIDIA GPU.
- For a city tile: [`uv`](https://docs.astral.sh/uv/) and the compiled tiles in `data/tiles` (`./fetch core`).

## 1. Choose where to run

Use one of the two.

**Docker.** Build the image once, then run the tool from the repository root. The container sees the repository
read-only, so it writes to the mounted `/out`:

```bash
docker compose --profile radio build radio
mkdir -p _out/viz
docker run --rm -v "$PWD:/workspace/valdrada:ro" -v "$PWD/_out/viz:/out" -w /workspace/valdrada/renderer \
  valdrada-radio:sionna-2.2.1 python -m radio.visualize room --out /out/room.png
```

The files the container writes are owned by root.

**Host.** From `renderer/`:

```bash
cd renderer
python -m radio.visualize room --out ../_out/viz/room.png
```

The command prints the seconds spent on each stage (scene load, paths, radio map, render, total) and the path of the
PNG.

## 2. Render the test room

```bash
docker run --rm -v "$PWD:/workspace/valdrada:ro" -v "$PWD/_out/viz:/out" -w /workspace/valdrada/renderer \
  valdrada-radio:sionna-2.2.1 python -m radio.visualize room --out /out/room.png
```

On the host, from `renderer/`:

```bash
python -m radio.visualize room --out ../_out/viz/room.png
```

The picture shows the room of the radio renderer without its ceiling, the radar (TX and RX share one point), the chest
target and the paths from the radar to the chest and back, with the room's own echoes. Grey lines run below the radio
map. The map lies at chest height, 0.8 m above the floor.

## 3. Render a capture of a running simulation

The radio renderer writes a capture file when you give it `--save-captures DIR` together with `--save-frames`: frame
numbers separated by commas, or `all`.

1. Start the core and a renderer that saves every capture. Use one of the two, from the repository root.

   Docker:

   ```bash
   mkdir -p _out/viz/captures
   docker compose --profile radio up -d core
   docker compose --profile radio run --rm --no-deps -v "$PWD/_out/viz/captures:/captures" radio \
     python -m radio --port 2000 --save-captures /captures --save-frames all
   ```

   Host, the core in one terminal and the renderer in a second one:

   ```bash
   python core/serve.py --port 2000 --host 127.0.0.1 --idle-fps 0
   ```

   ```bash
   cd renderer
   python -m radio --host 127.0.0.1 --port 2000 --save-captures ../_out/viz/captures --save-frames all
   ```

2. In another terminal, take captures:

   ```bash
   python PythonAPI/examples/radar_vitals.py --breath-hz 0.25 --heart-hz 1.2 --distance 2.0
   ```

3. Stop the renderer with Ctrl-C. Choose a file from `_out/viz/captures`; the name is `capture_<frame>_<sensor>.json`,
   with the id of the radar. To find the files of frame 200, list `_out/viz/captures/capture_000200_*.json`.

4. Render the file. Replace `capture_000200_101.json` with the name of yours.

   Docker:

   ```bash
   docker compose --profile radio down
   docker run --rm -v "$PWD:/workspace/valdrada:ro" -v "$PWD/_out/viz:/out" -w /workspace/valdrada/renderer \
     valdrada-radio:sionna-2.2.1 \
     python -m radio.visualize room --capture /out/captures/capture_000200_101.json --out /out/capture.png
   ```

   Host, from `renderer/`:

   ```bash
   python -m radio.visualize room --capture ../_out/viz/captures/capture_000200_101.json --out ../_out/viz/capture.png
   ```

The picture has the room, the radar pose and the chest targets of that capture, and the paths are computed again from
them. The capture's radar settings replace `--frequency`, `--bandwidth` and `--max-depth`.

## 4. Render the Munich scene

The scene ships with Sionna RT.

```bash
docker run --rm -v "$PWD:/workspace/valdrada:ro" -v "$PWD/_out/viz:/out" -w /workspace/valdrada/renderer \
  valdrada-radio:sionna-2.2.1 python -m radio.visualize munich --out /out/munich.png
```

On the host, from `renderer/`:

```bash
python -m radio.visualize munich --out ../_out/viz/munich.png
```

## 5. Render a tile of New York City

1. From the repository root, export the tile at W 120th St and Amsterdam Ave to a Mitsuba XML scene:

   ```bash
   uv run --no-config --no-project --with usd-core --with numpy --with pillow \
     python renderer/radio/tile_to_mitsuba.py --lat 40.80955 --lon -73.95905 --out _out/viz/nyc_tile
   ```

   It prints the offset of the scene: API position = scene position + offset. `--tx`, `--rx`, `--camera` and
   `--look-at` below are in scene coordinates.

2. Render it:

   ```bash
   docker run --rm -v "$PWD:/workspace/valdrada:ro" -v "$PWD/_out/viz:/out" -w /workspace/valdrada/renderer \
     valdrada-radio:sionna-2.2.1 python -m radio.visualize xml /out/nyc_tile/scene.xml \
     --tx 148 -18 26 --rx 83 -86 5 --camera -20 -330 320 --look-at 115 -20 5 --rm-height 5 --out /out/nyc_tile.png
   ```

   On the host, from `renderer/`:

   ```bash
   python -m radio.visualize xml ../_out/viz/nyc_tile/scene.xml \
     --tx 148 -18 26 --rx 83 -86 5 --camera -20 -330 320 --look-at 115 -20 5 --rm-height 5 --out ../_out/viz/nyc_tile.png
   ```

## 6. Render another Mitsuba XML scene

Name each material in the file after an ITU radio material, for example `mat-itu_concrete`. Give the TX and RX
positions in the scene's coordinates, in metres:

```bash
python -m radio.visualize xml SCENE.xml --tx X Y Z --rx X Y Z --out ../_out/viz/scene.png
```

In Docker, a scene outside the repository needs its own mount, with the meshes it refers to:

```bash
docker run --rm -v "$PWD:/workspace/valdrada:ro" -v "$PWD/_out/viz:/out" -v "/path/to/scene:/scene:ro" \
  -w /workspace/valdrada/renderer valdrada-radio:sionna-2.2.1 \
  python -m radio.visualize xml /scene/SCENE.xml --tx X Y Z --rx X Y Z --out /out/scene.png
```

## Change the radio or the picture

All three commands take these options:

| Option | Sets |
|---|---|
| `--out` | the PNG to write; default `room.png`, `munich.png` or `xml.png` |
| `--frequency`, `--bandwidth` | the radio, in Hz; default `7.9872e9` and `499.2e6` |
| `--max-depth` | the most interactions on one path; in the room the chest counts as one, so a chest path has at most `max-depth` − 1 reflections; default 3 |
| `--camera X Y Z`, `--look-at X Y Z` | the view |
| `--resolution W H` | the size of the scene image in pixels; default 1600 1000 |
| `--spp` | camera rays per pixel; default 128 |
| `--rm-cell` | the radio map's cell size in metres; default 0.05 in the room, else 2 |
| `--rm-height` | the radio map's height (z) in metres; default chest height in the room, else the RX height |
| `--rm-samples` | the rays of the radio map; default 50,000,000 |
| `--vmin`, `--vmax` | the ends of the colour scale in dB; default -65 and -50 in the room, else -120 and -60 |

The coordinates of `--camera`, `--look-at` and `--rm-height` depend on the command:

| Command | Coordinates |
|---|---|
| `room`, `room --capture` | relative to the floor centre of the room. The capture file holds world coordinates: subtract its `origin` from a position in it |
| `xml`, `munich` | the scene's own, as for `--tx` and `--rx` |
