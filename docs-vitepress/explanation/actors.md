---
title: Actors
kind: explanation
---

# Actors

Everything that moves and has to cross the renderer boundary in Valdrada is an actor with an id, and almost everything a
dataset needs to know about an actor is a small record. The record is the interface between the simulation and every
renderer, and between a live session and a recorded take. This page explains why the actor model looks the way it does,
why vehicles and walkers are modelled so differently, and why licensing reaches all the way into the walker pool.

## Why actors are records

A renderer could, in principle, own the cars and pedestrians and let the core ask it where they are. That design is
common in games and wrong for this project. The state would then depend on which renderer was attached, a take could
not be replayed without that renderer, and a label's identity would be a property of a scene graph rather than of the
simulation.

Instead, the core keeps an actor table. Each actor has a stable id for its lifetime and a small set of fields the
simulation updates. A renderer receives the static fields once, when the actor joins its region, and the moving fields
every tick. The same moving fields are written into a take, which is why a recorded frame and a live state can share a
binary block.

The actor table is also the reason a completely occluded actor still exists. An image cannot see it; the table can.
That is the ground-truth premise in its most concrete form.

## Two populations, one record

Ambient traffic and ambient walkers are owned by the simulation. They are the city's background population, generated
to fill the streets where tiles are loaded. API actors are owned by the client script: a vehicle or walker spawned
through the Python API, with a blueprint, a transform and controls. Parked cars are static records attached to tiles;
signal heads are static actors derived from signalised junctions; train cars are closed-form timetable objects.

The moving populations share the per-frame record; parked cars and signal heads use static side tables. That is what
lets a renderer treat an ambient taxi and a scripted taxi the same way, and what lets a dataset contain both. The
difference is addressability: an API actor has an API id and can be controlled, while an ambient actor is measurable
but not addressable. In labels, an ambient actor therefore appears with `actor_id: 0`; its instance id and class are
still valid, but there is no API object to call.

The id spaces are separated so the two cannot collide. API actor ids start at 100. A live render session assigns its own
actors from 1,000,000 upward, and a recorded take starts at 1. The separation is not cosmetic: it lets the core tell an
API actor from its own population without consulting a second table, and it lets a renderer resolve a label key back to
an API actor only when the key says so.

## Vehicles

The fleet is a table of named kinds: taxis, private cars, vans, box trucks, MTA buses, police, ambulances, fire trucks,
postal and sanitation vehicles, and the older CARLA-derived cars. Each loaded kind has a fixed pool of storage slots,
and spawning beyond the pool fails with `pool_full`. The pool is a deliberate bound: a script cannot ask the simulation
to allocate an unbounded number of vehicles, and a renderer can size its prim pool from the same table.

An ambient vehicle follows the lane graph with a car-following model. It chooses turns at junctions, obeys the signal
cycle and yields to pedestrians where the model says it should. A scripted vehicle starts manual and still; setting
autopilot snaps it to the nearest lane and hands it to the same model, optionally with a route of turns. Manual control
is a separate mode: throttle, steer and brake, with the understanding that this is kinematic control, not a physics
body.

The signal cycle is closed-form on `traffic.time`: a 40 s cycle with a north-south green, an amber, an all-red, an
east-west green, an amber and an all-red. There is no per-signal state machine to advance. The core sends one state
byte per junction, and that byte follows from the clock, which is good for determinism and replay; a renderer reads the
byte rather than simulating the cycle itself.

The per-frame vehicle record carries only what changes: position, orientation, speed, wheel spin, steering angle,
articulated bend, lamp bits and flags. The static add record carries kind, seed, paint and whether the actor is an API
actor. Wheel spin is distance travelled divided by hub radius, wrapped; steering is derived from yaw rate and
wheelbase; the bend is the rear body's angle about a bus's turntable. The core derives these exactly as the client used to
renderer does, so every renderer draws the same wheels and the same articulated bus.

The lamp byte says which lamp is active, not which phase of a blink. A renderer is expected to flash blinkers and
sirens itself. That split keeps the record small and lets a renderer choose its own timing, at the cost of a renderer
that ignores the byte drawing a permanently lit indicator. The Omniverse pool does flash them, but a lamp change after
an actor's first draw has no measured refresh path there, so a lamp byte is effectively a spawn-time property in that
client ([Omniverse status and risks](/explanation/omniverse-status-and-risks)).

Paint is a function of the actor's stable seed and its storage colour, with the kind's palette. The record carries
linear RGB plus clear-coat parameters. A parked car uses its world position as the seed, so the same parking spot
produces the same paint across runs. This is a small example of the larger rule: anything that can be derived
deterministically is derived in the core, and the renderer only draws it.

![A yellow taxi seen from behind on a city street, with walkers on the sidewalks](/img/exB/actors-taxi.jpg)

