# Demo video

`tools/demo_video/` renders a 98 s video (1920×1080, 30 fps) of the PoC from real runs: positions, claimed voxels, signals and actor states are what the simulation had at that moment. Only the drones are drawn enlarged. Output goes to `out/demo/` (not in git).

Needed: the finished runs in `runs/main/` (`spatialos.sweep`), an NVIDIA GPU with EGL, `ffmpeg`.

```bash
# 1. repeat three stored runs with a recorder (about 1 min each)
uv run python -m tools.demo_video.trace s_small_B_1 s_small_D_1
uv run python -m tools.demo_video.trace --ticks 1170 1235 s_small_D_lost_link_1

# 2. render: out/demo/spatialos-demo.mp4
uv run --with moderngl==5.12.0 python -m tools.demo_video.render
#    single frames, at video times in seconds: out/demo/preview_*.png
uv run --with moderngl==5.12.0 python -m tools.demo_video.render --still 20 84
```

| File | Job |
|---|---|
| `trace.py` | Repeats a run from its stored `config.yaml` and writes `trace.npz`. Fails unless `metrics` and `events.jsonl` equal the stored run; the comparison is in `compare.json`. |
| `data.py` | Reads traces, event logs, `metrics.json`, `report.md`, `WORKLOG.md`. |
| `gl.py` | 3D: city, drones, translucent voxels (moderngl, off-screen). |
| `hud.py` | 2D: counters, labels (Pillow). |
| `render.py` | The seven scenes, encoding. The GPU is chosen by name (`GPU`). |

Checks: `out/demo/numbers.json` lists every number of the totals and end card with its source; `out/demo/frames.jsonl` has the counters shown on every frame.

| Scene | Run | Simulation time | Speed |
|---|---|---|---|
| Title, city | city of `s_small`, seed 1 | – | – |
| Without claims | `s_small_B_1` | 600–640 s | 2× |
| With claims | `s_small_D_1` | 600–640 s | 2× |
| Side by side | both | 640–760 s, then the totals of the whole run | 10× |
| Lost link | `s_small_D_lost_link_1` | 1178–1228 s | 2× |
| End card | `report.md`, `WORKLOG.md` | – | – |

Counters start at 600 s, the start of the measured window (1178 s in the lost-link scene). A drone that collides flies on: the simulation counts collisions and does not remove drones.
