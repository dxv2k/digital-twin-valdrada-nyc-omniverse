---
title: Pedestrians
kind: feature
---

# Pedestrians

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

Pedestrians are the people on the sidewalks: an ambient crowd that fills the pavement around the spectator, plus API
walkers that a script spawns and sends to a destination with a walking AI controller. The simulation lives in the core's pedestrian model (`sim/sim/peds.js`) and chooses a walker variant, a skeleton
and a gait. The renderer substitutes the body bank it ships: on this branch that is the Rocketbox set in Omniverse.
The browser crowd and the Unreal crowd are history; see [Rendering clients and the alternatives](/explanation/rendering-clients).

![The crowd on a sidewalk in the live Omniverse client](/img/feat/pedestrians-omni-crowd.jpg)

*`out/showcase/rgb_2.png`, the Omniverse showcase run of 2026-12-05 (view 2, "Sidewalk, pedestrian height", frame 18,
120 ambient walkers and four API walkers). Look at the nearest walker by the wall and the group walking toward the lens.
These are Rocketbox bodies: the live Omniverse host removes the recorded take, whose pedestrians were peds24.*

## General features

**Walker blueprints.** In the default photoreal mode there are 86 walker blueprints, `walker.pedestrian.0000` through
`walker.pedestrian.0085`: the 37 peds24 variants first, then the 49 Rocketbox bodies. A blueprint's tags carry
`walker`, `pedestrian`, its age (`adult`, `child`) and its gender, and its attributes carry `name`, `gender`, `age`,
`build`, `uniform`, `speed` (default `1.3`) and `role_name`. With `--pedestrians procedural` the core exposes one blueprint,
`walker.pedestrian.procedural`, and no variant table. The Omniverse client still draws Rocketbox, which is MIT, so the procedural flag changes the
blueprints without changing the bodies a capture shows.

**Ambient walkers.** The core keeps 520 background walkers around the spectator, with a hard cap of 700 including API
walkers. They spawn between 8 m and 260 m, weighted by pavement length, footfall and distance, and despawn at 330 m.
Avenue and wide cross-street pavements carry several times a side street's walkers; 125th Street, 116th Street and
pedestrianised streets carry the most.

**Walker speed.** Ambient walkers choose 1.05–1.50 m/s at spawn. An API walker's blueprint starts with a speed attribute
of 1.3 m/s, but a walker is manual until a controller or `apply_control` moves it. A controller's `set_max_speed` is
clamped to 0.1–6 m/s and defaults to 1.4.

**Walking crowd behaviour.** Walkers pass each other at about 0.78 m where the pavement allows, keep to two informal
lanes, wait at a kerb for the WALK, do not step into a crossing they cannot finish before the phase ends, slow or stop
for a car body across their line, stand for a while now and then, walk in pairs about a fifth of the time, and sit on
park benches, Bryant Park chairs and Times Square tables where the seat fits their body.

**Route planning.** `controller.ai.walker` plans over the same sidewalk and crosswalk graph the crowd uses.
`go_to_location(location)` returns the planned path and starts walking; `direct=True` draws a straight line instead.
`start()` sets the controller to idle, `stop()` clears the route and stops the walker, and `get_state()` returns
`stopped`, `idle`, `walking` or `arrived`. Arrival is within 0.35 m of the last path point.

**Bodies per route.** The core emits a variant fraction in [0, 1) plus animation parameters; the renderer chooses the body and samples its
own skeleton:

| Route | Default bodies | Alternatives | Notes |
|---|---|---|---|
| Omniverse (live) | 49 Rocketbox UsdSkel bodies | none | a CARLA variant is substituted by gender/age and index; a walker with no body layer is a labelled cylinder; walk, idle and run clips; the height rule inherited from the earlier Unreal client |
| Core, no renderer | the 86-variant table, a catalogue only | `--pedestrians procedural` changes the blueprint set | the record still names a variant; no body is loaded |
| Removed: browser and Unreal | 37 peds24 + 49 Rocketbox (browser); 37 peds24 (Unreal) | — | not part of this branch; their banks are described in [Rendering clients and the alternatives](/explanation/rendering-clients) |

**Animation.** Omniverse samples a 66-joint clip per tick on its own clip clock (the record's phase only
seeds it), blends to idle as amp falls, plays the run clip `s_rushed_run` above 2.6 m/s (every body has it, children
included; 2.6 m/s and below walks), and scales every Rocketbox body by the inherited height rule: a uniform scale from a
target of 1.77 m (male), 1.65 m (female) or 1.22 m (child), clamped to 0.7–1.1. The record's `sx`/`sy` size only the
cylinder stand-in.

### Send a walker somewhere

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

![A Rocketbox walker at close range](/img/feat/pedestrians-omni-rocketbox.jpg)

*A 2.4× crop of the same `out/showcase/rgb_2.png` frame. This is a Rocketbox body in the live Omniverse client: short
sleeves, shorts, trainers, arms behind the back, standing. The crop is soft because the source is a 1280 × 720 capture;
look at the silhouette and pose, not the fabric detail.*

### Bodies and licences

The body banks are not interchangeable for datasets. The peds24 set is CC BY 4.0 **plus Epic's MetaHuman terms**: its
notice forbids using the bodies or their animation curves to build, train or test an AI model, while exploration, stills
and video remain allowed with attribution. Rocketbox is MIT and the 100STYLE motion clips are CC BY 4.0; the procedural
mannequins are MIT.

That makes the safe dataset path explicit: the Omniverse client never loads a peds24 mesh at all; it draws Rocketbox
(MIT). `--pedestrians procedural` still changes the blueprint set the core exposes. A client that did load peds24 would
need the procedural mode or the project owner's licence decision for a dataset.