*Showcase run 2026-12-05 (`valdrada_omni/showcase.py`, view 5), drawn by the Omniverse Kit client: 9 m behind a
spawned `vehicle.taxi2` on autopilot, 3.4 m up. The taxi looks like any ambient car on the street; the difference is
that this one has an API id a script can call. The same 52-byte vehicle record carries both.*

Why not simulate vehicle dynamics? Because the dataset needs consistent labels and repeatable scenarios, not tyre
slip. A kinematic model on a real lane graph gives poses, speeds and signal interactions that are stable and cheap. A
physics model would add state that is hard to reproduce across builds and unnecessary for the perception labels the
project is built to produce. The `hero`/`arcade` body in play mode is a limited exception for interactive driving, not
a claim that the simulator has vehicle physics.

## Walkers

Ambient walkers are crowd members drawn from instanced bodies. The headless rig does not load a skin. It keeps exactly
what a renderer needs to animate one: the walk phase and rate, the amplitude, a style mask, bag and umbrella tones,
skin tone, and the speed the walker model chose.

![Walkers approaching on a sidewalk at pedestrian height](/img/exB/actors-sidewalk.jpg)

*Showcase run 2026-12-05 (`valdrada_omni/showcase.py`, view 2): 1.65 m above the west sidewalk, four API walkers
walking toward the camera and the ambient crowd crossing the frame. Look at the feet: API and ambient bodies meet the
pavement the same way, because both arrive in the same 44-byte walker record; only the API ones carry an id the script
can address.*

The gait is fixed-step and independent of frame rate. The phase is `t * rate + offset` radians, exported as a fraction
of the cycle. The rate is `4.4 * speed * pace`, which means one cycle per 1.43 m walked at pace 1, whatever the speed.
A walker slowed behind someone has `pace < 1` and covers less ground per cycle; when its pace changes, the offset
shifts so the cycle does not jump. The record carries `phase`, `hz`, `amp`, `pace` and a seated pose id, not a skeleton.


That design is a deliberate division of labour. The core owns the walker's path, speed and gait parameters; the
renderer owns the body, the clip and the skinning. A renderer can therefore use its own clip library, as long as it
syncs the clip to the phase and rate. The Omniverse client goes one step further: it treats `phase` as a seed for a
per-slot clip clock and advances that clock by `dt * clip.fps * rate * pace`, because its clips loop their own stride
and using the core's phase directly made feet slide. The record is the contract; the animation is the renderer's.

![Walker record phase and the Omniverse clip clock](/diagrams/exB-walker-clock.svg)

*The record phase and the renderer's clip clock. The core's cycle is one per 1.43 m, fixed to the ground; the
Omniverse client seeds a per-slot clip clock from `phase` and advances it by `dt · clip.fps · rate · pace`, sampling
the clip's own stride. Look at the two timelines: they share a start point, not a rate. The measured stride was
1.162 m against 1.162 m expected, 0.0 % over 6.03 cycles (host walker check, 2026-12-04).*

API walkers add static fields: a variant, an outfit bit mask, bag and umbrella tones, an outerwear colour, a speed and
a `phase0` seed. The variant indexes the crowd's weighted body pool. A walker can be controlled directly with a
direction and speed, or given a `WalkerAIController` that walks the loaded sidewalk graph with crossing links. A
manually controlled walker off the footway is reported to traffic, which stops cars for it. That interaction is part of
the simulation, not a renderer trick.

![A pedestrian silhouette tinted green on a black diagnostic frame, with a red cross at its centre](/img/exB/actors-walker-probe.png)

*The M1 walker check's first saved probe frame, 2026-12-04 (`check_m1_walkers.py`): the API
walker's pedestrian-class pixels are tinted green and the red cross marks the projected body centre. The rest of this
save is nearly black, so read it as a mask check rather than a scene — what matters is that the silhouette and the
cross land on the same pixel. The run measured 220/220 ticks with a `pedestrian` pixel at that centre.*

## The walker substitution and the licence

The walker bank is where licensing becomes visible in the runtime.

The hello's walker table has 86 entries: the 37 CARLA-converted outfits first, then the 49 Rocketbox bodies. An add
record's `variant` is the crowd's skin fraction. It indexes the crowd's weighted pool exactly as the simulation does. A
CARLA variant cannot be used to build a dataset, because those bodies carry MetaHuman terms. The Omniverse client
therefore substitutes a Rocketbox body: it maps the CARLA variant to a gender and age bucket in the Rocketbox
manifest and takes a body from that bucket. If the bucket is empty, it falls back to a modulo over the 49 bodies. The
procedural walker blueprint sends its skin fraction as a variant and is mapped uniformly over all 49 bodies, so every
body is drawn and no draw takes the substitution path.

Only 100STYLE clips are exported. The child generation-2 clips map to the neutral walk and idle pairs. The Rocketbox
bodies are MIT; the clips are CC BY 4.0; the CARLA bodies are CC BY 4.0 plus the MetaHuman terms. The rule that
follows is simple and absolute: CARLA and MetaHuman bodies are never used to build or enhance a dataset. The Omniverse
backend draws Rocketbox bodies by default, and the core's `--pedestrians procedural` mode removes the photoreal bank
from the simulation entirely. The page or Unreal can still draw the photoreal crowd for exploration, but not for a
dataset.

