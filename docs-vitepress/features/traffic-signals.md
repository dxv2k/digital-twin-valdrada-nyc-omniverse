---
title: Traffic signals
kind: feature
---

# Traffic signals

Every signalised junction in the core runs the same 40-second cycle, computed by `signalState(t, servesEW)` in
`sim/sim/signals.js` from the simulation time `traffic.time`. The cars and the walkers read it, `world.get_traffic_light_state(heading)`
returns it to your script, and each tick the core sends it to the renderer as one byte per junction. The renderer
draws the signal heads as static geometry and does not light them.

```mermaid
flowchart LR
  T["traffic.time"] --> F["signalState(t, servesEW)<br/>sim/sim/signals.js"]
  F --> CAR["cars: stateFor()<br/>sim/sim/traffic.js"]
  F --> PED["walkers: walkTimeLeft()<br/>sim/sim/peds.js, bridge.js"]
  F --> API["world.get_traffic_light_state(heading)<br/>sim/api/bridge.js"]
  F --> BYTE["one byte per junction<br/>core/api/render.mjs"]
  BYTE -->|"render.state frame block"| REN["Omniverse renderer<br/>decodes the byte, lights no head"]
```

![Signal heads on a mast arm](/img/feat/traffic-signals-heads.jpg)

*A 3× crop of `out/showcase/rgb_4.png` (Omniverse showcase run of 2026-12-05). Two signal heads hang from one mast arm,
seen nearly side-on. The heads come from the USD export as geometry; no lens changes colour.*

## The cycle

The clock starts at 0 with the north–south axis green. There is no per-junction offset and no setter.

| Time in cycle (s) | North–south | East–west |
|---|---|---|
| 0–15 | green | red |
| 15–18 | amber | red |
| 18–20 | red | red |
| 20–35 | red | green |
| 35–38 | red | amber |
| 38–40 | red | red |

The axis of a car is east–west when it travels mostly along x: `|dirx| > |dirz|` in `stateFor(nodeKey, dirx, dirz)`.
A node that is not signalised always returns green.

![The 40 s signal cycle measured from the core](/img/feat/traffic-signals-timeline.png)

*A Python API probe against `tools/core/serve.mjs`: `world.get_traffic_light_state()` sampled every 0.5 s over 420 ticks
of 0.1 s (seed 1, W 120th St and Amsterdam Ave). Top row: northbound query (yaw 90°). Bottom row: eastbound query
(yaw 0°).*

## Who reads the phase

| Reader | What it does with the phase | File |
|---|---|---|
| a car | at a signalised node the car treats red as a standing leader at the stop bar, and amber as one when it can still brake before the bar; green straight or right goes, a left turn still yields to oncoming cars | `sim/sim/traffic.js` (`stateFor`) |
| an ambient walker | at a corner within 15 m of a signalised node it waits while `walkTimeLeft` is 0 and crosses only when `walkTimeLeft + 5 s` covers the crossing | `sim/sim/peds.js` |
| an API walker on a route | the same rule for a leg over a carriageway, with a signalised junction within 14 m | `sim/api/bridge.js` |
| your script | `world.get_traffic_light_state(heading)` | `sim/api/bridge.js` (`lightState`) |
| a renderer | the byte in each frame block | `core/api/render.mjs` |

`walkTimeLeft(t, servesEW)` is the seconds of green left on the axis, and 0 when the axis is not green.

## Query from a script

`world.get_traffic_light_state(heading)` returns a `TrafficLightState`.

| Field | Value |
|---|---|
| `state` | `green`, `yellow` (amber) or `red` |
| `time_left` | seconds until the next change of that axis, rounded to 0.01 s |
| `cycle` | 40.0 |
| `axis` | `north_south` or `east_west` |

`heading` is the yaw of travel in degrees, counter-clockwise from east, like every rotation in the API. Yaw 0 selects the
east–west phase and yaw 90 the north–south phase; a compass bearing of 0 for north selects east–west and looks
inverted. The core converts the yaw with `yawToH` and picks the east–west phase when `|sin h| > |cos h|`, which is
`|cos yaw| > |sin yaw|`.

