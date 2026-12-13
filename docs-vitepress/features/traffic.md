---
title: Traffic
kind: feature
---

# Traffic

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

Traffic is the city's ambient vehicle population: hundreds of cars, taxis, vans, trucks and buses that the core spawns
around the spectator, drives through the lane graph, stops at signals and retires behind the camera, plus the parked
cars that come with each loaded tile. It lives in the core's traffic model (`sim/sim/traffic.js`, imported by the
headless core so every renderer sees the same vehicles), is configured through `world.set_ambient_traffic` and the
vehicle blueprint library, and is drawn by each backend from the same 52-byte vehicle rows.

![A spawned taxi on autopilot](/img/feat/traffic-taxi-autopilot.jpg)

*`out/showcase/rgb_5.png`, the Omniverse showcase run of 2026-12-05 (60 ambient vehicles and 120 walkers, view 5,
frame 94). The camera is 9 m behind a spawned `vehicle.taxi2` that has been driving on autopilot. Look at the taxi's lane
position, the parked car at the left kerb and the sparse oncoming traffic: this run deliberately set 60 vehicles, not the
620-vehicle default.*

## General features

**Vehicle blueprints.** Every kind in the loaded fleet is a blueprint `vehicle.<kind>` with tags `vehicle` and a class
(`car`, `truck` or `bus`) and attributes `class`, `width`, `height`, `length`, `color`, `role_name` and `capacity`.
There are 23 kinds in the default fleet:

| Group | Blueprints |
|---|---|
| Cabs and cars | `taxi2` (the common yellow cab), `taxi` (the retired Crown Victoria, API-only), `lincoln`, `suv`, `charger`, `mercedes`, `mini`, `taxinv200` |
| Vans and trucks | `van`, `boxtruck`, `stepvan`, `cargovan`, `boxtruck26`, `minibus` |
| Emergency and service | `police`, `nypd`, `ambulance`, `firetruck` |
| MTA buses | `mtaxd60`, `mtalfsa`, `mtalfsal`, `mtaxd40`, `mtalfs` |

`taxi2` is the Camry-sized cab with the TLC livery and roof light. `taxi` is retained as a blueprint but has zero weight
in the moving and parked bags, so it appears only when a script spawns it. The MTA buses have zero moving weight too:
they are spawned by the 125th Street route rule (M60 SBS on the articulated XD60 or LFS, M101/M125/M100 locals on the XD40 and LFS), not by the general traffic bag.

**Autopilot.** `Vehicle.set_autopilot(True)` hands a vehicle to the simulation. It snaps to the nearest lane within
12 m; farther away it raises `off_road`. `set_autopilot(False)` returns it to manual control at its current pose.
A vehicle spawned but not put on autopilot stays manual and stationary until `apply_control` drives it.

**Route plans.** `set_autopilot(True, route=["straight", "left", "right"])` makes the car take each named turn at the
next junction that offers it. A turn that is not offered is skipped with a straight-on, and the plan waits for a
junction that has it; when the plan is exhausted the car chooses by the road's own turn weights.

**Manual control.** `Vehicle.apply_control(VehicleControl(throttle, steer, brake, hand_brake, reverse))` sets throttle
and brake in [0, 1] and steering in [−1, 1], positive to the right, up to 35° at the wheels. A vehicle with
`role_name="hero"` (or `physics="arcade"`) uses the play mode's dynamics: steering lock falls with speed, tyre grip caps
the yaw rate, and kerbs, buildings, street furniture, parked and moving cars and pedestrians stop it.

**Ambient population.** `world.set_ambient_traffic(vehicles=..., walkers=...)` sets the target counts around the
spectator. The defaults are 620 vehicles and 520 walkers. `None` leaves a count unchanged; `0` empties the streets for a
controlled scenario. API-spawned actors are never counted in the target and are never removed by it.
`get_ambient_traffic()` returns `{vehicles, walkers, vehicles_now, walkers_now}`.

**Spawn and despawn ring.** Ambient cars spawn between 240 m and 720 m from the spectator, out of frame when a recording
guard is on. For the first 20 s, while the population is under 75 % of target, cars may start as close as 25 m and the
population may run up to 30 % over target while the leftovers drive out. A car is retired at 950 m; a dead car at 260 m.
On 125th Street, 30 % of spawns pick a 125th Street edge, which is why the corridor fills faster than a side street.

