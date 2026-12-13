---
title: Traffic signals
kind: explanation
---

# Traffic signals

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

A traffic signal is two things that never meet in this pipeline: a piece of street hardware and a number that changes
with the clock. The hardware is compiled into the tiles as furniture. The number is computed in the core from the
simulation clock and sent to every renderer as a byte. No converter ever builds a lamp that the simulation lights, and the
Omniverse client never asks which lens is on. Understanding the conversion means understanding that split, because it decides
what each output can show.

## What the original system carries

The original browser client draws signal heads from two independent sources, and the compiled tile contains only one of
them.

The **hardware** is a 20-byte `furn` record in each tile bank: `k`, `p0`, `p1`, `p2` as bytes, then `x`, `y`, `z` and
`rot` as float32 (mirrored in `tools/usd/tile_to_usd.py:134-137`). Signal masts use
`k = 5` and pedestrian heads `k = 6`. The compiler writes one mast for every second approach around a signalised
junction (`i % 2 === 0`), with `p0` the wider of the two crossed carriageways and `rot` the corner bisector plus π
(`the city compiler, not part of this branch`). A pedestrian head is placed 1.2 m off the corner on the same bisector
(`compile.mjs:3520`). A fallback pass places a mast at corners the first pass misses (`compile.mjs:3591`). `x` and `z`
are tile-local, while `y` is the absolute ground height; that mixed datum is the compiler's, not the exporter's
(`tools/usd/furniture_to_usd.py:22-28`).

The geometry that turns those records into a head is the browser's SG13 kit
(`sim/city/furnitureKit.js:720-815`).
It is a 6.15 m octagonal shaft, a curved arm authored at 4.6 m, and a 0.343 × 1.029 × 0.178 m three-section head with a
12-inch lens in each visor. Each head claims one lit lens per colour (`sigR`, `sigA`, `sigG`) and a `signalLens` pool
for the dark glass; the lit lens is scaled to 1 and the other two to 0.001
(`sim/world/assemble.js:3429-3433`). The arm's reach is the crossed width, and the head's aim is chosen so it
faces the traffic that stops for it (`tools/usd/furniture_to_usd.py:1382-1404`).

The **state** is not in the tile at all. The tile's `nodes` section carries a `sig` flag per junction
(`core/world/simTile.mjs:257`), and the traffic model collects those keys into a set
(`sim/sim/traffic.js:675`). Everything else is a pure function of `traffic.time`:

| time in the 40 s cycle | north-south (`servesEW = false`) | east-west (`servesEW = true`) |
|---|---|---|
| 0–15 | green | red |
| 15–18 | amber | red |
| 18–20 | red | red |
| 20–35 | red | green |
| 35–38 | red | amber |
| 38–40 | red | red |

`signalState(t, servesEW)` is six comparisons and a modulo (`sim/sim/signals.js:1-17`). `walkTimeLeft` returns the
seconds of green left on an axis so a pedestrian does not step off the kerb into a crossing it cannot finish
(`signals.js:18-22`). A car is served by the axis its travel direction is mostly on: `Math.abs(dirx) > Math.abs(dirz)`
(`sim/sim/traffic.js:1014-1016`), and it holds at the stop bar for red, or for amber when it cannot brake in time
(`traffic.js:2196-2201`). The API exposes the same clock per heading, mapped to `green` / `yellow` / `red` with a
`time_left` and `axis` (`sim/api/bridge.js:1091-1103`).

There is no per-head state machine. A junction has one phase pair, every head that serves the same axis shows the same
state, and a recorded take needs one byte per junction per frame. That is the design's central trade: deterministic
replay and a one-byte state update, at the cost of per-approach lag, per-head failures, adaptive timing and a pedestrian
countdown phase. The protocol's own words are the same: bits 0–1 north-south, bits 2–3 east-west, 0 red, 1 amber,
2 green, one byte per junction in the order of the header's signal list
(`docs-vitepress/specs/actor-tracks.md:100-104`; `core/tracks/format.mjs:36-40,56-57`).

![The 40 s cycle and the byte it produces](/diagrams/conv-signals-clock.svg)

*Notice the shape: the cycle is a timetable, not a state graph, and the state compresses to four bits because the two
axes are the only independent facts. `traffic.time` is the only input; the same table is used by the traffic model, the
recorder, the browser's lamps and the API.*

## How the Unreal client handled signals (removed; reference)

