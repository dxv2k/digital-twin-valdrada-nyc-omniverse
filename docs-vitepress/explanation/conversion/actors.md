---
title: Actors
kind: explanation
---

# Actors

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

Every moving thing in Valdrada arrives at a renderer as a number, a small record and a kind. The record is fixed; what a
client does with it is not. That is why the same taxi can be a set of USD time samples in one output, a pooled prim
driven through Fabric in another, and an instanced mesh with a material-driven lamp in a third — and why the three
outputs disagree about wheels, lamps and articulated buses while agreeing exactly about where the taxi is.

This page follows one actor from its source fields through the recorded exporter, the live Omniverse client and the
Unreal client. The
exhaustive byte layout lives in [Actor tracks](/reference/actor-tracks) and the per-field cross-reference in
[Conversion tables](/reference/conversion-tables); here the question is why each field survives where it does.

## The record is the contract

The core writes one frame block per tick: an 8-byte header of four `u16` counts, then `V` 52-byte vehicle records, `P`
44-byte walker records, one signal byte per signalised junction (padded to four), and `C` 72-byte train-car records
(`core/tracks/format.mjs:35-68`). The same bytes are the blob of a `render.state` message and one block of a recorded
`ATRK` file. A renderer therefore cannot tell a live tick from a replay by the payload's shape; only the surrounding
messages differ.

That is the **live** record. The recorded USD export in this repository takes a different route: `sim_to_usd.py` drives
the Python API, reads each actor's transform, velocity, bounding box and paint, and writes its own NPZ
(`pos`, `yaw`, `speed`, `size`, `color`). It never parses an ATRK block. The 52/44/72-byte fields below are therefore the
live contract and the measure of what the export could have carried; the export's own field set is smaller, and its
losses are exactly that difference.

The vehicle record is ten fields:

