---
title: Traffic
kind: feature
---

# Traffic

Traffic is the cars, vans, trucks and buses that the core drives through the lane graph (`sim/sim/traffic.js`), plus the
parked cars stored in each loaded tile. The core spawns and removes the moving ones around the spectator to keep a target
count (default 620), you add your own with `world.spawn_actor("vehicle.*")`, and the renderer draws every vehicle from a
52-byte row in `render.state`.

```mermaid
flowchart LR
  S["your script<br/>set_ambient_traffic()<br/>spawn_actor(), set_autopilot()"] --> T["sim/sim/traffic.js<br/>Traffic.update(dt)"]
  T --> R["core/tracks/recorder.mjs<br/>wheel spin, steer, brake, lamps<br/>from each car's motion"]
  R -->|"render.state<br/>52-byte vehicle rows"| K["Omniverse renderer<br/>vehicle pools"]
  K --> P["RGB, depth, labels"]
  T -->|"get_ambient_traffic()<br/>get_obstacle_ahead()"| S
```

![A spawned taxi on autopilot](/img/feat/traffic-taxi-autopilot.jpg)

*`out/showcase/rgb_5.png`, Omniverse showcase run of 2026-12-05 (60 ambient vehicles and 120 walkers, view 5, frame
94). The camera is 9 m behind a spawned `vehicle.taxi2` on autopilot, with a parked car at the left kerb. This run set
60 vehicles instead of the default 620.*

## One step of the traffic model

On each tick `Traffic.update(dt)` runs these steps:

1. If fewer ambient cars exist than the target, try up to 8 spawns (each picks up to 14 random edges).
2. For each car, find the leader on its lane, compute the speed from the IDM following model, stop at a red signal's
   stop bar, and yield to walkers whose path crosses the car's swept path.
3. Move the car along its edge. At the end of the edge pick the next one: the planned turn from `route`, or a random turn
   weighted by the road's turn weights.
4. Remove ambient cars farther than 950 m from the spectator, and stranded (`dead`) ones farther than 260 m.

After `update`, a separate module, `core/tracks/recorder.mjs`, turns each car's motion into a row: position, quaternion,
speed, wheel spin, steer, lamp mask, kind index.

API-spawned cars are not counted against the target and are never removed by it.

## Spawn and despawn rules

```mermaid
flowchart LR
  A["spectator"] --> B["240 m<br/>ambient spawns begin"]
  B --> C["260 m<br/>stranded cars removed"]
  C --> D["720 m<br/>ambient spawns end"]
  D --> E["950 m<br/>every ambient car removed"]
  F["each capture camera"] --> G["300 m<br/>vehicles sent to the renderer<br/>parked cars to 350 m"]
```

| Rule | Value | Where |
|---|---|---|
| Target count | 620 vehicles, 520 walkers | `CAR_TARGET`, `PED_TARGET` |
| Spawn annulus | 240 to 720 m from the spectator | `SPAWN_R0`, `SPAWN_R1` |
| Initial fill | first 20 s of simulated time, while under 75 % of the target: from 25 m, biased toward the camera | `traffic.js` |
| Refill after a jump | a spectator move over 150 m opens 20 s with the target × 1.3 and spawns from 40 m | `TP34` |
| Despawn | ambient cars at 950 m, stranded cars at 260 m | `DESPAWN_R`, `DEAD_DESPAWN` |
| 125th Street | 30 % of spawn attempts choose a 125th Street edge | `C125_SPAWN` |
| Moving storage slots | 1,012 across the 23 kinds (8 to 150 per kind) | `cap` in `sim/sim/fleet24.js` |
| Actors sent to the renderer | within 300 m of each capture camera (parked cars 50 m farther) | `VALDRADA_RENDER_RADIUS` |

`world.set_ambient_traffic(vehicles=..., walkers=...)` sets the targets. `None` keeps a count, `0` empties the streets.
Lowering the target removes the surplus ambient cars at once. Raising it past the free storage slots adds no cars.
`world.get_ambient_traffic()` returns `{vehicles, walkers, vehicles_now, walkers_now}`; `vehicles_now` counts ambient
cars only.