The Unreal client is not part of this branch; this records how it read the block. It received the same frame block,
read the signal count, then stepped over the bytes without interpreting them: `P += (NS + 3) & ~3`. Nothing in its
actor code read a state byte, drives a lens or spawns a signal actor. The plugin's streaming code
does not consume a signal table either; it opens the city's built levels and cell tables
(`ValdradaStreaming.cpp:1-8`), so whatever head geometry those levels contain is drawn at whatever state the content
build left it in. The cell-package specification does declare a `signals` table — masts, heads and pedestrian heads with
kind, position and heading — and says the heads and lenses stay live because their state changes at run time
(`docs-vitepress/specs/cell-package.md:154,181,217`). The plugin consumes none of that table. The specification anticipates a
signal drawing the client does not implement.

This is not a limitation of the engine. The same file handles vehicle lamps carefully: the lamp byte goes into the
instance's custom data and `M_client_lamp` lights the per-vertex role
(`ValdradaActors.cpp:88-95,237-253`). Signals were simply not given the same treatment. The pre-M2 parity document records it
as a shared gap, not as an Omniverse shortfall: signal bytes are read only to skip them, and "traffic lights show the
static export state in both" (`docs-vitepress/specs/omniverse-ue5-parity.md:79`, pre-M2 document).

## How our converters handle signals

### The static hardware

`tools/usd/furniture_to_usd.py` is the only converter that builds something recognisable as a signal. It reads the same
`furn` records and places, for every `k = 5`:

- the pole (`signalMast` variant `Pole`), the curved arm (`Arm`) scaled in Z by `reach / 4.6`, and **two** heads
  (`Head`), one at the arm tip (`SG13_ARM.tipZ = 4.631 m`, `headY = 5.88 m`) and one on the pole
  (`poleZ = 0.42 m`, `poleY = 5.30 m`);
- a head yaw from `sg_arm_aim`, which tries 45° either side of the corner bisector and then ±10° steps, scoring whether
  three points down the road are on the carriageway; the chosen head normal is perpendicular to the arm and pointed at
  the traffic (`furniture_to_usd.py:1382-1404`);
- three 0.152 m lens spheres per head, one per section, with **diffuse** materials `lens_red` `#c22314`, `lens_amber`
  `#b87a12`, `lens_green` `#1c8a44` (`furniture_to_usd.py:740-751,791-811`).

`reach = clamp(1.8 + 0.30 · p0, 3.6, 7.4)` m (`furniture_to_usd.py:1474-1483`). Pedestrian heads (`k = 6`) become a
`signalPed` housing; the browser's lit hand and walking-person planes are **not** built
(`furniture_to_usd.py:813-830`). Both kinds are labelled `traffic_signal` and `pedestrian_signal` by the semantic pass.
The measured 24-tile stage has 92 `traffic_signal` prims carrying 2,964 PointInstancer instances (3,056 uids) and 40
`pedestrian_signal` prims with 70 instances (110 uids) (`tools/usd/omniverse/usd_census.md:176,184`).

The lens materials are the decisive detail. They are ordinary UsdPreviewSurface colours with no emissive input, because
the exporter had no state to bake. A lens is a tinted piece of glass in every frame.

### The recorded proxy

`tools/usd/sim_to_usd.py` does not use the head geometry at all. It asks the API for the map's junctions, keeps the
signalised ones, and writes **one sphere per (junction, axis)**: radius 0.32 m, at the junction's shared-frame position
offset by ±2 m on both x and z, and 4 m above the ground
(`tools/usd/sim_to_usd.py:452-466,559-566,796-806`). Each prim carries `junction`, `axis` and a string `state`, and its
`displayColor`/`state` are keyed at every tick. The API's `yellow` is code 1 and is drawn as `amber`, with
`(0.82, 0.02, 0.02)`, `(0.85, 0.42, 0.01)` and `(0.03, 0.62, 0.10)` (`sim_to_usd.py:102-104`).

The proxy is honest about what the core exposes: `world.get_traffic_light_state(heading)` returns a phase per approach
axis, not head positions, and the core's headless `signals()` returns one record per signalised junction
(`core/sim/world.mjs:109-117`). A sphere at the junction is therefore the right resolution of detail for the state, and
the wrong one for the hardware. The measured stage has 22 signalised junctions, hence 44 spheres, all with 1,200 time
samples at 20 Hz (`out/usd/sim/sim.usda`; `usd_census.md:60`).

### The live client

The live Omniverse client decodes the byte correctly. `decode_signal` splits the low and high pairs, `signal_names`
maps them to `red`/`amber`/`green`, and `ActorTable.signal_states()` joins the bytes to the core's signal list by order
(`tools/usd/omniverse/valdrada_omni/actors.py:69-77,269-283,384-389`). The values are exposed for diagnostics and
conformance checks. No pool consumes them, and `kit_host.py` constructs only a `VehiclePool` and a `WalkerPool`
(`kit_host.py:487-510`).

