---
title: Pedestrians
kind: feature
---

# Pedestrians

The core (`sim/sim/peds.js`) keeps about 520 ambient walkers on the sidewalks around the spectator and moves any walkers
your script spawns. Each tick it sends every walker's pose and gait to the Omniverse renderer, which skins one of 49
Rocketbox bodies onto it (`tools/usd/omniverse/valdrada_omni/walker_pool.py`).

```mermaid
flowchart LR
  S["your script<br/>spawn_actor, go_to_location, tick"] -->|API calls| C["core: sim/sim/peds.js<br/>sim/api/bridge.js"]
  C -->|"render.state: 44-byte row per walker<br/>id x y z yaw v phase hz sxz sy amp pose pace"| R["renderer: walker_pool.py"]
  R --> B["Rocketbox body<br/>66-joint walk, idle or run clip"]
  C -.->|"signal phase from traffic.time"| G["sim/sim/signals.js<br/>walkTimeLeft"]
```

![The crowd on a sidewalk in the Omniverse renderer](/img/feat/pedestrians-omni-crowd.jpg)

*`out/showcase/rgb_2.png`, Omniverse showcase run of 2026-12-05: ambient walkers and API walkers drawn as Rocketbox
bodies.*

## Ambient crowd

| Setting | Value | Where it is set |
|---|---|---|
| target, ambient walkers | 520 | `pedtarget=520` in `tools/core/serve.mjs`; change with `world.set_ambient_traffic(walkers=N)` |
| hard cap, ambient + API walkers | 700 | `HeadlessRig(700)` in `core/sim/rig.mjs`; `spawn_actor` fails with `pool_full` beyond it |
| spawn distance from the spectator | 8 to 260 m | `SPAWN_R0`, `SPAWN_R1` in `sim/sim/peds.js` |
| despawn distance | 330 m | `DESPAWN_R`; API walkers are never despawned by distance |
| speed | 1.05 to 1.50 m/s, drawn at spawn | `peds.js` |

How a walker is created and moves:

1. Every tick, while fewer ambient walkers exist than the target, the core tries up to 16 spawns. Nothing spawns until
   pavement within 80 m of the spectator is loaded.
2. Each spawn picks a sidewalk edge with probability proportional to its length times its footfall, divided by
   `1 + (distance / 70 m)²`, among edges between 8 and 260 m away. It places the walker at a random point on the edge.
3. On an edge longer than 16 m, one spawn in five brings a companion at the same pace. 12 % of walkers stand still for 8 to 48 s now and then.
4. Walkers follow the edge, pass each other 0.78 m apart where the pavement is wide enough (0.62 m for companions) and
   at a corner either cross to the end of another edge 5 to 34 m away or turn back (1 time in 25).
5. A crossing follows the signal and the cars, as shown below.

## Crossing a street

```mermaid
flowchart TD
  A["walker at a corner,<br/>crossing chosen"] --> B{"signalised junction<br/>within 15 m?"}
  B -->|no| D
  B -->|yes| C{"walkTimeLeft + 5 s >= crossing time?"}
  C -->|no| W["wait at the kerb"]
  C -->|yes| D{"car body in the crossing path?"}
  D -->|yes| W
  D -->|no| G["step off and cross"]
  W --> A
```

`walkTimeLeft(t, servesEW)` in `sim/sim/signals.js` is the seconds of green left on the axis the crossing runs along
(see [Traffic signals](/features/traffic-signals)). The 5 s is the amber plus the all-red. A walker who started late
hurries. A crossing longer than one WALK (Lenox and Broadway) is started while the WALK is fresh. After a red wait the
walker reacts 0.2 to 1.5 s after the WALK starts. A walker held by a car for more than 6 s walks back along the
sidewalk. Cars stop for a walker already on the crossing. The renderer draws no pedestrian signal head.

## Walkers you spawn

A script spawns a walker from a `walker.pedestrian.*` blueprint and a controller from `controller.ai.walker`.

| Call | Core action | Result |
|---|---|---|
| `world.spawn_actor(walker_bp, transform)` | adds a walker with speed attribute 1.3 m/s | stands still; the crowd logic does not move it |
| `world.spawn_actor(controller_bp, attach_to=walker)` | creates the controller, state `stopped` | |
| `ai.start()` | state `idle` | |
| `ai.set_max_speed(v)` | `v` clamped to 0.1 to 6 m/s, default 1.4 | |
| `ai.go_to_location(loc)` | plans a path, state `walking`; returns the path points | raises `no_route` if there is none |
| `ai.stop()` | clears the route, state `stopped` | |
| `ai.get_state()` | `stopped`, `idle`, `walking` or `arrived` | `arrived` within 0.35 m of the last path point |
| `walker.apply_control(WalkerControl(direction, speed))` | sets a direction and speed for the tick, no route | |

```mermaid
stateDiagram-v2
  [*] --> stopped: spawn controller
  stopped --> idle: start()
  idle --> walking: go_to_location(loc)
  walking --> arrived: within 0.35 m of last point
  arrived --> walking: go_to_location(loc)
  walking --> stopped: stop()
  idle --> stopped: stop()
```

Route planning (`walkRoute` in `sim/api/bridge.js`):

1. The graph is every sidewalk edge of `peds.walkEdges` (length 3 m or more), in both directions.
2. Each edge end is linked to the two nearest other edge ends between 5 and 34 m away, at 1.15 times the straight
   distance. These links are the crossings.