| offset | field | what the core put there |
|---:|---|---|
| 0 | id | stable for the actor's lifetime |
| 4 | x, y, z | the body origin, ground centre of the model, tile metres |
| 16 | qx, qy, qz, qw | the body rotation (yaw, plus the model's small pitch and roll) |
| 32 | v | speed along the path, m/s |
| 36 | spin | wheel angle, radians, distance / hub radius, wrapped |
| 40 | steer | front-wheel angle, radians, + left, from yaw rate and wheelbase |
| 44 | bend | articulated rear body's angle about the turntable, radians |
| 48 | lamps | head, tail, brake, left/right blinker, siren |
| 49 | flags | double-parked, bus |
| 50 | kind | index into the header's vehicle-kind table |

The walker record is different by design: id, feet position, yaw, speed, gait **phase**, gait **hz**, body scale
`sxz`/`sy`, amplitude, seated pose and pace (`docs-vitepress/specs/actor-tracks.md:59-91`). It carries no skeleton and no clip
name. The train record is the largest (id, body pose, two truck poses, roll, doors, speed, lamps, kind, flags, side,
number, destination), and is discussed below only because its fate in the converter is the simplest: it is not drawn.

Static facts travel in the `actors.add` records rather than the block: a vehicle's kind name, seed, linear paint colour
and clear-coat parameters; a walker's variant, outfit bits, bag and umbrella tones and colour; a parked vehicle's pose
and paint. A parked car has no frame record at all; it is an add record with type `parked`, and the live client keeps
it in the actor table without a per-tick row
(`core/api/render.mjs:286-316`; `tools/usd/omniverse/valdrada_omni/actors.py:360-380`).

The id spaces matter to the conversion. API actors keep the id the script gave them; a live render session numbers its
own actors from 1,000,000 upward, while an ATRK take numbers its actors from 1 (`actors.py:25`;
`core/api/render.mjs:255`; `core/tracks/recorder.mjs:20-21`). `sim_to_usd.py` keeps the API actor ids, so its stage
shows `V540`, not `V1`. The live client uses
that boundary to write `api<id>` into a label key and to mark a record as API-owned; a converter that ignores it will
label a scripted taxi like an ambient one.

## What the core derives before any renderer sees it

The record is small because the simulation does the arithmetic. Wheel spin is accumulated distance over the kind's hub
radius and wrapped to one turn. Steering is derived from yaw rate and wheelbase, clamped to ±0.6 rad and smoothed at
`dt * 5`; the front pair only. The brake lamp is on while deceleration exceeds 1.4 m/s² or speed is under 0.4 m/s, for
half a second. A blinker is set for 1.2 s when steering passes ±0.12 rad. The articulated bend is the angle of the rear
axle about the tractor's turntable, clamped to ±0.75 rad, with the rear axle towed at the kind's `tow` distance
(`core/tracks/recorder.mjs:161-205`). Lamps are composed from those states plus night: head and tail above a night
factor of 0.35, brake, blinkers, and a siren bit for an emergency kind whose seed is under 0.18
(`recorder.mjs:85-93`).

Paint is a function of the kind's palette, the storage colour and a stable seed; the browser's `paintFor` returns the
linear base colour plus metallic, grime and roughness, and the recorder copies those four numbers into the add record
(`core/tracks/recorder.mjs:44-50`). A parked car's seed is its world position rounded to decimetres, so the same kerb
gives the same paint across runs (`core/api/render.mjs:297-305`).

This division is why the record can be 52 bytes and why every renderer draws the same wheels: the renderer is not asked
to infer motion from poses, only to place the wheel angle it was given. It is also why a renderer that ignores `spin`
and `steer` (the recorded export does) still has correct vehicle poses, and a renderer that ignores `bend` (all three
do) draws a rigid articulated bus.

## How the Unreal client handled actors (removed; reference)

The Unreal client is not part of this branch. Its plugin's `ValdradaActors.cpp` and `ValdradaCrowd.cpp` are gone with
it; the behaviour below is kept because it explains what the export format had to carry. Unreal drew one instanced
static mesh per kind, with a slot per actor and a per-kind pool of free slots
(`ValdradaActors.cpp:36-107,151-218`). A vehicle's body is the fleet mesh when `Data/fleet.json` names one, otherwise a
box of the kind's recorded size (`UEActors.cpp:198-207,375-385`). Wheels are separate instanced meshes, one per wheel
of the kind, placed at the kind's hub and rotated by `spin` about local x and by `steer` about y for the front pair
(`UEActors.cpp:347-359`). The lamp byte goes into the instance's custom data and `M_client_lamp` lights the per-vertex
role; blinkers and sirens flash in the material (`UEActors.cpp:88-95,237-253`).

Parked vehicles use the add record's pose and are drawn through the same kinds (`UEActors.cpp:401-412`). Walker bodies
come from the photoreal crowd by default (`ValdradaCrowd.cpp`; `docs/ue-client.md:102`), or labelled capsules when
the crowd table is absent
(`UEActors.cpp:465-481`). Trains are rigid car meshes where `Data/trains.json` has one, else boxes
(`UEActors.cpp:430-454`). The record's `bend` is parsed but never used, and per-actor paint (`col`, `metal`, `grime`,
`rough`) is not applied; each kind shows its baked paint (parity rows 19 and 22,
`docs-vitepress/specs/omniverse-ue5-parity.md:117-123`, a pre-M2 document).

The result is the most complete live drawing of the three: wheels, lamps, trains and walkers all move. Its two
deliberate omissions are shared with Omniverse (articulated bend) or opposite to it (per-actor paint).

## The recorded export

`tools/usd/sim_to_usd.py` records the headless core over the Python API for 1,200 ticks at 20 Hz and writes
`out/usd/sim/sim.usda`. The measured stage is 18.4 MB, 7,158 prims, 100 vehicle Xforms, 60 pedestrian Xforms, 44 signal
proxies, 21 invisible vehicle prototypes and 50 paint materials. The recording itself is 1.44 MB
(`out/usd/sim/sim_recording.npz`).

### Vehicles