The recorded proxies do not survive into a live session. `scene.open_stage` clears the `/Sim` reference in the session
layer before the pools create their roots, because the recorded take would otherwise draw its own vehicles, walkers and
signal spheres on top of the pool's actors (`scene.py:137-187`). The 44 spheres leave with it. What remains in the
image is the static furniture heads in `/World/Tiles/T*/Furniture`, with their diffuse lens tints and no emissive
state. The pre-M2 parity document's "traffic lights show the static export state in both" is therefore a little generous to
Omniverse: the recorded proxies are removed, so the only signal geometry left is the static furniture.

![The browser reference frame at the corner](/img/conv/live-browser-first-frame.jpg)

*The browser three.js reference frame from the quickstart (`docs-vitepress/assets/guide/first_frame.jpg`). Four yellow signal
housings are visible at the intersection; the lenses are too small to read at this resolution. This is the client whose
lamps actually change state: its `SignalController` rewrites the lens instance scales four times a second.*

![A corner in the live Omniverse client](/img/conv/live-om-showcase4.jpg)

*The Omniverse capture `out/showcase/rgb_4.png` from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 4).
One mast arm holds two yellow heads; no lens reads as lit. The signal state is not in this image at all: the frame's
signal bytes were decoded and discarded, and the recorded spheres were removed with the `/Sim` reference. The heads
are the static export geometry.*

## What is lost, approximated or not converted

| source fact | recorded USD export | live Omniverse | Unreal 5 |
|---|---|---|---|
| head/post geometry, two heads per mast, aim | built from `furn` records | built, static | built into the city levels, static |
| per-head lens that is lit | not represented | not represented; lens diffuse only | not represented |
| phase per junction axis | 44 spheres, colour + `state` time samples | decoded, no prim | byte skipped |
| pedestrian WALK / hand / countdown | housing only; faces not exported | same | same |
| per-approach timing, adaptive control, failures | absent (the model has none) | absent | absent |
| time left in phase | recorded in the NPZ (`sig_ns_left`, `sig_ew_left`) but not written to USD | present in the API, not in the stage | present in the API, not in the renderer |

Two approximations deserve to be stated plainly. First, the recorded export's 44 spheres are **not** 44 signal heads:
they are 22 junctions × 2 axes, placed at the junction, while the exported hardware has two heads per mast and one mast
per second approach. Second, the amber phase is called `yellow` by the API and `amber` by the USD exporter; the mapping
is explicit in code and is the only naming difference between the API and the stage
(`sim_to_usd.py:102-104`).

::: warning Unverified
The live client's behaviour above is established from code: no signal pool is constructed, and the recorded `/Sim`
subtree is cleared before the pools run. The exact appearance of the exported lens tint under Kit's RTX renderer (a
diffuse tinted sphere with no emissive input, read as dark glass) is inferred from the material definition; there is no
Kit capture at a signal head in the repository. The claim "unlit" means "no emissive input and no runtime write", not a
measured pixel value.
:::

## Why the split is defensible

The dataset the project produces needs the **phase**, not a photograph of a lens. A semantic label for a signal head is
`traffic_signal` whether the lamp is red or green, and a perception model that needs the lamp state can be trained from
the protocol's byte with a known timestamp, which is more precise than a lit pixel. Freezing the lamp into the export
would bake one arbitrary moment of a 40 s cycle into geometry, and a renderer with its own clock would immediately
disagree with the core.

The cost is visible in a replay. A take watched through the recorded `sim.usda` shows the cycle (the spheres animate);
the same take watched through the live client does not. The parity plan closes this with a signal pool that would drive
the exported lens materials from the decoded bytes (`docs-vitepress/specs/omniverse-ue5-parity.md:331-345`, pre-M2 document), but that pool does
not exist in this tree. Until it does, the honest description of the live Omniverse image is: correct hardware, no
state.

![The hardware record and the two conversions](/diagrams/conv-signals-heads.svg)

*Notice that the source is one 20-byte record per mast, but the two consumers produce different objects: a detailed
mast/arm/head assembly that never changes, and a junction-centred sphere that changes every tick. The four client cards
at the bottom are the whole story of the runtime cycle: only the browser animates a lens, and only the recorded export
preserves the state.*

The phase itself is cheap to carry: one byte per junction, padded to four, in the same frame block as the vehicles and
walkers. That is why the protocol contains no "signal head" message and why a renderer cannot invent a different cycle
without disagreeing with the core. The conversion's job is narrower than it first appears: build the hardware once,
and let the byte be the only truth about the light.