This is a good example of a licence being treated as a design constraint rather than a footnote. The substitution is
not a rendering preference that can be switched off for convenience; it is the condition under which the walkers can
appear in a dataset at all. The details are in [Licensing and data](/reference/licensing-and-data) and in
[Instance codes](/reference/instance-codes) for how the labels identify the result.

## Trains and signals

Trains are closed-form timetable runs on the simulation clock, phased per take so a train is in frame. Each car has a
body pose, two truck poses, wheel roll, door opening, speed, lamps, kind and flags. They are not controllable through
the API; a renderer only draws them. Cars are sent within the actor radius plus 300 m, because a train is long and
visible from far.

Signal heads are static actors. Their ids and junction positions arrive when the list changes, and the frame block
carries one state byte per junction. The byte encodes the north-south and east-west axes; the cycle is the same 40 s
function of `traffic.time`. Pedestrian heads show WALK for crossings parallel to a green axis. A renderer does not
simulate the cycle; it reads the byte.

Both are examples of a broader principle: if a moving thing can be expressed as a function of the clock, it is, and the
record carries only the result. That reduces hidden state and makes replay exact.

## Why a fixed binary record

A take is a header plus one fixed-size block per frame. The header carries the static data: the seed, the step, the
world query, the camera rows, the vehicle kinds, the signal list, the parked vehicles and the per-actor static records.
Each frame block carries counts and then the vehicles, walkers, signal bytes and train cars. The same block is the blob
of a live `render.state`.

The format is fixed and binary for three reasons. It is compact enough to record thousands of frames without turning a
take into a pile of JSON. It is renderer-neutral: a Node reader, a Python reader and a browser reader parse the same
bytes. And it is diff-friendly at the field level: a renderer knows exactly where a pose or a lamp byte lives, and a
new field has to be added deliberately rather than appearing in an object.

The header's `f0` and `f1` fields are the first and last frame an actor is recorded on. That is enough for a renderer
to spawn at the right time and hide at the right time without replaying the simulation. In a live session the same
knowledge is the `actors.add` and `actors.remove` stream. A parked vehicle is special: its record is sent once when it
enters the parking region, with a little extra margin, and the frame block never contains it.

![ATRK v1 file layout, frame block and the 52, 44 and 72 byte records](/diagrams/exB-atrk-layout.svg)

*The ATRK v1 record layout. A file is a JSON header and an offset table followed by fixed blocks; each frame block
holds 52-byte vehicles, 44-byte walkers, one signal byte per junction and 72-byte train cars. Look at the three record
cards: every field is at a stated offset, so a reader in Node, Python or the browser parses the same bytes, and a new
field must be added deliberately. The frame block is also the blob of a live `render.state`.*

Coordinates are the tiles' frame: metres, x east, y up, z south. The API is ENU: x east, y north, z up. Unreal takes
`(x, z, y) * 100` cm and a reordered quaternion. Those conversions are explicit because a silent axis change is a
dataset bug that is hard to see in a preview.

## What the record does not guarantee

The record guarantees identity, class and pose. It does not guarantee visibility. A label's pixel box and occlusion
ratio come from the renderer's visibility pass, and they differ between renderers. A renderer that does not serve
instance or labels yields no labels for that sensor group; the capture is rejected rather than guessed. A label below
the camera's `min_pixels` is omitted, not destroyed. An ambient actor appears with `actor_id: 0`, so it is measurable
but not addressable.

The vehicle class is name-based. Only the literal kinds `bus` and `minibus` map to the bus class; the MTA kinds are
named `mtaxd60`, `mtalfsa` and so on, so they fall through to `car` unless a renderer labels them differently. That is
a fact about the classifier, not a recommendation to infer a bus from its size. The class table and the label rules are
in [Ground truth](/explanation/ground-truth); the bytes are in [Actor tracks](/reference/actor-tracks).

## Alternatives and trade-offs

Keeping an engine-native actor per renderer would let each renderer optimize its own scene graph. It would also make
the actor's identity and pose a property of that renderer, break replay without the engine, and make cross-renderer
checks meaningless. The shared record is the cost of portability.

Writing a full scene snapshot per frame would be simpler to consume and much larger. A fixed block with a static header
is the compromise: the static fields are sent once, and the per-frame block is small enough to stream every tick.

Making the core animate the walker skeleton would remove the renderer's clip choices and make the record much larger.
Exporting gait parameters instead keeps the core free of skinning and lets each renderer use its own clips, at the cost
of a renderer having to understand the phase and pace contract.

## Where to go next

The field-level layout is in [Actor tracks](/reference/actor-tracks); the spawn and control surface is in
[The Python API actors reference](/reference/python-api/actors). For a task, read
[How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle) or
[How to control walkers](/how-to/control-walkers).