**Parked cars.** Parked vehicles are records in each loaded tile: kerbside slots and parking lots. They are drawn from a
weighted parked bag, have 320 storage slots per kind, never move and are not part of the 620. A tile that has not
streamed in has no parked cars, so a spawn-point or map query at the edge of the ring can look emptier than the same
street in a settled view.

**Car following and yielding.** Moving cars use an IDM following model (1.9 m/s² comfortable acceleration, 2.6 m/s²
braking, 1.15 s headway, 2.2 m minimum gap), stop at the signal stop bar, yield to walkers on a crossing, pull out
around a double-parked vehicle, and let route buses keep the kerb lane on 125th Street. `get_obstacle_ahead(max_distance,
width)` returns the nearest road user in a corridor ahead of the bumper, API or ambient.

**Lamps, wheels and steering.** Every vehicle row carries a lamp mask: head and tail lamps at night (when the sky's night
factor is over 0.35), brake lamps when decelerating hard or nearly stopped, left/right blinkers when steering beyond
0.12 rad, and a siren bit for police, NYPD, ambulance and firetruck kinds. Wheels spin with distance travelled and the
front pair steers; an articulated bus's rear body is towed about its turntable in the simulation.

### Autopilot and routes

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

![Traffic across the intersection](/img/feat/traffic-intersection.jpg)

*`out/showcase/rgb_4.png`, showcase run 2026-12-05, view 4 ("Across the intersection", frame 42). Look at the white box
truck, the yellow cabs and the dark SUV on the far approaches, and the empty crossing in the foreground: ambient traffic
is sparse in this 60-vehicle run, and the signal phase happens to be holding the near approach.*

### Density and the spawn ring

The target is a population, not a per-street density. The traffic model maintains it by spawning into the annulus and
retiring behind the camera, so a long drive keeps roughly the same number of cars around the lens while individual
streets empty and refill. Measured on the headless core at W 120th St and Amsterdam Ave after 42 s of 0.1 s ticks:
621 ambient vehicles and 522 walkers against the 620/520 targets. Raising the target past the sum of the per-kind pools does
not create more cars (the 23 loaded kinds hold 1,012 moving slots); lowering it removes non-API cars immediately.

![The ambient spawn and despawn rings](/diagrams/feat-traffic-ambient.svg)

*The traffic model's spatial rules. The blue disc is the 300 m render radius; ambient cars are born in the green annulus
(240–720 m) and retired at the red dashed ring (950 m). Parked cars are tile records, not spawns. The first 20 s after a
start or a teleport may fill from 25 m.*

### Parked versus moving

A parked car and a stopped moving car look alike but behave differently. Parked records are static: they have no lane
position, no speed, no autopilot and no despawn. A moving car can be stopped at a red light, behind a double-parked van
or at a bus stop and will move again. `Vehicle.set_autopilot(False)` turns a moving car into a stationary manual one at
its current pose, but it is still an actor: it remains until destroyed, and it is not part of the parked population.

The two also differ by backend. The browser paints per actor from its own palette, Omniverse takes the add record's colour, and
Unreal draws each kind's baked paint, so two `suv` vehicles of the same kind look the same there. All three animate
lamps from the lamp mask. In Omniverse a lamp change reaches the image on the next capture, by day and by night (0 ticks of lag on 3 police cars; no static lens in 36 day/night car-cycles, dev session).

