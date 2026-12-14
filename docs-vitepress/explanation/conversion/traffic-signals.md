---
title: Traffic signals
kind: explanation
---

# Traffic signals

A signal has two separate parts on this branch. The hardware (mast, arm, heads) is a 20-byte `furn` record in the tile,
which `tools/usd/furniture_to_usd.py` turns into geometry. The light state is one function of the core's clock,
`signalState(t, servesEW)` in `sim/sim/signals.js`; the core sends it to the renderer as one byte per junction. Nothing
connects the two: no lens in the live Omniverse scene changes colour.

```mermaid
flowchart LR
  T["traffic.time<br/>core clock, seconds"] --> F["signalState(t, servesEW)<br/>sim/sim/signals.js"]
  F --> CARS["sim/sim/traffic.js<br/>cars hold at the stop bar on red or amber"]
  F --> API["bridge.js lightState<br/>world.get_traffic_light_state(heading)"]
  F --> BYTE["render.state<br/>1 byte per junction"]
  BYTE --> OM["actors.py decode_signal<br/>decoded, drawn by no pool"]
  API --> REC["tools/usd/sim_to_usd.py<br/>one sphere per junction and axis"]
  FURN["tile furn records<br/>k = 5 mast, k = 6 pedestrian head"] --> HW["furniture_to_usd.py<br/>static mast, arm, 2 heads"]
```

## The state: a 40 s cycle on `traffic.time`

The tile's `nodes` list marks signalised junctions with a `signal` flag (`core/world/simTile.mjs`); `traffic.signals`
in `sim/sim/traffic.js` is the set of those junction keys. Every signalised junction uses the same cycle:

| second in the 40 s cycle | north-south (`servesEW = false`) | east-west (`servesEW = true`) |
|---|---|---|
| 0-15 | green | red |
| 15-18 | amber | red |
| 18-20 | red | red |
| 20-35 | red | green |
| 35-38 | red | amber |
| 38-40 | red | red |

- A car belongs to the axis its travel direction is mostly on: `Math.abs(dirx) > Math.abs(dirz)` selects east-west
  (`sim/sim/traffic.js`). It holds at the stop bar on red, and on amber when it cannot brake in time.
- `walkTimeLeft(t, servesEW)` returns the seconds of green left on an axis. Walkers use it so they do not step into a
  crossing they cannot finish.
- `world.get_traffic_light_state(heading)` maps the heading to an axis and returns `green`, `yellow` or `red`, with
  `time_left` and `axis` (`bridge.js`).
- `signals()` in `core/sim/world.mjs` returns `{key, x, z, ns, ew}` for every signalised junction of the loaded tiles.
- The renderer receives one byte per junction in the order of the `signals` list that `render.state` carries when the
  set changes (`core/api/render.mjs`): bits 0-1 the north-south state, bits 2-3 the east-west state, with 0 red, 1 amber,
  2 green. The byte sits in the frame block after the walker records and is padded to a multiple of 4
  ([Actor tracks](/reference/actor-tracks)).

There is no per-head state: every head that serves an axis shows the same state, and the cycle has no adaptive timing,
no failures and no pedestrian countdown.

## The hardware: `furn` records to USD

A mast is a `furn` record with `k = 5` (`x`, `z` tile-local, `y` absolute ground height, `rot`, and `p0` the width of
the wider crossed road); a pedestrian head is `k = 6`. `furniture_to_usd.py` builds, for each mast:

- a pole, a curved arm scaled in Z by `reach / 4.6`, with `reach = clamp(1.8 + 0.30 * p0, 3.6, 7.4)` m;
- two heads: one at the arm tip (4.631 m along the arm, 5.88 m up) and one on the pole (0.42 m along, 5.30 m up);
- a head yaw from `sg_arm_aim`, which tries arms 45 degrees either side of the corner bisector, then steps of 10 degrees, and
  keeps the arm whose tip and three points down the road (7, 14 and 22 m) lie on the carriageway;
- three lens spheres of radius 0.152 m per head, with plain `UsdPreviewSurface` colours `lens_red` `#c22314`,
  `lens_amber` `#b87a12`, `lens_green` `#1c8a44`. The materials have no emissive input.

A pedestrian head becomes a `signalPed` housing without its hand or walking-person faces. The semantic pass labels masts
`traffic_signal` and pedestrian heads `pedestrian_signal`. The 24-tile stage contains 92 `traffic_signal` prims
(2,964 instances) and 40 `pedestrian_signal` prims (70 instances) (`tools/usd/omniverse/usd_census.md`).

![A corner in the Omniverse renderer: one mast arm with two yellow heads, no lens lit](/img/conv/live-om-showcase4.jpg)

*`out/showcase/rgb_4.png` from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 4). The heads are the
static export geometry; the frame's signal bytes were decoded and discarded.*

## The recorded stage and the live renderer

| Path | What it draws for signals |
|---|---|
| `sim_to_usd.py` -> `out/usd/sim/sim.usda` | Runs a simulation through the API, reads every signalised junction from `map.get_junctions`, and writes one sphere per (junction, axis): radius 0.32 m, 4 m above the junction, offset -2 m (north-south) or +2 m (east-west) in both x and z. `displayColor` and a `state` string are keyed at every tick; the API's `yellow` is drawn `amber`. The 24-tile stage has 22 signalised junctions, so 44 spheres with 1,200 samples at 20 Hz |
| Live Omniverse renderer | The static heads from `furn/`. `actors.py` decodes the byte (`decode_signal`, `ActorTable.signal_states()`) for checks, but `kit_host.py` builds only a `VehiclePool` and a `WalkerPool`, so nothing uses it |

`scene.open_stage` clears the `/Sim` reference in the session layer before the pools create their roots
(`release_recorded_sim` in `scene.py`), because the recorded take would otherwise draw its own vehicles, walkers and signal
spheres under the live ones. The 44 spheres go with it. A live session therefore shows correct hardware and no light
state. Replaying a take through the recorded `sim.usda` does show the cycle.

## What is converted

| Source fact | Recorded `sim.usda` | Live Omniverse |
|---|---|---|
| head and mast geometry, two heads per mast, aim | built from `furn` records | built, static |
| which lens is lit | not represented | not represented (lens diffuse colour only) |
| phase per junction and axis | 44 spheres with colour and `state` over time | byte decoded, no prim |
| pedestrian WALK, hand, countdown | housing only | housing only |
| time left in the phase | in the NPZ (`sig_ns_left`, `sig_ew_left`), not in the USD | in the API, not in the stage |

The 44 spheres are 22 junctions times 2 axes, placed at the junction; they are not 44 heads. The exported hardware has
two heads per mast and one mast per second approach (`i % 2 === 0` in `tools/pipeline/compile.mjs`). The API spells the
amber phase `yellow`; `sim_to_usd.py` maps it to `amber`.

The live-renderer description is read from code: no signal pool exists and `/Sim` is cleared before the pools run. No
capture at a signal head with a measured pixel exists in the repository; "unlit" means no emissive input and no runtime
write.

## What the byte gives a dataset

A perception label for a signal head is `traffic_signal` whether the lamp is red or green. The phase comes from the signal bytes in `render.state`: one byte per signalised junction per tick ([Actors](/explanation/conversion/actors)), so the tick a label is captured at joins to the phase of every junction. The exported lens materials hold one fixed colour, which is one moment of the 40 s cycle. A signal pool that writes the lens materials from the decoded byte does not exist in this tree.
