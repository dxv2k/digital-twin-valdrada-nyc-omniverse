---
title: Pedestrians
kind: feature
---

# Pedestrians

Pedestrians are the people on the sidewalks: an ambient crowd that fills the pavement around the spectator, plus API
walkers that a script spawns and sends to a destination with a walking AI controller. The simulation lives in the core's
pedestrian model (`client/src/sim/peds.js`) and chooses a walker variant, a skeleton and a gait; each renderer
substitutes the body bank it ships, which is why the same walker can be a photoreal UE crowd member, a Rocketbox avatar
in Omniverse, or a browser crowd body.

![The crowd on a sidewalk in the live Omniverse client](/img/feat/pedestrians-omni-crowd.jpg)

*`out/showcase/rgb_2.png`, the Omniverse showcase run of 2026-12-05 (view 2, "Sidewalk, pedestrian height", frame 18,
120 ambient walkers and four API walkers). Look at the nearest walker by the wall and the group walking toward the lens.
These are Rocketbox bodies: the live Omniverse host removes the recorded take, whose pedestrians were peds24.*

## General features

**Walker blueprints.** In the default photoreal mode there are 86 walker blueprints, `walker.pedestrian.0000` through
`walker.pedestrian.0085`: the 37 peds24 variants first, then the 49 Rocketbox bodies. A blueprint's tags carry
`walker`, `pedestrian`, its age (`adult`, `child`) and its gender, and its attributes carry `name`, `gender`, `age`,
`build`, `uniform`, `speed` (default `1.3`) and `role_name`. With `--pedestrians procedural` the core exposes one blueprint,
`walker.pedestrian.procedural`, and no variant table: the browser uses its MIT mannequins, Unreal its procedural
bodies, and Omniverse still draws Rocketbox, which is MIT.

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

**Bodies per backend.** The core emits a variant fraction in [0, 1) plus animation parameters; the renderer chooses the body and samples its
own skeleton:

| Backend | Default bodies | Alternatives | Notes |
|---|---|---|---|
| Browser (three.js) | 37 peds24 + 49 Rocketbox = 86 | `?rb27=0` removes Rocketbox; `?crowd=0` uses the MIT mannequins | seated clips and props in the crowd renderer |
| Unreal 5 | 37 peds24 variants | `--pedestrians procedural` (mannequins/capsules) | walk, idle and run clips; no props or seated pose |
| Omniverse (live) | 49 Rocketbox UsdSkel bodies | none | a CARLA variant is substituted by gender/age and index; a walker with no body layer is a labelled cylinder; walk, idle and run clips; Unreal's height rule |

**Animation.** The browser crossfades walk and idle clips and plays the walk at the speed the simulation moves the
walker. Unreal picks walk, idle or run by amp and speed, with a run clip above 2.6 m/s where the body has one, and
matches the clip rate to speed. Omniverse samples a 66-joint clip per tick on its own clip clock (the record's phase only
seeds it), blends to idle as amp falls, plays the run clip `s_rushed_run` above 2.6 m/s (every body has it, children
included; 2.6 m/s and below walks), and scales every Rocketbox body by Unreal's height rule: a uniform scale from a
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

That makes the safe dataset paths explicit: the core's `--pedestrians procedural` removes the photoreal bank entirely,
the browser's `?crowd=0` uses the mannequins, and the Omniverse client never loads a peds24 mesh at all. Unreal's
default `--pedestrians photoreal` does, so a dataset recorded there needs the procedural mode or the project owner's
licence decision.

![The three body banks and the licence boundary](/diagrams/feat-pedestrians-bodies.svg)

*How one core variant becomes three different bodies. The core's 86 variants are a superset; each renderer maps the
variant fraction to its own bank. The red callouts are the licence boundary that matters for datasets, not a rendering
preference.*

![The browser client's crowd](/img/feat/pedestrians-browser-crowd.jpg)

*A 3.8× crop of `docs/assets/guide/first_frame.jpg`, the original browser client's first frame at W 120th St and
Amsterdam Ave. Look at the dense corner cluster and the walking line: the browser's default bank is peds24 plus
Rocketbox, so these bodies are exploration-safe but not dataset-safe; `?crowd=0` replaces them with the mannequins.*

### Walkers at crossings

A walker's kerb behaviour is tied to the signal clock. When a crossing is ahead, the model asks how much WALK time is
left for that axis and only steps off if the crossing can be finished (the current rule allows the walk time plus 5 s
for the crossing at the walker's speed). If not, the walker waits at the kerb; after a long wait it walks back along the
sidewalk rather than waiting for ever. Cars also yield to a walker already in the crossing. The result is that a crowd
crosses in the WALK window and stands at the kerb otherwise, which is what the browser and Unreal draw; Omniverse draws its
own clips from the same record but drives no pedestrian signal head.

## Other ways to reach pedestrians

The Python API is the scripted path. The crowd is also configured by the page query the server and core build:
`pedtarget=520` sets the ambient target (capped at 700), `?crowd=0` selects the mannequins, and `?rb27=0` drops the
Rocketbox bank in the browser. On the wire, each walker is a 44-byte row carrying pose, yaw, speed, phase, amplitude,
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
- If the crowd looks wrong for a dataset, check the bank before the animation: a peds24 body in Unreal or the browser is
  a licence problem even when the labels are correct.

## Limits and availability

| Backend | Serves | Does not serve |
|---|---|---|
| Browser (three.js) | 86 variants, seated clips, props, live signals | not dataset-safe with the default bank |
| Unreal 5 | 37 photoreal variants, walk/run/idle, labels for walkers | props, seated pose, per-actor outfit beyond the variant |
| Omniverse (live) | 49 Rocketbox bodies, walk/idle/run, Unreal's height rule, a cylinder stand-in, instance codes and label rows | props, seated pose; amodal boxes off by default; in the opt-in `--stream` whole-city mode the pool is fixed at 240 slots (`--stream-walker-slots`): at the cap a new walker waits for a free slot (nearest first, or a nearer one takes the farthest drawn walker's slot); an API-spawned walker is always drawn |
| Headless core | the crowd, controllers and routes, no pixels | any rendering |

**What is still missing.** Omniverse does serve instance and labels from its M2 pipeline: a walker pool root carries the
pedestrian class and its `ped:api<id>` / `ped:<id>` key, so a live Omniverse walker gets an instance code and a visible
label row. Amodal boxes are off by default (`hello` says `amodal: false`); `--amodal-cuboid` is the opt-in, so a dataset
should not expect `amodal_bbox` unless the run enabled it. Its walker pool ignores the seated pose and outfit bits.
Unreal ignores the seated pose and props too. The run clip, the height rule and the stand-in are covered by host checks
on the final code and ran on Kit in the dev session (heights female 1.62 m, male 1.75 m, child 1.17 m; the renderer log showed the run clip at 3.4 m/s and the walk clip at 1.4 m/s; a stand-in cylinder labelled as a pedestrian); no cold-start run was made. The browser's crowd renderer does have seated clips and props
for ambient walkers, but the API has no call that seats a walker.

::: warning The same crowd, different bodies
Do not compare a peds24 frame from Unreal with a Rocketbox frame from Omniverse and call the difference a renderer
regression. They are different body banks with different skeletons, clip sets and licences. The fair appearance comparison is Unreal
`--pedestrians procedural` against Omniverse Rocketbox (both non-peds24), or a same-bank comparison within one renderer.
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