### Walkers at crossings

A walker's kerb behaviour is tied to the signal clock. When a crossing is ahead, the model asks how much WALK time is
left for that axis and only steps off if the crossing can be finished (the current rule allows the walk time plus 5 s
for the crossing at the walker's speed). If not, the walker waits at the kerb; after a long wait it walks back along the
sidewalk rather than waiting for ever. Cars also yield to a walker already in the crossing. The result is that a crowd
crosses in the WALK window and stands at the kerb otherwise, which Omniverse draws as its own clips from the same record; it lights no pedestrian signal head.

## Other ways to reach pedestrians

The Python API is the scripted path. The crowd is also configured by the core's launch options: `--no-walkers` turns it off, the ambient target is
capped at 700, and `--stream-walker-slots` sets the renderer's pool in the whole-city mode. On the wire, each walker is a 44-byte row carrying pose, yaw, speed, phase, amplitude,
gait, scale and lamp/style bits; the renderer's body choice comes from the header's variant table, not from the row.

Direct control, for a one-off walker that does not need a path:

```python
from spatialtwin import WalkerControl, Vector3D

walker.apply_control(WalkerControl(direction=Vector3D(1, 0, 0), speed=1.2))
```

## Debugging

- `no_walkers` means the pedestrian simulation is not running in that session (a core built with walkers disabled, for
  example).
- `go_to_location` raising `no_route` means the tiles around the start or destination are not loaded, or the two points
  are on disconnected pavement. Move the spectator, wait for the ring, and try again; `direct=True` bypasses the graph.
- A walker that stays still after spawning is manual. Call `ai.start()` and `go_to_location`, or `apply_control`.
- `get_state()` staying `idle` after `start()` is expected: start arms the controller, but a destination is what makes
  it walk.
- A walker that disappears at 330 m was despawned as ambient population; API walkers are not despawned by distance.
- In Omniverse, a walker whose body layer is missing is drawn as a 0.42 × 1.72 m cylinder, labelled and keyed like a
  body, instead of being skipped; `--pedestrians procedural` changes the blueprint set but still maps every record onto
  the same 49 Rocketbox bodies.
- If the crowd looks wrong for a dataset, check the bank before the animation: the Omniverse client draws Rocketbox
  only, so a peds24 body in a capture would be a bug, not a licensing question.

## Limits and availability

| Route | Serves | Does not serve |
|---|---|---|
| Omniverse (live) | 49 Rocketbox bodies, walk/idle/run, the inherited height rule, a cylinder stand-in, instance codes and label rows | props, seated pose; amodal boxes off by default; in the opt-in `--stream` whole-city mode the pool is fixed at 240 slots (`--stream-walker-slots`): at the cap a new walker waits for a free slot (nearest first, or a nearer one takes the farthest drawn walker's slot); an API-spawned walker is always drawn |
| Core, no renderer | the crowd, controllers and routes, no pixels | any rendering |

**What is still missing.** Omniverse does serve instance and labels from its M2 pipeline: a walker pool root carries the
pedestrian class and its `ped:api<id>` / `ped:<id>` key, so a live Omniverse walker gets an instance code and a visible
label row. Amodal boxes are off by default (`hello` says `amodal: false`); `--amodal-cuboid` is the opt-in, so a dataset
should not expect `amodal_bbox` unless the run enabled it. Its walker pool ignores the seated pose and outfit bits, as
the earlier Unreal client ignored the seated pose and props. The run clip, the height rule and the stand-in are covered
by host checks on the final code and ran on Kit in the dev session (heights female 1.62 m, male 1.75 m, child 1.17 m;
the renderer log showed the run clip at 3.4 m/s and the walk clip at 1.4 m/s; a stand-in cylinder labelled as a
pedestrian); no cold-start run was made.

::: warning The same crowd, different bodies
The two body banks the project has used are not interchangeable for datasets: peds24 is CC BY 4.0 plus Epic's MetaHuman
terms, Rocketbox is MIT. This branch loads only Rocketbox, so a comparison with an old peds24 capture is a comparison
of banks with different skeletons, clip sets and licences, not a renderer regression.
:::

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| ambient walkers | `520` | `set_ambient_traffic(walkers=...)`; capped at 700 |
| ambient spawn ring | `8–260` m | weighted by footfall |
| ambient despawn | `330` m | API walkers are not despawned |
| ambient speed | `1.05–1.50` m/s | chosen at spawn |
| blueprint speed attribute | `1.3` m/s | manual walker starts still |
| controller max speed | `1.4` m/s | clamped 0.1–6 |
| arrival radius | `0.35` m | last path point |
| walker blueprints | `86` | 37 peds24 + 49 Rocketbox |
| procedural blueprints | `1` | `walker.pedestrian.procedural` |
| `--pedestrians` | `photoreal` | `procedural` for the MIT bank |

## Related

- [Control walkers](/how-to/control-walkers) for spawning, routes and the AI controller in a full script.
- [Actors](/reference/python-api/actors) for `Walker`, `WalkerControl` and `WalkerAIController`.
- [Actor tracks](/reference/actor-tracks) for the 44-byte walker row.
- [Actors](/explanation/actors) for how walkers, signals and trains share the frame block.
- [Licensing and data](/reference/licensing-and-data) for the MetaHuman notice, and
  [Instance codes](/reference/instance-codes) for walker labels.
- [Traffic](/features/traffic) for the cars walkers yield to, and
  [Traffic signals](/features/traffic-signals) for the WALK phase they wait for.