Each vehicle becomes an Xform at `/Sim/Vehicles/V<id>` with `xformOp:translate` and `xformOp:rotateY` keyed at every
tick (`sim_to_usd.py:375-430`). Position is rounded to 3 decimals (1 mm) and yaw to 2 decimals. The NPZ has no
quaternion, pitch or roll to convert: `sim_to_usd.py` reads the API transform's `yaw` alone. The recorded model was
rebaked to face +X and the stage's up axis is Y, so `rotateY = yaw` is the whole orientation
(`tools/usd/glb_to_usd.py:16-20,568-607`). The Xform references one invisible prototype per kind under
`/Sim/Prototypes/Vehicle_<kind>`; the prototype reference carries the model layer, and the actor's uniform scale is the
recorded bounding-box length divided by the model's length, with width and height checked against the same ratio
(`sim_to_usd.py:340-372`).

Paint is a per-actor `UsdPreviewSurface`: a constant diffuse colour from the actor's recorded colour, or the paint atlas multiplied by
that colour through a `UsdUVTexture` `scale`, which preserves a livery and still allows the actor tint
(`sim_to_usd.py:275-300,392-421`). Taxis are forced to TLC yellow, livery kinds to white, and the remaining kinds keep the
recorded colour; the palette rule is a port of `fleet24.js` and is documented in the file
(`sim_to_usd.py:113-137`). Vehicles with no model fall back to a body and cabin cube from the recorded size
(`sim_to_usd.py:359-368`).

The raw geometry rules are the same in both prototypes. The glTF UV set is kept as `primvars:st` with its V
coordinate flipped (`uv[:, 1] = 1 - uv[:, 1]`, because glTF's origin is top-left and USD's bottom-left), textures are
downscaled to at most 1024 px, the glTF `doubleSided` flag is carried, and the frame change is a pure rotation about Y,
so triangle winding is unchanged (`tools/usd/glb_to_usd.py:649-690`; `tools/usd/vehicles_to_usd.py:114-128`). No
semantic label is authored on a prototype; label semantics belong to the scene pass and, for actors, to the live pool
roots.

The omissions follow from the source, not from a drawing choice: the NPZ never captured `spin`, `steer`, `bend`, the
lamp byte or the flags, so there is nothing to write. The export is a reliable record of where each vehicle was, not a
faithful record of how it looked. Parked cars and trains are missing for a second reason: `sim_to_usd.py` spawns only the
100 vehicles and 60 walkers it will record, and it never queries the parked set or iterates the train records.

Its LOD choice is inherited from `glb_to_usd.py`: LOD0 when at most 150,000 triangles, else LOD1; 17 of the 33 live kinds end up on LOD1,
and the taxi is a 12,379-triangle LOD1 (`out/usd/vehicles/README.md:40`). Nothing is instanceable: the stage references
one prototype per kind, and native USD instancing is not used (`tools/usd/omniverse/usd_census.md:12`).

### Walkers

Each walker becomes `/Sim/Pedestrians/P<id>` with the same translate/rotateY samples. Its `/Body` references a skinned
pedestrian prototype and overrides `/Body/Skel/Anim` with two value clips, a walk and an idle. `clipActive` switches
between them from the recorded speed with hysteresis; `clipTimes` integrates the playback rate tick by tick, wrapping
at the clip's end and inserting a jump discontinuity so the loop does not interpolate backwards
(`tools/usd/peds_to_usd.py:698-754`). The rate is speed divided by the clip's natural speed and the body's gait factor,
clamped to 0.5–2.3 (`peds_to_usd.py:215-248`). The result is that a walker's feet follow its recorded speed, and each
walker starts at its own phase.

Two limits are worth stating. The NPZ does not capture the walker record's `sxz`/`sy` scale, so the recorded export has
no per-actor scale to apply; the prototype's own variant scale wins, and the drawn body can differ from the core's box. And the recorded export's bodies
come from the peds24 bank, which contains 25 CARLA-derived bodies plus 49 Rocketbox bodies; a take that samples
`walker.pedestrian.0000..0036` draws a CARLA body, whose licence is not suitable for a released dataset
(`out/usd/walkers/README.md:1-10`; `docs-vitepress/specs/omniverse-ue5-parity.md:125-127`, pre-M2 document). The live client avoids this entirely.