![The browser client's traffic at W 120th and Amsterdam](/img/feat/traffic-browser-120th.jpg)

*`docs-vitepress/assets/guide/first_frame.jpg`, the original browser client's first frame at W 120th St and Amsterdam Ave. Look at
the mixed traffic — a bronze SUV, a white van, a yellow cab and a red car — and the parked cars at the kerb. This is the
three.js reference against which the two GPU backends' vehicle appearance is compared.*

### Per-backend visual differences

| | Omniverse |
|---|---|
| Bodies | USD prototypes; a kind without a prototype is a box of the hello's size |
| Paint | per-actor `displayColor`; livery kinds painted white |
| Glass | opaque dark glossy; the glass over lamp lenses is cut out so the lamps show |
| Wheels / steering | yes (Fabric/USD wheel transforms) |
| Lamps after spawn | live, day and night (one merged lens mesh per vehicle, FXAA) |
| Articulated bend | not drawn |
| Trains | drawn as boxes (no model is exported), class 0, no label row |

## Other ways to reach traffic

The Python API above is the normal path. The same population is also the world query the core builds for itself
(`pedtarget=520`, no vehicle count: the script sets it through `set_ambient_traffic`), and the vehicle rows are the
`render.state` block every renderer receives. There is no CLI flag for ambient vehicle count. The blueprint's
`capacity` attribute reports the storage slots for that kind (8–150; 1,012 across the 23 loaded kinds), which is the
hard ceiling for a single kind even if the target is higher.

The direct obstacle query is useful for driving scripts that do not want to run a sensor:

```python
hit = taxi.get_obstacle_ahead(max_distance=25.0, width=2.2)
if hit:
    print(hit["kind"], hit["distance"], hit["actor_id"], hit["speed"])
```

## Debugging

- `set_autopilot(True)` raising `off_road` means the vehicle is more than 12 m from a lane it can drive, or its heading
  is against a one-way edge. Move it onto a spawn point and try again.
- A car that does not move after spawning is manual by default. Call `set_autopilot(True)` or `apply_control`.
- `pool_full` means that kind's storage slots are exhausted; the fleet's caps are 8–150 per kind. Choose another kind
  or lower the ambient target.
- `no_traffic` means the traffic simulation is not running in that session.
- `get_ambient_traffic().vehicles_now` includes only ambient cars (`cars.length − apiCount`), so it can be lower than
  the target while the ring fills, and can exceed it during the first 20 s over-fill.
- Cars that vanish in a recording usually crossed the 950 m despawn ring or were dead beyond 260 m; use
  `?spawnnear` only for debugging, because it lets cars spawn close to the lens.
- In Omniverse, a car whose lamps change late or never by day usually means the renderer runs Kit's own DLSS-family
  anti-aliasing (`--aa dlss`), which smears a lamp change over many frames; the default `--aa fxaa` and `--aa off` show it
  on the next capture, by day and by night. An earlier sighting of a lens that stayed static on one car at night came from a dev session whose raster renderer had gone black after two reloads (fixed); on a healthy renderer none stayed static.

## Limits and availability

| Backend | What it serves | What it does not |
|---|---|---|
| Browser (three.js) | all fleet kinds, per-actor paint, live lamps, wheel spin/steer, trains | articulated bend |
| Unreal 5 | all fleet kinds, wheel spin/steer, live lamps, box fallback for unknown kinds, train cars (no class or label row) | per-actor paint; articulated bend |
| Omniverse (live) | 23 kinds whose prototypes exist plus a box for any other kind, per-actor paint, wheel spin/steer, lamps day and night, train boxes (no class or label row) | train models; articulated bend |
| Headless core | the full traffic model and API, no pixels | any rendering |

::: warning Shared gaps
Articulated buses bend in neither renderer, even though the simulation tows the rear body. Unreal's missing per-actor
paint means a dataset recorded there shows each kind's baked livery, not the colour the add record carried.
:::

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| ambient vehicles | `620` | `set_ambient_traffic(vehicles=...)` |
| ambient walkers | `520` | shared with pedestrians |
| vehicle target, showcase | `60` | `showcase.py --vehicles` |
| spawn ring | `240–720` m | first 20 s may start at 25 m |
| despawn ring | `950` m | dead car at 260 m |
| parked slots per kind | `320` | weighted parked bag |
| moving storage slots | `1,012` | sum of the 23 loaded kinds' capacities |
| render radius | `300` m | `VALDRADA_RENDER_RADIUS` |
| follow model | IDM `a=1.9`, `b=2.6`, `T=1.15`, `s0=2.2` | metres and seconds |
| night lamp threshold | `night > 0.35` | head and tail lamps on |

## Related

- [Spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle) for the first autopilot script.
- [Record a dataset](/how-to/record-a-dataset) for keeping traffic in a take.
- [Actors](/reference/python-api/actors) for the `Vehicle` and blueprint signatures, and
  [Actor tracks](/reference/actor-tracks) for the 52-byte row.
- [Actors](/explanation/actors) and [Tick and time](/explanation/tick-and-time) for the model's place in the frame.
- [Traffic signals](/features/traffic-signals) for what the cars are stopping for, and
  [Pedestrians](/features/pedestrians) for the walkers they yield to.