Parked cars are records in each loaded tile (kerb slots and lots), 320 storage slots per kind. They are chosen from a
weighted bag by kind, never move and are not part of the 620; a tile that has not loaded has none. A stopped moving car
differs from a parked one: it has a lane, a speed and an autopilot, and it moves on when the light changes or the road clears.

## Vehicle blueprints

Each kind in the loaded fleet is a blueprint `vehicle.<kind>` with tags `vehicle` and a class, and the attributes
`class`, `width`, `height`, `length`, `color`, `role_name` and `capacity` (that kind's storage slots). The class comes
from the kind's name (`vehClass` in `sim/api/bridge.js`): `bus` for `bus` and `minibus`, `truck` for names containing
`van`, `truck`, `ambulance` or `sprinter`, and `car` for every other kind, including the MTA buses.

| Group | Kinds |
|---|---|
| Cabs and cars | `taxi2` (the current yellow cab), `taxi` (older Crown Victoria, only when you spawn it), `lincoln`, `suv`, `charger`, `mercedes`, `mini`, `taxinv200` |
| Vans and trucks | `van`, `boxtruck`, `stepvan`, `cargovan`, `boxtruck26`, `minibus` |
| Emergency | `police`, `nypd`, `ambulance`, `firetruck` |
| MTA buses | `mtaxd60`, `mtalfsa`, `mtalfsal`, `mtaxd40`, `mtalfs` |

The 10 other kinds in `KIND24` in `sim/sim/fleet24.js` (`impala`, `model3`, `auditt`, `mustang`, `uspsllv`, `uspsngdv`,
`dsny`, `schoolbus`, `foodtruck`, `icecream`) are left out of the loaded fleet (`VH36_OUT`): no blueprint, no spawns.

`taxi` and the MTA buses have weight 0 in the ambient spawn bag. Buses are spawned by the route rule instead: `M60` on
`mtalfsa` or `mtaxd60`, `M101` on `mtalfsal`, `mtaxd40` or `mtalfs`, `M125` on `mtalfsal`, `mtaxd60` or `mtalfs`, and
`M100` on `mtaxd40` or `mtalfs` (`BUS_ROUTES` in `traffic.js`). A route bus stays straight on 125th Street.

## Control from Python

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

lib = world.get_blueprint_library()
spawn = world.get_map().get_spawn_points(radius=90)[0]
taxi = world.spawn_actor(lib.find("vehicle.taxi2"), spawn)
taxi.set_autopilot(True, route=["straight", "left"])

for _ in range(200):
    world.tick()
print(taxi.get_transform(), taxi.get_speed())
```

| Call | What it does |
|---|---|
| `set_autopilot(True)` | places the car on the nearest lane within 12 m (else the error `off_road`) and lets the traffic model drive it |
| `set_autopilot(True, route=[...])` | at each junction takes the next named turn (`straight`, `left`, `right`) if the junction offers it; otherwise goes straight on and keeps the turn for the next junction; when the list is empty it picks by turn weights |
| `set_autopilot(False)` | the car stops being driven and stays at its pose as a manual actor |
| `apply_control(VehicleControl(throttle, steer, brake, hand_brake, reverse))` | throttle and brake in [0, 1], steer in [−1, 1] (full steer is 35° at the wheels) |
| `role_name="hero"` or `physics="arcade"` at spawn | the car uses arcade dynamics and collides with kerbs, buildings, street furniture and cars |
| `get_obstacle_ahead(max_distance, width)` | the nearest vehicle or walker in a corridor `width` wide ahead of the bumper, ambient or API: `{distance, kind, actor_id, speed}` or `None` |

A vehicle you spawn stays still until you call `set_autopilot(True)` or `apply_control`.

![Traffic across the intersection](/img/feat/traffic-intersection.jpg)

*`out/showcase/rgb_4.png`, view 4, frame 42 of the same run: a white box truck, yellow cabs and a dark SUV on the far
approaches. With 60 ambient vehicles the traffic is sparse, and the signal holds the near approach.*

## Following, yielding, lamps

| Behaviour | Rule |
|---|---|
| Following | IDM: comfortable acceleration 1.9 m/s², braking 2.6 m/s², time headway 1.15 s, minimum gap 2.2 m (`IDM` in `traffic.js`) |
| Signals | a car stops at the stop bar of a signal that is not green ([Traffic signals](/features/traffic-signals)) |
| Walkers | a car yields to a walker in or about to enter the corridor its body sweeps along its path |
| Double-parked vehicles | at spawn, `van`, `cargovan`, `stepvan` and `boxtruck26` (`DPK` in `traffic.js`) go into the kerb lane with probability 0.06; on 125th Street (`DP125`) `van`, `boxtruck`, `cargovan`, `stepvan` and `boxtruck26` do so with probability 0.2 to 0.35 by kind; a third of that where the kerb lane is a red bus lane. The spawn point is at least 18 m from either end of the edge, and the vehicle stands 25 to 60 s. A car behind it changes lane from 60 m back when the next lane has room |
| Lamp mask in each row | head and tail lamps when the night factor is above 0.35; brake lamp when the car decelerates faster than 1.4 m/s² or is nearly stopped; blinker for 1.2 s after the front wheels pass 0.12 rad of steer; siren on 18 % of `police`, `nypd`, `ambulance` and `firetruck` cars |
| Wheels | spin follows distance travelled; the front pair steers |
| Articulated bus | the simulation tows the rear body about its pivot; the row carries a `bend` value |

`core/tracks/recorder.mjs` derives spin, steer, brake and lamps from the car's frame-to-frame motion (`vstate`), the same
way for ambient and API cars.

## What the Omniverse renderer draws

| | Omniverse |
|---|---|
| Bodies | the USD prototype of the kind; a kind without a prototype is a box of the size in `render.hello` |
| Paint | the colour in the add record becomes the body's `displayColor`; livery kinds are painted white |
| Glass | opaque, dark and glossy; the glass over a lamp lens is cut out so the lamp shows |
| Wheels and steering | yes, written each tick |
| Lamps | follow the lamp mask; a change shows on the next capture, by day and by night (0 ticks of lag on 3 police cars, no static lens in 36 day and night car cycles, development session) |
| Articulated bend | not drawn |
| Trains | boxes 15.5 × 2.6 × 3.6 m (no model exported), class 0, no label row |
| Vehicle class in labels | from the kind name, see Vehicle blueprints |

The headless core serves the traffic model and every API call above with no pixels.

## Debugging

| Symptom | Cause |
|---|---|
| `set_autopilot(True)` raises `off_road` | no drivable lane within 12 m, or the heading opposes a one-way edge: move the car to a spawn point |
| A spawned car does not move | it is manual until `set_autopilot(True)` or `apply_control` |
| `pool_full` | the storage slots of that kind (8 to 150) are used: choose another kind or lower the target |
| `no_traffic` | the traffic simulation is not running in this session |
| `vehicles_now` below the target | the ring is still filling; after a spectator jump over 150 m it takes up to 20 s |
| Cars vanish in a recording | they crossed 950 m (or 260 m if stranded), or left the 300 m render radius |
| Lamps change late or never by day on Omniverse | the renderer runs DLSS-family anti-aliasing (`--aa dlss`), which smears a lamp change over many frames; the default `--aa fxaa` and `--aa off` show it on the next capture |

## Defaults

The defaults are in the tables above: 620 ambient vehicles and 520 walkers, spawn 240 to 720 m, despawn 950 m (stranded 260 m), 1,012 moving storage slots over 23 kinds, render radius 300 m, head and tail lamps when the night factor is above 0.35.

No command-line flag sets the ambient count. `tools/core/serve.mjs` passes `pedtarget=520` to the walker model, the
vehicle default is `CAR_TARGET` in `traffic.js`, and a script changes either through `set_ambient_traffic`.

## Related

- [Spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle): the first autopilot script.
- [Record a dataset](/how-to/record-a-dataset): keeping traffic in a take.
- [Actors](/reference/python-api/actors): `Vehicle` and blueprint signatures; [Actor tracks](/reference/actor-tracks): the 52-byte row.
- [Actors](/explanation/actors) and [Tick and time](/explanation/tick-and-time).
- [Traffic signals](/features/traffic-signals) and [Pedestrians](/features/pedestrians).