### What the recorded stage cannot show

Trains have no prims: the frame block can carry 72-byte records, but `sim_to_usd.py` has no train branch and its NPZ has
no train array, so the `/Sim/Trains` container is empty. Parked cars are absent for the same reason: the NPZ records
only the API actors that were spawned. Signals have their own proxy, described on
[Traffic signals](/explanation/conversion/traffic-signals).

## The live Omniverse client

The live client is a different machine. `ActorTable` merges each `actors.add` record with the frame block's row, resolves
a per-session kind index through the hello's `vehicle_kinds`, and computes a yaw from the quaternion for labels and
culling (`actors.py:199-380`). `VehiclePool` then maps each vehicle to a pooled prim under `/Sim/Vehicles/V<id>`;
`WalkerPool` maps each walker to `/Sim/Walkers/W<id>`.

### Vehicles and their buckets

A prim belongs to a `(kind, paint)` bucket, and the pool pre-creates four prims for a new bucket. That is not an
optimisation for its own sake: spike S3 measured that re-tinting a prim already drawn does not refresh in RTX, so a slot
must never change colour. A freed slot returns to its bucket's freelist, and a new actor of the same kind and colour
reuses it with no repaint (`pools.py:135-180,380-470`). A livery kind binds its baked livery material instead of the
plain paint; the paint record's `metal`, `grime` and `rough` cannot be expressed by one constant primvar and are kept as
`valdrada:metal` / `valdrada:grime` / `valdrada:rough` floats for a later material
(`pools.py:14-35,515-545`).

The pose is the record's quaternion applied as is: the live prototype keeps the GLB's +Z-forward frame, which is also
the ATRK vehicle frame, so no fixed turn is needed (`out/usd/vehicles/README.md:9-16`). The prims are not instanceable:
`instanceable=True` is refused unless the writer can write wheel and paint state inside the reference, and none can
(`pools.py:158-175`), so the pool uses references plus per-actor overrides. Wheels are Xforms with
`xformOpOrder = [translate, rotateY, rotateX]`; `translate` is the measured axle centre, `rotateY` is steer (front pair
only), `rotateX` is the record's absolute spin, converted from radians to degrees for USD and repeated to the second
rear axle of a bus (`tools/usd/omniverse/valdrada_omni/writers.py:315-360`). Lamps are emissive `displayColor` values
scaled per role: head, tail, brake, blinkers and sirens, with an off level of 4 % and blinkers/sirens flashing at 1.5
and 2.3 Hz on the state timestamp (`writers.py:63-88`; `pools.py:707-720`).

The whole vehicle tick is vectorised: the pool rebuilds its active arrays only after an add or remove, gathers the frame
block's rows by id with one `searchsorted`, compares positions, rotations and wheel angles against the last written
values with a 1 mm / 0.01° gate, and sends only the changed prims to the writer (`pools.py:583-680`). A queued car costs
nothing after its first write. The writer is either plain USD or `FabricWriter`; the Kit host uses Fabric because plain
USD was measured at roughly 13× the 10 ms budget (S3), and the host reports the pool at p50 7.75–8.8 ms / p95 13.5–16.6 ms
for about 490 prims (host `usd-core`, not a Kit number) (`README_M1.md:285-316`).

### Walkers and the clip clock

The walker pool does not use the record's `phase` as clip time. It seeds a per-slot clock with `phase * 13.7` at first
sight, advances it by `dt * clip.fps * rate * pace`, and samples the clip at the wrapped phase. The reason is visible in
the numbers: the core's gait is one cycle per 1.43 m regardless of speed, while a motion-captured clip loops over its own
stride, so reading the record phase directly made the feet slide (`walker_pool.py:1-50,650-690`). The clip is chosen by
style and age; the rate is `speed / (clip.speed * gait)` clamped to 0.5–2.3, where `gait = body.hipsH / 1.05008 * sy`;
`amp > 0.5` walks, otherwise the idle clip, and `amp` blends the two poses (`walker_pool.py:614-690`).

