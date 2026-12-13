---
title: Traffic signals
kind: feature
---

# Traffic signals

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

Traffic signals are the city's signalized junctions and the 40-second phase clock every one of them shares. The core
computes the phase from `traffic.time`, hands each renderer one state byte per signalized junction and answers a
heading-based query for scripts. Signal heads themselves are static tile geometry: the animation of their lenses is a
renderer feature, and only the browser currently lights them.

![Signal heads on a mast arm](/img/feat/traffic-signals-heads.jpg)

*A 3× crop of `out/showcase/rgb_4.png` (Omniverse showcase run 2026-12-05, view 4, frame 42). Two yellow signal heads
hang from one mast arm. They are seen nearly side-on, so the visors are visible but no lens face is resolved; in this
live Omniverse client no lens is driven at all. Look at the hardware the tile export carries, not for a red or green
light.*

## General features

**One clock for the city.** Every signalized junction runs the same 40 s cycle, with no per-junction offset. The clock
starts at 0 with the north–south axis green.

| Phase | North–south | East–west |
|---|---|---|
| 0–15 s | green | red |
| 15–18 s | amber | red |
| 18–20 s | red (all-red) | red (all-red) |
| 20–35 s | red | green |
| 35–38 s | red | amber |
| 38–40 s | red (all-red) | red (all-red) |

**The API query.** `world.get_traffic_light_state(heading)` returns a `TrafficLightState` with `state`
(`green`, `yellow` or `red`), `time_left` (seconds to the next edge of that axis), `cycle` (40.0) and `axis`
(`north_south` or `east_west`). `heading` is the yaw of travel in degrees, counter-clockwise from east, the same
convention as every other rotation in the API: yaw 0 selects the east–west phase and yaw 90 the north–south phase. The
axis is chosen from the heading by `|cos yaw| > |sin yaw|`.

**Time left.** Outside an all-red interval, `time_left` counts to the next phase edge (green to amber, amber to red).
During the 2 s all-red it counts to the next green of that axis, which is why a north–south query at 19 s reports about
21 s left rather than 1 s.

**Junctions.** `map.get_junctions(center=None, radius=120)` returns nodes with at least three arms, each with
`signalized`, `location` and the arms' road id, heading, lane count, one-way flag and road class. At W 120th St and
Amsterdam Ave, a 300 m query returns 19 junctions, 12 of them signalized.

**Signal heads.** The tile export contains the masts and heads as static geometry. In the browser's tile assembly a mast owns two aimed
heads and each head owns its red, amber and green lens; pedestrian heads show HAND and WALK. The browser's signal
controller drives one lens instance per head every 0.25 s, choosing the axis from the direction the heads face, and sets the pedestrian head
from the same phase.

**Cars and walkers.** Moving cars stop at the stop bar when their axis is not green, and walkers wait at the kerb for
the WALK (see [Pedestrians](/features/pedestrians)). The signal byte in `render.state` is the same value the simulation
uses; a renderer never re-simulates the cycle.

**The state byte.** Each signalized junction contributes one byte per tick: bits 0–1 are the north–south phase, bits
2–3 the east–west phase, and the values are 0 red, 1 amber, 2 green. The API does not expose the byte; it is the wire
form the renderers read.

### The cycle in one plot

![The 40 s signal cycle measured from the core](/img/feat/traffic-signals-timeline.png)

*A Python API probe against `tools/core/serve.mjs`: `world.get_traffic_light_state()` sampled every 0.5 s over 420 ticks
of 0.1 s (seed 1, W 120th St and Amsterdam Ave). The top row is a northbound query (yaw 90°), the bottom an eastbound one (yaw 0°). Look at the
handover: 15 s green, 3 s amber, 2 s all-red, then the other axis. Both rows come from the same clock, so they are
complementary apart from the two shared all-red intervals.*

### Read the state from a script

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()

for heading in (0.0, 90.0):          # yaw: 0 = eastbound, 90 = northbound
    light = world.get_traffic_light_state(heading)
    print(heading, light.axis, light.state, light.time_left, light.cycle)