`time_left` is the time to the next change of that axis. North–south changes at 15, 18 and 40 s, east–west at 20, 35
and 38 s (and again at 20 s of the next cycle). A red axis counts to its next green, so a north–south query at 19 s
returns 21 s, not 1 s.

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()

for heading in (0.0, 90.0):          # yaw: 0 = eastbound, 90 = northbound
    light = world.get_traffic_light_state(heading)
    print(heading, light.axis, light.state, light.time_left, light.cycle)
```

## Junctions

`map.get_junctions(center=None, radius=120)` returns each node with at least three arms: `id`, `location`,
`signalized`, street `names` and the `arms` (road id, heading, lane count, one-way flag, road class, road name). The
road graph is the one the core has loaded around the spectator, so a call far from it returns nothing; move the
spectator and wait for the tiles.

```python
import spatialtwin

world = spatialtwin.Client("127.0.0.1", 2000).get_world()
here = world.get_map().geolocation_to_location(40.80955, -73.95905)
for junction in world.get_map().get_junctions(center=here, radius=120):
    if junction.signalized:
        print(junction.id, junction.location, len(junction.arms))
```

## The byte sent to the renderer

```mermaid
sequenceDiagram
  participant C as core (render.mjs)
  participant R as renderer (actors.py)
  C->>R: render.state header with signals [{id, key, x, z}] (only when the list changes)
  C->>R: frame block: S bytes, one per listed junction, padded to 4
  R->>R: decode_signal(byte) gives the north-south and east-west phase
```

1. Every 30 steps, or when a camera has moved 25 m, the core lists the signalised junctions within 350 m of each camera
   (`RADIUS` 300 m plus 50 m).
2. Each tick it computes the north–south and east–west phase once and writes the same byte for every listed junction.
3. The byte is `ns | (ew << 2)`: bits 0–1 the north–south phase, bits 2–3 the east–west phase, with 0 red, 1 amber, 2
   green. Layout details: [Actor tracks](/reference/actor-tracks).

Because the byte is the same for all junctions, a renderer that lights heads needs only the list for positions.
`ActorTable.signal_states()` in `tools/usd/omniverse/valdrada_omni/actors.py` decodes the bytes together with the list,
but only `check_against_core.py` calls it: no code on the renderer side writes a signal head, so the heads stay unlit. A
dataset that needs the signal state must record the API answer or the byte. The same applies to pedestrian heads: the
renderer shows no HAND or WALK.

## Limits

| Item | Value |
|---|---|
| cycle | 40 s, global, set only by `traffic.time` |
| green per axis | 15 s |
| amber per axis | 3 s (`yellow` in the API) |
| all-red | 2 s before each green |
| per-junction offset, setter, head pose query | none |
| junction query radius default | 120 m, loaded road graph only |

## Troubleshooting

| Symptom | Cause |
|---|---|
| the state looks inverted | `heading` is yaw counter-clockwise from east: use 0 for east–west, 90 for north–south |
| `time_left` is about 20 s during a red | a red axis counts to its next green |
| every junction changes at once | there is no offset |
| a mast has no junction record | `get_junctions` lists only nodes with three or more arms, so a mast on a smaller node has no record |
| `get_junctions` returns nothing | no road graph is loaded around that centre |
| a walker waits at an empty crossing | the WALK for that axis has ended; query the crossing's direction |

## Related

- [Spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle): a script that waits at these lights.
- [Map](/reference/python-api/map): `TrafficLightState` and `Junction` fields.
- [Wire protocol](/reference/wire-protocol) and [Actor tracks](/reference/actor-tracks): the byte in the frame block.
- [Actors](/explanation/actors) and [Tick and time](/explanation/tick-and-time): the simulation clock.
- [Traffic](/features/traffic): the cars that obey the phase.
- [Pedestrians](/features/pedestrians): the walkers that wait for WALK.