The 44-byte record's `sxz` and `sy` are written every tick as the root `xformOp:scale = (sxz, sy, sxz)`, overriding
the prototype's own scale, so the drawn body matches the core's box (`walker_pool.py:25-30`). The root yaw is
`R_y(yaw − 90°)` because a Rocketbox body faces +X while the sim faces +Z at yaw 0. The skeleton is 66 joints of local
quaternion/translation pairs, with the root joint carrying the clip's per-body ground offset; values are authored
through `UsdSkelWriter` or, in Kit, `FabricSkelWriter`'s direct joint arrays (`walker_writers.py:250-299,468-500`).

No CARLA body is ever referenced. The pool maps the crowd's 86 variants onto the 49 exported Rocketbox layers with a
gender/age bucket and `variant % bucket.length`, records every substitution, and skips a walker whose layer is missing
(`walker_pool.py:290-360`). The measured check drew 534 prims from 49 rb27 layers and substituted 300 CARLA requests
without drawing one (`README_M1_walkers.md:292-306`).

### Trains and bend

Train records are decoded into the frame block's `trains` array (`actors.py:164-174`) and merged into `ActorTable`
(`:348-356`), but no pool consumes them: `pools.py:385` returns early for anything that is not a vehicle, and
`kit_host.py:487-510` builds only the vehicle and walker pools. A camera on the elevated line therefore sees empty
track. Closing it needs a train pool with a car mesh — Unreal already uses `Data/trains.json` for one, else a box
(`UEActors.cpp:430-454`) — and per-car writes; that pool is M6 work, not a data gap, because the 72-byte record already
carries the body and both truck poses. Articulated buses keep their merged body: the prototype manifest carries
the turntable pivot and `tow`, but the record's `bend` is never applied (`pools.py:25-28`). Both are known M6 gaps, not
conversion accidents.

## What each field becomes

| ATRK field | recorded USD | live Omniverse | Unreal 5 |
|---|---|---|---|
| x, y, z | `translate` time sample, 3 dp | prim translate, full float | instance transform |
| quaternion | not captured; `rotateY` from API yaw | full quaternion | full quaternion |
| spin | not captured | wheel `rotateX`, absolute | wheel mesh rotation |
| steer | not captured | front wheels' `rotateY` | front wheels steered |
| bend | not drawn | not drawn | not drawn |
| lamps | not captured | emissive roles, flashing | `M_client_lamp`, flashing |
| flags / kind | kind picks prototype and palette | kind resolves prototype and class | kind picks mesh and class |
| walker phase/hz/pace/amp | value clips from speed, own phase per clip | per-slot clip clock | crowd clip clock |
| walker sxz / sy | not captured | root scale every tick | body height / capsule scale |
| train record | no prim | no prim | rigid car mesh or box |

![One record, three drawings](/diagrams/conv-actors-pipeline.svg)

*Notice that the three drawings share the body pose and the actor id, and diverge everywhere else. The recorded column
turns the record into a timeline; the live column turns it into a per-tick write; the Unreal column turns it into
instanced meshes and materials. The "dropped" lines are the conversion's honest boundary.*

![Actor frames and wheel order](/diagrams/conv-actors-frame.svg)

*Notice the two model conventions: the recorded model is rebaked so +X is forward and a yaw is enough, while the live
prototype keeps +Z forward so the quaternion applies unchanged. The walker is a third case: +X forward with a −90°
correction. The wheel's transform order is the reason spin and steer compose correctly rather than fighting each
other.*

![A taxi in the live Omniverse client](/img/conv/live-om-taxi.jpg)