```

A northbound car is the interesting case because yaw 90 is not the compass bearing a user might assume. Passing 0 for
"north" asks for the east–west phase and will look inverted.

### The byte behind the heads

![From the core clock to three renderers](/diagrams/feat-traffic-signals-byte.svg)

*One state byte per signalized junction reaches `render.state`. The browser drives lens instances from it; Unreal reads
the bytes only to skip the signal actors; Omniverse decodes them into `signal_states()` but drives no prim.
The bottom band lists the API query and its heading convention.*

### How each backend draws signals

| Backend | Signal geometry | Lens state | Pedestrian heads |
|---|---|---|---|
| Browser (three.js) | masts and heads from the tile | live: one R/A/G lens instance per head, 0.25 s update | live HAND / WALK from the same phase |
| Unreal 5 | masts and heads from the streamed tile | static: bytes are skipped, no lens is lit | static |
| Omniverse (live) | heads exist in the tile export | none: bytes decoded, no prim driven; the live host removes the recorded take | none |
| Headless core | none drawn | computes the byte and the API answer | computes WALK time for walkers |

The recorded Omniverse take is the exception that proves the gap: `/Sim` referenced 44 signal proxies (spheres) with 1,200 frames
of time samples. The live host removes that reference when it opens the stage, so a live session shows the exported
housings and no animated lens.

## Other ways to reach signals

There is no CLI flag and no environment variable for signals, and no setter: the cycle is a property of the simulation
clock. A script reads it through the API query above, through `map.get_junctions` for geometry and the `signalized`
flag, or through the wire byte if it is writing a renderer. Pedestrian timing is the same clock, exposed only inside the
walker model as `walkTimeLeft`.

```python
import spatialtwin

world = spatialtwin.Client("127.0.0.1", 2000).get_world()
here = world.get_map().geolocation_to_location(40.80955, -73.95905)
for junction in world.get_map().get_junctions(center=here, radius=120):
    if junction.signalized:
        print(junction.id, junction.location, len(junction.arms))
```

## Debugging

- A state that looks inverted is almost always the heading convention. `heading` is yaw counter-clockwise from east, not
  a compass bearing; use 0 for east–west and 90 for north–south.
- `time_left` of about 20 s during a red is the all-red rule counting to the next green, not a stalled clock.
- Every junction changing at once is by design; there are no offsets, so a script cannot stagger them.
- A junction with visible hardware but `signalized: false` is either a minor node omitted from the junction list or a
  node with fewer than three arms. Use the nearby junction record, not the mesh.
- No lit lens in Unreal or Omniverse is a known shared gap, not a bad capture. Read the state from the API when the
  pixels must agree with the simulation.
- `get_junctions` returning nothing means no road graph is loaded at that centre; move the spectator and wait for the
  ring.
- A walker waiting at an empty-looking crossing may be respecting a WALK that has already ended; check the axis query
  for the crossing's direction.

## Limits and availability

| Backend | Shows the live cycle | Notes |
|---|---|---|
| Browser (three.js) | yes | vehicle and pedestrian heads both driven |
| Unreal 5 | no | housings drawn with exported materials; bytes skipped |
| Omniverse (live) | no | byte decoded, `signal_states()` available, no prim driven |
| Headless core | n/a | query and byte only |

**Not served yet.** There is no per-junction offset, no signal-state setter and no way to query a signal head's world pose
through the Python API. The cycle is global and deterministic from the traffic
clock. Omniverse's recorded take has 44 signal proxies, but a live frame has no lens state; closing that gap is part of
the renderer's M6 options, not a protocol change.

::: warning Renderer pixels are not the signal truth
A dataset that needs the signal state should record the API answer or the state byte, not infer it from a lens. In two
of the three renderers the lens does not change, and in all three a lens can be occluded, side-on or smaller than a
pixel.
:::

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| cycle | `40` s | every signalized junction |
| green per axis | `15` s | north–south first, then east–west |
| amber per axis | `3` s | API calls it `yellow` |
| all-red | `2` s | before each axis turns green |
| clock origin | `0` | north–south green |
| browser lens update | `0.25` s | SignalController accumulator |
| `get_junctions` radius | `120` m | only loaded road graph |
| state byte | bits 0–1 NS, 2–3 EW | 0 red, 1 amber, 2 green |
| recorded take | `44` signal proxies, `1,200` frames | removed by the live host |

## Related

- [Spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle) for a script that waits at these lights.
- [Map](/reference/python-api/map) for the `TrafficLightState` and `Junction` fields.
- [Wire protocol](/reference/wire-protocol) and [Actor tracks](/reference/actor-tracks) for the state byte's place in
  the frame block.
- [Actors](/explanation/actors) and [Tick and time](/explanation/tick-and-time) for why the cycle is a function of the
  clock rather than hidden state.
- [Traffic](/features/traffic) for the cars that obey the phase, and [Pedestrians](/features/pedestrians) for the
  walkers that wait for WALK.