3. The start and the goal snap to the nearest point on any edge, and A* runs from one to the other.
4. `direct=True` skips the graph and returns the straight line between the two points.

`map.plan_walk_route(start, end)` returns the same path without a walker.

Each tick the core points the walker at the next path point, moves it at the controller's speed (slower if the point is
nearer than one step), turns it at most 300° per second, and takes the height from the ground. A path leg over a
carriageway is a crossing: if a signalised junction is within 14 m, the walker waits until `walkTimeLeft + 5 s` covers
the leg at its speed; it also waits for a car in its way.

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

lib = world.get_blueprint_library()
walker_bp = lib.filter("walker.pedestrian.*")[0]
here = world.get_map().geolocation_to_location(40.80955, -73.95905)
walker = world.spawn_actor(walker_bp, spatialtwin.Transform(here + spatialtwin.Location(4, 0, 0)))

ai = world.spawn_actor(lib.find("controller.ai.walker"), attach_to=walker)
ai.start()
ai.set_max_speed(1.4)
path = ai.go_to_location(here + spatialtwin.Location(60, 0, 0))
print(len(path), ai.get_state())

for _ in range(200):
    world.tick()
print(ai.get_state(), walker.get_transform())
```

Direct control without a path:

```python
from spatialtwin import WalkerControl, Vector3D

walker.apply_control(WalkerControl(direction=Vector3D(1, 0, 0), speed=1.2))
```

## Blueprints and bodies

`core/api/session.mjs` builds the blueprint list from `data/models/peds24/manifest.json` (37 variants) and
`data/models/peds24/rb27/manifest.json` (49 variants).

| Core option | Blueprints | Ids |
|---|---|---|
| `--pedestrians photoreal` (default) | 86 | `walker.pedestrian.0000` to `0085`: the 37 peds24 variants, then the 49 Rocketbox |
| `--pedestrians procedural` | 1 | `walker.pedestrian.procedural` |

A blueprint carries the tags `walker`, `pedestrian`, age and gender, and the attributes `name`, `gender`, `age`, `build`,
`uniform`, `speed` and `role_name`.

The renderer receives a variant fraction in [0, 1) per walker, not a body name. It draws only Rocketbox bodies
(`out/usd/walkers/`): a peds24 variant is replaced by a Rocketbox body of the same gender and age class, and a
procedural walker is hashed with its actor id onto one of the 49 bodies. In `walker_pool.py`:

| Item | Rule |
|---|---|
| clip | walk while `amp` is above 0.5, idle otherwise, blended to idle as `amp` falls; the 66-joint pose is sampled on the renderer's own clip clock (the record's `phase` only seeds it) |
| run | above 2.6 m/s the clip is `s_rushed_run`, which every body has; at 2.6 m/s and below it walks |
| body height | uniform scale `clamp(target × (0.96 to 1.04) / body height, 0.7, 1.1)`; target 1.77 m male, 1.65 m female, 1.22 m child |
| no body layer | a 0.42 × 1.72 m cylinder, scaled by the record's `sxz` and `sy`, with the walker's label |

![A Rocketbox walker at close range](/img/feat/pedestrians-omni-rocketbox.jpg)

*A 2.4× crop of the same frame. The source is a 1280 × 720 capture, so the crop is soft.*

### Licences

| Body bank | Licence | Drawn by the renderer |
|---|---|---|
| peds24 (CARLA) | CC BY 4.0 plus Epic's MetaHuman terms, which forbid using the bodies or their animation curves to build, train or test an AI model | never |
| Rocketbox (rb27) | MIT | yes |
| 100STYLE motion clips | CC BY 4.0 | yes |

The peds24 blueprints still appear in the core's list, so a captured walker is always a Rocketbox body. See
[Licensing and data](/reference/licensing-and-data).

## Renderer options

| Option | Default | Effect |
|---|---|---|
| `--no-walkers` | off | the renderer draws vehicles but not walkers; pass it after `--` to `run_omniverse.py` |
| `--stream-walker-slots` | 240 | with `--stream`, the walker pool has this many slots (0: unbounded), each a skinned mesh of about 11 MiB GPU; with no free slot a new walker is not drawn, and the slot nearest to the view is filled first |

Without `--stream` the pool has one prim per live walker, reused per body when a walker despawns.

## Troubleshooting

| Symptom | Cause |
|---|---|
| `no_walkers` | the core runs without the pedestrian simulation |
| `no_route` from `go_to_location` | the tiles around the start or destination are not loaded, or the two points are on disconnected pavement; move the spectator, wait for the tiles, or pass `direct=True` |
| a spawned walker stands still | it has no route; call `ai.start()` and `go_to_location`, or `apply_control` |
| `get_state()` is `idle` after `start()` | `start()` arms the controller; a destination starts the walk |
| an ambient walker disappears | it passed 330 m from the spectator |
| a cylinder instead of a body | the walker's Rocketbox layer is missing from `out/usd/walkers/` |

## Related

- [Control walkers](/how-to/control-walkers): spawning, routes and the AI controller in a full script.
- [Actors](/reference/python-api/actors): `Walker`, `WalkerControl` and `WalkerAIController`.
- [Actor tracks](/reference/actor-tracks): the 44-byte walker row.
- [Actors](/explanation/actors): how walkers, signals and trains share the frame block.
- [Instance codes](/reference/instance-codes): walker labels.
- [Traffic](/features/traffic): the cars walkers yield to.
- [Traffic signals](/features/traffic-signals): the WALK phase they wait for.