*`out/showcase/rgb_5.png` from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 5), 9 m behind a spawned
`vehicle.taxi2` on autopilot. The body is a fleet prototype, the paint is the actor's own `displayColor`, and the rear
lamp strip is not visibly lit in this frame. The same 52-byte record also carried the wheel angles and the lamp byte
that produced the pose and the paint.*

![A walker in the recorded /Sim take, drawn in the Kit GUI](/img/conv/live-om-walker.jpg)

*`ped_CamP0.png` from the Omniverse working directory (`/media/ubuntu_data/self-project/omniverse/`), captured
2026-12-01: a close view of one walker in the **recorded `/Sim` take**, seen in the Kit GUI ten minutes after
`out/usd/models/peds` was built and three days before the live pool existed. It therefore shows the recorded body bank —
14 CARLA `BP_*` and 28 Rocketbox `RB_*` layers — not the live client's Rocketbox-only pool; the file itself does not
identify which layer this body came from. The 44-byte record supplied the feet position and yaw, the recorded export
applied the body variant's own scale, and the recorded clip supplied the stride.*

![A prototype and its wheels in the S3 spike](/img/conv/live-om-wheels.jpg)

*`out/spikes/s3/completion3/real_wheels_after.png`, the S3 wheel-verification capture: a single red hatchback prototype
against a black test background, with two wheels visible. This is a prototype check, not a street scene; it is here
because it shows the wheel split the live pool drives. S3 measured every wheel's bounding-box centre at 0.0 cm from its
pivot on all 140 wheels.*

## What is lost or approximated

- **Articulated bend** is parsed by all three and drawn by none. The prototype keeps front body, bellows and rear body
  merged; splitting them is future work (`pools.py:25-28`).
- **Lamps on the live client** are written, but a lamp change after a prim's first draw has no measured refresh path in
  RTX; a lamp byte is effectively a spawn-time property until that is resolved
  (`docs-vitepress/specs/omniverse-ue5-parity.md:119-121`, pre-M2 document). The recorded export does not draw lamps at all.
- **Wheels in the recorded export** are frozen at the models' rest pose. The record carries correct spin and steer; the
  converter has no wheel prims to write them to.
- **Parked cars in the recorded export** are absent. The live client and Unreal draw them.
- **Trains in Omniverse** are absent: the 72-byte rows are decoded and tracked but no pool writes a prim. A train pool is
  the missing piece, not a record format.
- **Walker scale in the recorded export** is the variant's, not the record's. The live client applies the record.
- **Outfit, bags, umbrellas, seated poses** are ignored by every renderer; the live client also has no run clip and no
  gender/child target-height rule beyond the body's own profile (parity rows 27–28).
- **Glass** differs: Unreal replaces the model's glass with an opaque dark material because translucent glass showed the
  cabin through the roof; Omniverse draws the prototype's own glass (`docs-vitepress/specs/omniverse-ue5-parity.md:158-160`, pre-M2 document).
- **Licensing** differs: the recorded export may draw peds24 CARLA bodies; the live client never does. A dataset that
  needs clean rights must not use a recorded take that sampled blueprints 0000–0036.

::: warning Unverified and environment-specific
The live client's per-tick numbers above are the repository's host and Kit measurements (`README_M1.md`,
`README_M1_walkers.md`), not a fresh run; they depend on the machine, the stage and the writer. The Unreal client's
behaviour is read from its source, not from a run against this Taylor-made stage. The claim that a lamp change does not
refresh after the first draw is the pre-M2 parity document's measured finding, not a property of the ATRK data.
:::

## Why the record is shaped this way

A renderer could own the wheels, the lamps and the gait, and ask the simulation for poses only. That would make every
renderer's output depend on its own animation code, and a recorded take would no longer replay identically on another
engine. Pushing the derived quantities into the record costs 24 bytes per vehicle and 12 per walker and buys a
deterministic cross-renderer contract: the same `spin`, the same lamp mask, the same phase. The price is that a
converter which cannot express a field (a static USD layer with no wheel prims, a pool without train support) silently
loses it. This page's job is to make that loss explicit rather than hidden behind a README's "simplifications" line.
