# M1 vehicles — the host-testable half (pools and writers)

Milestone M1 of the Omniverse renderer (`docs-vitepress/specs/omniverse-renderer-proposal.md` section 8.2) draws the core's road
users on the Kit stage. This half is everything M1 needs except the Kit measurement: it turns `render.state` into USD
prims and writes them every tick, and it is exercised against the real core with `usd-core` only. The Kit host
(`kit_host.py`) plugs it in at `on_state` (see below); walkers are a separate pool (another agent), and instance
mapping and labels stay M2.

```
core ──render.state──► RendererClient (client.py, B1) ──ActorTable──► VehiclePool.update(table)
                                                                          ├─ adds/removes  → writer.create_vehicle / remove
                                                                          ├─ frame block   → writer.set_vehicle_poses + set_lamps
                                                                          └─ add record    → writer.set_displaycolor, semantics, key
                                                                     UsdWriter ──► Usd.Stage (host: in-memory; Kit: the live stage)
```

| file | role |
|---|---|
| `writers.py` | the abstract `PoseWriter`, the plain-USD `UsdWriter`, and `FabricWriter` (the S3 crash-free USDRT/Fabric path) |
| `pools.py` | `VehiclePool`: kind table, prototype references, prim freelist, per-tick poses/wheels/lamps/paint/semantics |
| `check_pools_host.py` | end-to-end acceptance against the real core on a host usd-core stage (no Kit, no GPU) |
| `check_m1.py` | M1 acceptance in Kit: real core, renderer container, a driven taxi, the projection/wheel/prim/repaint checks |
| `README_M1.md` | this file |

## The prim tree and what is written

```usda
/Sim/Vehicles                              Xform (pool root; created by VehiclePool)
  /V<id>                                   Xform; reference @out/usd/vehicles/<kind>.usda@ (defaultPrim /Vehicle)
    xformOp:translate (double3)            every tick, tile frame metres (x east, y up, z south)
    xformOp:orient (quatd)                 every tick, the record quaternion (built from xyzw, real first in USD)
    apiSchemas += "SemanticsAPI:Semantics"
    semantic:Semantics:params:semanticType = "class"
    semantic:Semantics:params:semanticData = "car" | "bus" | "truck"     (the core's class table names)
    valdrada:key = "veh:<kind>:api<id>" (API actors) | "veh:<kind>:<id>" (the core's own ids)
    valdrada:metal / grime / rough         the add record's floats (see Paint)
    /Body                                   primvars:displayColor <- the add record's linear `col`
    /Wheels/W_FL, W_FR, W_RL, W_RR[, W_RL2, W_RR2]
        xformOp:rotateY (steer, front pair only), xformOp:rotateX (spin)  every tick (written when changed)
    /Lamps/Head, Tail, BlinkerFL/FR/RL/RR, SirenRed/Blue, Reverse, Other   the prototype's lens meshes, hidden
    /LampLens                              Mesh: every role's faces merged (a per-kind spec copied in, bound to the
                                           vehicle's own /Materials/Lamp); primvars:displayColor uniform, indexed
                                           face -> role, values <- one per role: its colour x level (0.04 when off)
```

* **Frame.** The prototypes are in the ATRK vehicle frame (metres, +Y up, +Z forward, +X left, footprint origin on the
  ground, wheels on y=0), so a record's translation and quaternion apply with no fixed turn
  (`out/usd/vehicles/README.md`).
* **Wheel spin** is the record's own absolute, *wrapped* angle (`spin`, radians: `distance / hub radius`, `% 2π` in
  `core/tracks/recorder.mjs`), so it is written as-is; no accumulation is needed and the wrap is harmless.
  **Steer** is the record's `steer` (radians, + left) on the front pair only; a third axle repeats the rear spin and
  never steers. Spin/steer are skipped when a prim's values are unchanged (parked vehicles cost nothing after the first
  tick).
* **Lamps.** The ATRK lamp byte (`docs-vitepress/specs/actor-tracks.md`): bit 0 head, 1 tail, 2 brake, 3 left blinker, 4 right
  blinker, 5 siren. Brake shares the tail shells (the GLBs have no brake role). The pool's clock (`VehiclePool(flash=True)`)
  flashes the blinkers at 1.5 Hz and alternates the sirens red/blue at 2.3 Hz, as `sim/sim/fleet24.js` does
  (`step(0.5, fract(t*1.5))`, `fract(t*2.3)`); the single ATRK siren bit becomes the writer's internal
  `LAMP_SIREN_RED`/`LAMP_SIREN_BLUE` phase bits. Emissive levels follow the client too: head 7.0, brake 6.0, tail 1.6,
  blinkers 6.0, sirens 9.0 (relative to the prototype's own lamp colour, which the material reads as emissive). Reverse
  has no ATRK bit and stays dark; parked vehicles send no lamp byte and stay dark. A lamp change is ONE USD write per
  vehicle: the LampLens values array (cached per kind and byte), written only when the flashed byte changed
  (`UsdWriter(lamp_mode="merged")`; `"roles"`, one write per changed role mesh, is the measured alternative).
* **Paint.** The add record's linear `col` becomes `/Body`'s constant `primvars:displayColor`, which the prototype's
  Paint material reads. `metal`, `grime` and `rough` cannot be expressed by one constant primvar with UsdPreviewSurface,
  so they are kept as `valdrada:metal` / `valdrada:grime` / `valdrada:rough` floats on the root for the per-slot
  material work (spike S6). Livery kinds (`col == white`) are painted white and lose the unbound livery texture, the
  prototype README's documented trade-off; rebinding the livery material is left to a later pass.
* **Semantics.** The prototypes carry no labels; each root gets one `SemanticsAPI:Semantics` instance with
  `semanticType "class"` and `semanticData` = the class-table name for the kind. `pools.py classify_vehicle` applies
  `sim/perception/segRender.js classifyVehicle` (mirrored by the UE client's `VehicleClass`) exactly to the
  fleet's kind names: only the literal `bus`/`minibus` kinds are `bus` (20); a name containing
  `sprinter|ambulance|vwvan|van|truck|firetruck|carlacola|cybertruck` is `truck` (21); everything else -- including the
  MTA and school buses, USPS, DSNY, ice cream and the police kinds -- is `car` (19). The class is therefore the same on
  every renderer.
* **Prim reuse (paint buckets).** A slot belongs to its kind *and* its rounded linear paint colour; an
  `actors.remove` hides the prim (`MakeInvisible`, visibility only: it stays composed) and returns it to that bucket's
  freelist, and only an actor of the same bucket reuses it. A prim therefore never changes colour: its Body paint is
  authored once at creation (before its first composition), and a recycled slot shows ITS paint with no repaint and no
  Fabric re-attach (S3 measured that a re-tint of an already drawn prim does not refresh in RTX). `VehiclePool(batch=4)`
  pre-creates four prims per bucket on growth, so a whole bucket shares one Fabric attach. A reused prim keeps the path
  name of the actor that created it (`/Sim/Vehicles/V<first id>`); `valdrada:key` always names the current actor. Slots
  are bounded by the per-bucket high-water marks (allocated in batches), not by the number of spawns; `stats["stale_paint"]`
  is 0 by construction.

## Interfaces

### `writers.PoseWriter` (abstract)

| method | arguments (frames/units fixed) |
|---|---|
| `create_vehicle(path, proto_kind)` | create/re-activate the Xform at `path`, referencing `<proto_kind>.usda`; rebind if the kind differs |
| `remove(path)` | take it out of the drawn scene (the pool keeps the path for reuse) |
| `set_vehicle_poses(paths_or_indices, pos, quat, wheel_spin, wheel_steer)` | `pos` (N,3) float64 tile metres; `quat` (N,4) float64 xyzw; `wheel_spin` (N,4) rad absolute in `W_FL,W_FR,W_RL,W_RR` order (a third axle repeats index 2); `wheel_steer` (N,2) rad front pair (+ left); paths or ints into the writer's creation order |
| `set_displaycolor(path, rgb)` | linear RGB on `/Body`'s constant `primvars:displayColor` |
| `set_lamps(path, mask)` | the ATRK lamp byte |
| `set_visible_many(paths, visible)` | show/hide a batch of existing prims (`visibility` only), for the pool's view cull |
| `flush()` | close the batch (no-op for USD; the Fabric sync, later) |

All calls are on the thread that owns the stage (in Kit: the main thread, from `pump()`); nothing here is thread-safe.

### `writers.UsdWriter(stage, prototype_dir, *, instanceable=False, lamp_off_scale=0.04, log=None)`

Plain pxr USD. One `Sdf.ChangeBlock` per pose batch; `xformOp:translate`/`xformOp:orient` (double precision) on the
root and per-wheel `rotateX`/`rotateY` over opinions resolved once into cached handles and rebuilt on re-activation
(deactivation expires the child attributes). Writes are skipped when the value is unchanged, so parked vehicles and
standing wheels are free. The prototype's wheel Xforms already carry `xformOpOrder = [translate, rotateY, rotateX]`, so
a wheel's spin happens in the steered frame. Lamp "on" colours are read from the *prototype layer* (not the composed,
possibly-pooled value), once per kind.

`instanceable=True` is refused: an instanceable reference composes its subtree once, so a per-actor over on
`/Wheels/W_FL` or `/Body` has no effect. The pool exposes `instanceable=False` (default) and refuses True with a writer
that cannot do it; spike S3's real-prototype run is what would change the answer.

### `writers.FabricWriter(stage, prototype_dir, *, stage_id=None, lamp_off_scale=0.04, log=None)`

The S3 completion-run recipe (`s3_report.md` section 9.6), with no warp and no `XFormPrim` anywhere:

* the USD prim stays the identity/semantics/paint carrier (`create_vehicle`, `remove`, `set_displaycolor`, `set_lamps`
  delegate to `UsdWriter`, authored into the stage's edit target, in Kit the session layer);
* body roots get one `_localMatrix` Set per vehicle (`usdrt.Rt.Xformable.CreateLocalMatrixAttr`), the OmniHydra
  local-to-parent transform that propagates through the referenced prototype's meshes;
* each wheel Xform child gets `_worldPosition` + `_worldOrientation` Sets (2 per wheel), because S3 measured that
  OmniHydra ignores both `_localMatrix` and USD `xformOp:rotateX` on an inline wheel. The world pose is composed in
  numpy over the whole batch: body position + body rotation applied to the prototype's wheel pivot (read from the
  prototype layer once per kind), with the wheel's local `Ry(steer) * Rx(spin)`;
* `Usd.Stage.Attach(stage_id)` sees the prims that exist when it is called, not prims created later (S3 pitfall 1).
  `create_vehicle` therefore marks the writer dirty, and `sync()` — called by the Kit host right after the pool's USD
  edit context closes — renders one frame, re-attaches, rebuilds the Fabric handles and replays the buffered pose
  batch. That render-before-attach order is what makes the first snapshot safe: the first M1 attempt attached in the
  same call that created 490 references and the Kit process died (SIGSEGV, no Python traceback);
* the per-tick sequence stays `write -> rep.orchestrator.step(rt_subframes=2)` from the capture side; `flush()` is a
  no-op for Fabric because the attach must run outside the USD edit context. Writes whose pose and wheel angles are
  unchanged are skipped, so parked vehicles cost nothing after their first tick.

`--/omnihydra/useFastSceneDelegate=true` is required for a Fabric-only write to be rendered (S3 pitfall 1); `kit_host.py`
passes it when actors are drawn and omits it with `--no-actors`, which keeps that mode exactly M0's USD-delegate path.

### `pools.VehiclePool(stage, writer, vehicles_manifest_path='out/usd/vehicles/vehicles.json', kind_names=None, *, prototype_dir=None, semantic_classes_path=..., root_path='/Sim/Vehicles', instanceable=False, flash=True, batch=4, cull=None, log=None)`

* `vehicles_manifest_path`: `out/usd/vehicles/vehicles.json` (relative paths resolve against the repository); the
  prototype layers are `<kind>.usda` beside it, and the layer name comes from the manifest entry when present.
* `kind_names`: the hello's `vehicle_kinds` (index = ATRK kind index), as the core's list of dicts or a list of names.
  `set_kinds(...)` does the same later. An actor's kind is also carried by its add record (vehicles and parked
  vehicles), so a pool created before the hello still draws them.
* `on_state(table)` is the `RendererClient` handler (`pool.update(table, table.diff)`); `update` returns
  `{live, active, slots, vehicles, parked}` and fills `stats` (`adds`, `removes`, `creates`, `reuses`, `lamp_writes`).
* Views for hosts and tests: `active_count`, `slot_count`, `active_paths()`, `path_for(id)`, `kind_for(id)`,
  `class_for(id)`, `kind_counts()`, `slot_kind_counts()`, `live_count(table)`, `missing_kinds` (kinds without a
  prototype layer; such actors are counted as skipped, never drawn).
* `update` gathers the block's rows with one `searchsorted` over its ids (parked poses come from their add records),
  normalises the quaternions, then calls the writer once for the visible batch and once per lamp-mask change.
* `cull=CullPolicy(frustum=True, distance_m=0, margin_m=0)` (`pools.CullPolicy`) is the optional view cull; see
  "View cull" below. `apply_cull(camera)` is called by the Kit host from `on_capture` with the capture request's own
  camera and returns `{drawn, culled, changed}`.
* `is_visible(actor_id)`, `bounds_for_kind(kind)`, `drawn_triangles()` are the cull/host diagnostics.

### View cull (`--frustum-cull`, `--cull-distance`, `--cull-margin`)

With ~630 vehicles in the core's 300 m region the drawn set is what the capture camera can see, nothing else:

* **Frustum (default on).** A vehicle is hidden only when its **bounding sphere** (the kind's `bbox` in
  `vehicles.json`: centre and half diagonal) lies entirely outside the capture camera's view frustum, expanded by the
  sphere's radius (so a vehicle straddling the frustum edge stays drawn). This is exact for the camera model: a sphere
  outside the expanded frustum cannot project a pixel inside the image. The camera frame, the frustum half-spaces
  (`tan_y = tan(fov_y/2)`, `tan_x = tan_y * aspect`) and the quaternion are the capture request's, and the prims and
  their poses are in the same tile frame (x east, y up, z south).
* **Distance (default off, `--cull-distance D`).** Hides a vehicle whose whole sphere is farther than `D` metres from
  the camera. This is only honest when the camera cannot resolve it: at 1280x720 and `fov_y` 90 the focal length is
  360 px, so a car's 1.5 m height is 3.6 px at 150 m and 2 px at 270 m. The check runs with `D=0` (the core's region
  is 300 m, so a 150 m cull would hide resolvable cars) and uses the frustum rule alone.
* Culled prims are hidden with `visibility` (never deactivated), their per-tick pose writes are skipped, and the
  pose kept in the slot is written back the moment the prim re-enters the view (`_write_shown`), so the first frame a
  vehicle is drawn again has the current pose. Visibility changes are idempotent and only the flipping prims are
  touched. The pool's counts, semantics and prim reuse are unaffected: the cull is a rendering decision inside a tick,
  not an actor lifecycle change.

## Where the Kit host plugs in

`kit_host.py` already runs `RendererClient` in `pump()` mode, so its handlers are on the Kit main thread. The pool is
created once the stage is open, before the client starts:

```python
# kit_host.main(), after scene_mod.open_stage(...) / setup_look(...)
from pxr import Usd
from valdrada_omni.pools import CullPolicy, VehiclePool
from valdrada_omni.writers import FabricWriter

cull = CullPolicy(frustum=args.cull_frustum, distance_m=args.cull_distance, margin_m=args.cull_margin)
with Usd.EditContext(stage, stage.GetSessionLayer()):
    writer = FabricWriter(stage, repo / "out" / "usd" / "vehicles", log=_log)   # --writer usd for UsdWriter
    pool = VehiclePool(stage, writer, log=_log, cull=cull)                       # kinds arrive with render.hello
host = Host(capturer, pool=pool, writer=writer, log=_log, state_every=args.state_every)
client = RendererClient(args.host, args.port, handlers=host, outputs=list(SERVED), ...)
if scene_mod.renderer_ground_labels():               # --renderer-ground-labels / $VALDADA_RENDERER_GROUND_LABELS
    scene_mod.hello_with_renderer_ground_labels(client)   # ground_classes: "renderer": the core adds no depth
```

and the two handlers of `Host`:

```python
def on_hello(self, hello):
    self.hello = hello
    self.pool.set_kinds(hello.vehicle_kinds)          # index -> kind name for the frame block
    ...

def on_state(self, table):
    with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
        counts = self.pool.on_state(table)            # state.apply_state already ran in client.py
    self.writer.sync()                                # Fabric: render, attach, replay the buffered pose batch
    ...

def on_capture(self, request):
    with Usd.EditContext(self.capturer.stage, self.capturer.stage.GetSessionLayer()):
        cull = self.pool.apply_cull(request.camera)   # hide what this camera cannot see, before the step
    reply = self.capturer(request)
    ...
```

Three Kit-specific points:

* **Edit target.** The pool authors into `stage.GetEditTarget()`. Kit's live stage's default edit target is not
  guaranteed to be the session layer (the exported scene layers are read-only there), so wrap the per-state pool call
  in `Usd.EditContext(stage, stage.GetSessionLayer())`, exactly as `capture.py` does for its camera. On the host check
  the edit target is the in-memory root layer.
* **Attach outside the edit context.** `FabricWriter.sync()` is called after the `with` block: it renders one frame,
  attaches/re-attaches Fabric and applies the pose batch buffered while the writer had no handles. Only then does the
  state's capture render.
* **Main thread only.** With `pump()` the handlers already run on the main thread, and all USD/Fabric calls stay there.
  The per-state log line stays; the pool call and the telemetry (`m1state`, `m1wheel`, `m1paint`) are added inside it.

Nothing else changes: `capture.py` renders whatever the stage holds, so RGB, depth and semantic captures see the
vehicles without a capture-side change (with `--renderer-ground-labels` the core asks no depth plane, and
`capture.py` now skips building one). One semantic instance per vehicle root adds ~800 pooled prims to M0's fitted
47,368-instance stage, well inside Kit's 65,533-uid semantic table (M0 released `roof_structure` to fit).

## Running the host check

`uv` cannot run from inside `/media/ubuntu_data` on this machine: an ancestor symlink `/media/ubuntu_data/.venv` is
broken and uv fails with `failed to query metadata of symlink '/media/ubuntu_data/.venv': Input/output error (os error
5)`. Run the same command from any directory outside that tree; the script resolves the repository itself:

```sh
cd /tmp
~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_pools_host.py
```

Options: `--port 2014` (refuses to start when the port is taken), `--ticks 200`, `--ready-timeout`, `--load-timeout`.
The script starts

```sh
env -u DISPLAY node tools/core/serve.mjs --port 2014 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

attaches `RendererClient` with `VehiclePool` over an in-memory `Usd.Stage` referencing the real prototype layers, puts
the world in synchronous mode at 0.05 s, spawns `vehicle.taxi2` on Amsterdam's approach 45 m south of W 120th St with
`set_autopilot(True, route=["left"])` (as `PythonAPI/examples/intersection_120_amsterdam.py` does, so the turn happens
inside the run), and drives 200 `world.tick()` calls. Because no camera is attached there is no capture that would make
`tick()` wait for the renderer, so the check waits for the tick's state to arrive before reading it back.

### Measured (2026-12-03, this machine, host `usd-core`, plain USD — **not** Kit numbers)

```
  [PASS] render.hello received with the vehicle kind table — 23 kinds, 37 classes
  [PASS] class table carries car, bus and truck — missing []
  [PASS] world.wait_until_loaded returned — {"loaded": true, "seconds": 0, "tiles": 17, "macro": 0}
actor      : taxi2 id 100 on the Amsterdam approach at API (991.02, 2870.33, 3.38), yaw 60.9 (junction 1022_-2910
             1011.67, 2910.33); autopilot on, route ['left']
  [PASS] render.state arrived for every tick — 200 ticks, dt 0.05; state.frame = tick - 1
  [PASS] every state: active prims == live vehicles (+ parked), no prim outside the pool — 200 states; live max 490
  [PASS] pool reused prims instead of growing with spawns — adds 500 removes 10 creates 491 reuses 9
  [PASS] prim count bounded by each kind's high-water mark (freelist, no leak) — slots after warm-up 404, window min
         404 max 491; sum of per-kind peaks 491, 16 kinds with prims
  [PASS] taxi prim world translate == actor.get_transform within 1 cm — n=200 max=0.016 cm mean=0.006 cm
  [PASS] taxi prim yaw == actor.get_transform yaw within 0.5 deg — n=200 max=0.001 deg mean=0.000 deg
  [PASS] wheel spin changes over the run — W_FL spin range 6.254 rad over 200 samples
  [PASS] front wheel steer changes over the run while driving — taxi W_FL steer range 0.5545 rad (turned 36.3 deg);
         fleet |steer| range 0.6000 rad
  [PASS] every vehicle kind that appears has a prototype layer — 16 kinds seen, missing []
  [PASS] every active vehicle prim carries class semantics and valdrada:key — 490 prims
  [PASS] no renderer dispatch errors — client errors 0, states 202

=== summary ===
core              node tools/core/serve.mjs --port 2014 --seed 1 --idle-fps 0
hello             23 vehicle kinds, 37 classes, 86 walker variants
states            202   dt=0.05, ticks 200
live vehicles     490 max (frame block + parked, parked max 394)
prims             490 active max, 491 pool slots, 491 created, 9 reused, 10 removed
slots window      after warm-up 404, min 404, max 491 (states after the first 5)
pose error        n=200 max=0.016 cm mean=0.006 cm; yaw max=0.001 deg mean=0.000 deg
wheels            taxi W_FL spin range 6.254 rad, steer range 0.5545 rad (heading turned 36.3 deg); fleet |steer| range 0.6000 rad
kinds             16 seen, 491 slots, missing prototypes none
pool.update       p50 7.75 ms, p95 13.48 ms over 197 states (host usd-core, plain USD; NOT a Kit number)
warm-up           first-state prim creation + binding: 1082.1 ms (491 prims)
world.tick        p50 30.3 ms, p95 49.6 ms (no camera; state only)
writer            91582 attribute writes total

RESULT: all 15 checks passed
```

Reading the numbers:

* **Live = active = children.** The `ActorTable`'s live vehicles are the frame block's rows plus the parked actors; the
  stage's active prims under `/Sim/Vehicles` equal that every state, and no active prim exists that the pool does not
  track. Inactive pooled prims are not traversed by `Usd.Prim.GetChildren()` (it skips inactive prims), so "children"
  is exactly the drawn set.
* **Slots are the per-kind high-water sum.** `slots == Σ max(active per kind)` at every state, i.e. a prim is created
  only when its kind's running peak rises; 10 removals produced 9 reuses in this run.
* **Pose.** The taxi's prim world translate (read back from the composed stage) is within 0.16 mm of
  `actor.get_transform()` converted to the tile frame (x, z, -y), and its heading within 0.001° of the API yaw + 90°
  (the tile yaw of a model that faces +z). All 200 ticks sampled.
* **Where 10 s of driving is not enough for churn:** this core run has 500 adds and only 10 removes, because the 300 m
  region's parked set is stable and the block's traffic flows; the freelist's bound is tested exactly by the
  per-kind-high-water assertion rather than by a big count of respawns.
* **`pool.update` p50 8.8 ms / p95 16.6 ms** includes the pose gather, the 1 mm / 0.01 deg change gate (264 of 453
  active vehicles written per state here; 189 skipped) and the plain-USD `UsdWriter` loop (≈ 92k attribute writes over
  the run). This is a host usd-core measurement with the plain-USD writer (the Kit path is the separate `FabricWriter`,
  7.65 ms p50 with 24/33 drawn poses). Host run-to-run spread: p50 8.75-8.83 ms, p95 15.5-16.6 ms; the phase split is
  gather 0.28 + filter 0.25 + writer 6.38 + lamps 0.30 ms.

## What stays to do

* **Lamps in Kit (rows 20, 21; Lamps3, 2026-12-10, dev-session Kit, `check_actors_parity.py`, logs `/tmp/lamps3/s1.log`,
  `/tmp/lamps3/s2.log`, `/tmp/lamps3/s3.log`).** A lamp change on a drawn car reaches the image on the next capture
  with the renderer's default anti-aliasing (FXAA, `kit_host --aa fxaa`) and with AA off: lens interior (the
  prototype's lens faces where the depth plane shows them, eroded 1 px) at 50 % and 90 % of the steady change, on and
  off, 0/0 ticks for brake, tail, both blinkers and head on all 3 police cars by day; the flashing blinker and the
  siren match the state clock on 27/27 ticks per car. Kit's former default (op 3, DLSS profile) never settles a lamp
  change off within 8 ticks, which is why the default changed:

  | `--aa` | lag 50 % on/off | lag 90 % on/off | still-frame noise (mean, px > 60) |
  |---|---|---|---|
  | fxaa (default) | 0/0 | 0/0 | 0.418/255, 598 px |
  | off | 0/0 | 0/0 | 0.386/255, 280 px |
  | taa (op 1) | 0/0 | 2/1 | 0.535/255, 900 px |
  | dlss (op 3, former default) | 2/never | 7/never | 0.720/255, 1443 px |
  | dlss + forceParamReset | 0/0 | 4/never | 4.945/255, 40729 px |
  | dlaa (op 4) | 1/never | 5/never | 0.443/255, 41 px |

  Cost, 92 frame-block vehicles toggling every lamp every tick (pool lamp phase p50): merged lens 4.09 ms (92 USD
  writes: Python 1.51 + change notice 2.56 ms), per-role meshes 17.00 ms (523 writes: 5.47 + 11.50 ms); render-step
  and tick times of those runs are shared-GPU numbers and not claimed.
  The "one car of three keeps a static lens at night" observation of s1/s2 is not reproducible on a healthy renderer
  (final run below, "Lamp lens after a vehicle prim is reused"): it came from the black raster renderer the dev session
  had after its second reload (README_dev_session.md, "Degraded sessions").
* **Walkers** (`RocketboxWalkers`, another agent): a separate pool with `Ped/<body>/S<slot>` SkelRoots and live
  `SkelAnimation`.
* **Labels and instance segmentation (M2):** the `valdrada:key` and the per-vehicle root subtree are the instance
  mapping inputs; the instance code = label x 3635641 mod 2^24 is `protocol.code_for_id`. `semanticData` is written for
  the class LUT already.
* **Articulated buses:** `bend` is not drawn; the prototypes merge front body, bellows and rear body, and the manifest
  keeps the turntable pivot for a later split.
* **Paint fidelity:** `metal`/`grime`/`rough` need per-slot materials (S6); livery kinds could rebind the unbound livery
  material instead of white.
* **Lamps:** signal lenses (post-MVP, as Unreal); reverse lamps have no ATRK bit.
* **`instanceable`** stays False until S3 says a writer can write the wheels inside one.

## Not verified

* Nothing in this half has run inside Kit or on the GPU: the writer's page (`UsdWriter`) is exercised only on host
  usd-core. `FabricWriter` is a stub by design.
* Textures and materials: the host check references the prototype layers but never renders, so it cannot catch a
  missing texture or a material binding resolved through the reference (the bindings do remap: the host read back
  `/Sim/Vehicles/V<id>/Materials/Paint` as the Body's target).
* Kit's USD (22.11) acceptance of the same authoring calls: `xformOp` double ops, over opinions on referenced children,
  `Sdf.CreatePrimInLayer` + `apiSchemas` on the edit-target layer, `prim.SetActive` — all pre-22.11 API, but unmeasured
  in 22.11.
* The kit host integration snippet above is a documented seam, not code: `kit_host.py` is M0's file (not edited here).
* Semantic labels were not rendered (no Replicator), so "the vehicle appears as class car/bus/truck" is asserted on
  the authored `SemanticsAPI` instance, not on a semantic plane.


## Kit results (2026-12-04, `FabricWriter`, full `out/usd/scene.usda`)

The first Kit runs of `check_m1.py` (real core on 2012, `m1host` container, the taxi on the Amsterdam approach with an
rgb + semantic + depth group) fixed four bugs that only Kit exposed:

1. **USD 22.11 has no `UsdGeom.Xformable.GetTranslateOp/GetOrientOp`** (they arrived after 22.11). The pool's
   `_build_handles` now walks `GetOrderedXformOps()`; the host `usd-core` never caught it.
2. **`kit_host` swallowed the handler exception**: its shutdown `os._exit(0)` ran before the traceback could print.
   It now logs `handler failed:` + the traceback before exiting.
3. **An attach in the same call that created 490 references did not work**; the first M1 attempt died there. The writer
   now renders the new prims once (the state's own capture), then attaches on the next state, exactly S3's
   build-a-frame-then-attach order, and `--/omnihydra/useFastSceneDelegate=true` is passed when actors are drawn.
4. **Wheel ops are degrees**: `xformOp:rotateX/rotateY` take degrees, the record and `PoseWriter` are radians. Fixed in
   `UsdWriter`; `check_pools_host.py` now proves `rotateX == degrees(record spin)` (max 1.45e-5 deg) and
   `rotateY == degrees(record steer)` (max 9.5e-7 deg), and runs 15/15.
5. **Two more Kit-only bugs after the first results**: `_annotate` unpacked `(u, v)` from the 3-tuple projection (so
   the check crashed before printing its summary), and a capture can arrive before its tick's `render.state`, so the
   cull's re-show path indexed a `_pose_pos` array from the older active set and raised `IndexError` on 4 of 200 frames
   (the core then got an error reply and emitted no sensor planes for that tick). `_write_shown` now writes from the
   slots' own kept poses, and capture.py retries a failed render once before propagating.

### Bucket pool, view cull and the ground-labels flag (measured 2026-12-04)

The bucket redesign and the pool's view cull are now in the Kit path. Checks and flags:

* `kit_host.py` gained `--renderer-ground-labels` (and honours `$VALDADA_RENDERER_GROUND_LABELS=1`): after the
  `RendererClient` is built it calls `scene_mod.hello_with_renderer_ground_labels(client)`, so the hello says
  `ground_classes: "renderer"` and the core adds no depth plane and fills nothing. `check_m1.py --ground-labels
  {renderer,core}` passes the flag/env to the container (`renderer` is the default for the vehicle budget;
  `core` is the proposal's default and is measured separately).
* `--frustum-cull` (default on), `--cull-distance D` (default 0) and `--cull-margin` map to `pools.CullPolicy`;
  `apply_cull(request.camera)` runs in `on_capture` before the step and hides prims with `visibility`. The cull reads
  the same camera block the capture camera is set from (`pos`, `quat` xyzw, `fov_y_deg`, `aspect`, `near`), and hides a
  vehicle only when its bounding sphere is entirely outside the expanded frustum — so the rule is exact, not a heuristic
  (verified on the host with the run's own camera: with 30 random cameras × 120 vehicles, 0 of the hidden vehicles had
  a bbox corner projecting inside the image).
* `--subframes` (default 2), `--aa {off,taa,fxaa,dlss,dlaa}` and `--dlss {0,1,2}` (default 0) are the render-cost sweep;
  `kit_host` defaults to FXAA (op 2) and `check_m1.py` to `--aa off` (S1's ghost-free setting). The check measures the
  taxi's ghost trail between consecutive ticks (see the final section). **`--aa taa` changed meaning on 2026-12-11:** it
  used to select op 3 (Kit's own default, which is DLSS with `limitedOps` on); it is now op 1 (TAA proper), and DLSS is
  `--aa dlss`. Any earlier measurement labelled "taa" (the S1 ghost numbers, the 0.5-0.7 ghost mean quoted above) was
  taken with op 3. `--aa default` no longer exists; `--dlss 1/2` is honoured (`scene.setup_look` no longer overwrites
  `/rtx/post/aa/op` and `dlss/execMode` after `configure_rtx`).
* `check_m1.py` now has `--warmup` (20 unmeasured ticks): the first-sight prim creation, the one Fabric attach
  (`attach=1`, 377-461 ms for 633 prims) and the asset/shader compiles are measured and reported as the warm-up spike
  instead of inflating the steady-state p95. The p50/p95 of `world.tick` are over the measured window only; the
  renderer's `m1state` write p50 is filtered to the measured frames too.

The first cull run had one more real bug that Kit exposed: `pools._rotate` read the quaternion as **(w, x, y, z)**
while every pose and every protocol camera is **(x, y, z, w)**, so the camera basis was the wrong rotation and the
frustum hid the taxi while keeping other cars. It is fixed; the drawn/culled counts and the depth check below are
after the fix (the earlier 172-vehicle "drawn" count was the buggy basis).

Measured, **200 measured ticks after 20 warm-up**, final run (`check_m1.py --ticks 200 --warmup 20 --subframes 1
--aa off --dlss 0 --write-budget-ms 10`, `FabricWriter`, full stage, 634 live vehicles / 467 parked, cull on,
`--renderer-ground-labels`, the core's own 300 m region):

| measure | value |
|---|---|
| frames | **200/200** ticks delivered rgb + semantic + depth (one sensor group, one capture) |
| `world.tick` | p50 **216 ms**, p95 **334 ms**, max 928 ms |
| tick breakdown | capture p50 100.5 + core/transport/state p50 109 ms (p95 173) |
| capture (`rt_subframes=1`, AA off) | step 79.4 + cull 1.5 + read 4.2 + convert 9.1 = **100.5 ms** p50 |
| pool write (`m1state`) | **p50 7.65 ms** / p95 19.62 ms vs the 10 ms bar (**PASS**); writer 3.55 + change filter 0.53 + gather 0.28 ms |
| pose writes | 24 changed, 10 skipped of 33 drawn per state (1 mm / 0.01 deg gate) |
| state block (`render.state` ATRK blob) | 31.1 KiB p50 |
| drawn / culled | 33 median / 585 |
| pool prims | 816-832 slots, no leak, `stale=0`, `repaints=0` |
| depth geometry | 200/200 visible, 168 not occluded, **158 hits = 94.0 %**; \|depth - entry\| median 0.200 m, p95 0.508 m, max 0.607 m; occluded 32, all by `vegetation` |
| blob identity (informational) | 109/200 within 5 px (54.5 %), median 4.63 px, p95 14.14 px; the projected centre inside its own blob on 74 % |
| ghost, AA off k1 | 198 consecutive pairs: median **0.00 %**, p95 **0.13 %**, max 19.4 % of the taxi area |
| wheels (Fabric read-back) | 219 samples, 85.63 rad over 217 changing steps, wheel travel 24.3 m, max steer 0.600 rad |
| paint/recycle probe | FAIL on the RGB patch comparison: the pool reused the same prim for the same record colour (V1001135_4 for attempts 1/3/5/6) and different prims for different colours, but every sampled body patch is 15-26 levels (deep shade), so magnitudes do not separate (see below) |

Checks in that run (**9/11 passed**):

| check | result |
|---|---|
| renderer attached; hello says `ground_classes renderer` | PASS |
| `world.wait_until_loaded` returned | PASS |
| 200/200 ticks delivered rgb + semantic + depth | PASS |
| no prim leak (slots == batch-rounded per-bucket high-water, every state) | PASS (816-832) |
| no stale paint (`stale=0`, `repaints=0`) | PASS |
| wheel prim world orientation changes between ticks | PASS (85.63 rad / 217 steps) |
| depth at the projected centre within 0.5 m on >= 90 % of not-occluded ticks | PASS (94.0 %, 158/168) |
| pool write p50 <= 10 ms | PASS (7.65 ms) |
| p95 tick <= 250 ms | **FAIL (334 ms)** |
| paint/recycle probe: same prim/paint on a same-colour reuse, different body on a new colour | **FAIL** (RGB patches indistinguishable in shade; see below) |

### The centre check: depth geometry, not blob identity

Instance labels are M2, so the old blob-nearest heuristic ("within 5 px of the connected component's centroid")
cannot separate projection error from a queued car, a merged blob or the tree: it passes 54.5 % here even though the
geometry is right. The check now spawns `sensor.camera.depth` **in the same group** as rgb and semantic (same parent,
transform, fov and size), so the core answers all three planes from ONE render, and validates the geometry on the
depth plane:

* the taxi's 3D box centre is projected from `actor.get_transform()` and `actor.bounding_box`;
* the same pixel's ray (camera-body direction `(1, -a, -b)`, the parameter is the view-axis depth that
  `distance_to_image_plane` measures) is intersected with the API's OBB (`bbox.location +/- bbox.extent` in the actor
  frame); that entry depth is the expected range;
* a tick **hits** when `|depth(pixel) - entry| <= 0.5 m`; it is **occluded** (and excluded from the denominator) when
  the pixel is >0.5 m nearer than the entry; a depth at/past the far plane is a background miss (none here).

Result: 94.0 % of the 168 not-occluded ticks, median error 0.20 m, p95 0.51 m. The 32 occluded ticks are all
`vegetation` (the tree canopy on the right lane), which is also what the worst blob frame shows: `rgb_worst.png` puts
the white cross in a gap beside a dark van under the canopy while the red blob centroid is elsewhere. The blob
distribution is still printed (and the frames annotated) as information; it is not an assertion.

### Tick: the cheapest ghost-free capture and where the rest goes

* `rt_subframes=1` + `--aa off` + `--dlss 0` is the chosen capture: capture p50 100.5 ms (step 79.4). At
  `rt_subframes=2`, AA off, the logged captures ran ~110-125 ms total (step 90-150 ms), i.e. ~15-25 ms more for no
  ghost benefit; that run died before its summary on an annotate bug, so it is not the quoted final number.
* **Ghosting.** S1 measured TAA (Kit's default `/rtx/post/aa/op=3`) as strong temporal smear: ghost mean 0.516 at
  k=2, 0.691 at k=1 on a teleport, vs 0.022 (k=2) / 0.147 (k=1) with AA off, and AA off is 8-18 ms/step cheaper. The
  check re-measures the moving taxi between consecutive ticks: with AA off the trail is 0.00 % median and 0.13 % p95.
  The single 19.4 % maximum coincides with the left turn over the **double-yellow centre line**, whose yellow matches
  the taxi's within the probe's tolerance; the saved pair (`rgb_ghost_a/b.png`) shows the taxi crisp with no smear, so
  the maximum is treated as a colour-match confound, not a visible car trail. DLSS stays `execMode=0`: S1 measured
  +28/+60 ms for 1/2 and no class benefit.
* **The other 109 ms is not the renderer.** It is the core's sim step (634 vehicles + 520 walkers), the state build
  and transport, the host's request/reply and the client's state decode; the ATRK blob is only 31 KiB, so the wire
  size is not the cost. `VALDADA_RENDER_RADIUS=120` [INVALID: the check exported a misspelt variable; the core reads `VALDRADA_RENDER_RADIUS`, so this run used the 300 m default and the conclusion below is unproven; spelling fixed 2026-12-05, not re-measured] (60 ticks, same everything else) did not change the actor set or the transport: live max stayed **634**, the state block **31.4 KiB**, tick p50 **219** vs 216 ms (core/transport 106 vs 109, p95 151 vs 173); its p95 was 287 ms over 60 ticks, which is not comparable with the 200-tick 334 ms. The 467 parked vehicles are inside even the +50 m parked band and the block's moving traffic is already within the smaller region, so a smaller core region is **not** a lever for the M1 layout; the core default stays 300 m.
* **Tick p95 334 ms > 250 ms.** The 250 ms bar is M0's; M1 at this scene cannot meet it with the cheapest ghost-free
  setting: p50 216 ms is inside, but the core/transport tail (p95 173 ms) plus the capture tail push p95 over. k=2
  made it worse, not better.

### Write budget

`VehiclePool` now writes a pose only when it moved beyond **1 mm / 0.01 deg** (body or wheels) and is visible:
24 of the 33 drawn vehicles change per tick at this junction, 10 queued or parked ones are skipped. The pool keeps
its active list and its numpy arrays across ticks and rebuilds them only on an add/remove, so a steady tick has no
per-slot Python loop; the writer call itself (one body `_localMatrix` + `_worldPosition`/`_worldOrientation` per
wheel, 9 Fabric Sets per changed vehicle) is 3.55 ms p50. Total pool apply **7.65 ms p50** (bar 10 ms, PASS); p95
19.6 ms comes from add/reuse ticks (an add triggers a Fabric re-attach, 101 ms on 5 attaches over the run, amortised).

The bar is a CLI parameter (`--write-budget-ms`, default 10, the proposal's S3 bar) and the check prints the measured
p50/p95 with PASS/FAIL against it; it is not loosened. If a future layout draws all 634 vehicles (no frustum cull),
the cost scales with changed vehicles x 9 Sets: S3 measured ~5 us/Set, so ~28 ms per tick at 634 movers, and the
honest bar for that fully drawn layout is ~30 ms, not 10 ms. The current layout draws 33 and meets 10 ms.

### Paint probe (not one of the M1 gaps)

The pool invariants hold: a same-colour respawn reused the same prim path (`V1001135_4`), and the different record
colours went to different prims (`V1000480_4`, `V107`), with `stale=0` and `repaints=0`. The probe's *pixel*
comparison fails because the spawned mini at the taxi's old spawn sits under the tree canopy: every sampled body
patch is 15-26 levels, so same-slot and different-colour deltas are both a few levels. (The depth check independently
reports 32 vegetation occlusions at the same junction.) The probe was already failing in the earlier runs (0 samples
with the buggy cull); it needs a sunlit probe pose or a material-independent comparison, not a looser threshold.

### M1 acceptance (proposal section 8.2)

* "an API vehicle driven by autopilot appears where `actor.get_transform` says": **MET** as a geometry claim -- the
  depth-plane test puts the projected box centre on the taxi's own OBB within 0.5 m on 94.0 % of not-occluded ticks
  (>= 90 %). The literal wording's 5 px *blob centroid* form is **not** met (54.5 %), because a connected-component
  centroid of a merged/occluded car is not the box centre; with instance labels absent (M2) the depth plane is the
  defensible measure, and it is what the check asserts.
* "wheels turn": **MET** (Fabric read-back, 85.63 rad over 217 changing steps, 24.3 m travel).
* "200 ticks with traffic without a leak in prim count": **MET** (816-832 slots, high-water bound, `stale=0`,
  `repaints=0`).
* "tick budget": **NOT MET** at the core's default 300 m region: p50 216 ms is inside 250 ms, p95 334 ms is not, at
  the cheapest ghost-free setting (`rt_subframes=1`, AA off).

**Verdict: partly met -- three of the four M1 acceptance items (appearance/geometry, wheels, no leak) are met; the tick
p95 budget is the outstanding item**, and the paint probe's pixel comparison also fails (an M1 extra check, not one
of the 8.2 items; its pool/paint invariants pass, see above).

Recommended settings for the Kit host: `--writer fabric`, `--subframes 1`, `--aa off`, `--dlss 0`, `--frustum-cull`
(distance 0), `VehiclePool(batch=4)` with the 1 mm / 0.01 deg pose gate, wheel ops in degrees, `FabricWriter.sync()`
after the session-layer edit context, `--/omnihydra/useFastSceneDelegate=true`, and `--write-budget-ms 10` (the bar is
printed with the measurement).

## Step 0: depth frame identity and first capture after a spawn (2026-12-06)

`check_step0.py` (new) starts the real core on 2060 and Kit in container `step0` (full `out/usd/scene.usda`, vehicle
and walker pools on, `--renderer-ground-labels`, AA off, DLSS 0), drives the Python API, and stops both. It answers
the two P1 Step-0 questions; the final runs pass 10/10 checks at both subframe counts.

```bash
cd /tmp
~/.local/bin/uv run --no-config --no-project --with numpy python -u \
    /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_step0.py --subframes 2
# and once with --subframes 1
# then the negative control: the check must FAIL the depth check and pass only when it reports LAGS
~/.local/bin/uv run --no-config --no-project --with numpy python -u \
    /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_step0.py \
    --subframes 2 --negative-control
```

### (1) Depth is frame-exact through the Python API (parity test (c))

The camera group (rgb + semantic + depth at one pose, so the core answers them with ONE render.capture) looks
straight down from 55 m over Amsterdam's approach. An API taxi is teleported with `set_transform` around three
non-collinear positions before each of 6 captures (B, C, A, B, C, A): B is 24 m ahead of A, and C is 12 m ahead and
6 m to the side of A (13.4 m from both A and B). All three positions are in view, so a one- or two-capture lag lands
the earlier capture's taxi outside the current position's crop. Per tick the check measures, in the crop around the
CURRENT and the PREVIOUS projected position: semantic `car` pixels, depth pixels nearer than the road by 0.35 m,
their overlap (`class_in_near`), and the RGB change inside the current semantic mask. The pass condition is strict:
every requested tick must be captured (no dropped tick) and every verdict must be `depth=same`. `--negative-control`
reruns the same measurement with `VALDADA_DEBUG_STALE_DEPTH=1` in the Kit host, which makes `capture.py` serve the
previous capture's depth buffer; the control passes only when the check reports `depth=LAGS` on every tick. The
renderer's own state read-back is compared too: the core sends `render.state` for frame N after capture N and before
capture N+1 (the same offset as `m1add frame=1619` before `capture 1620` in `README_conformance.md`), so capture F
must render state F-1.

| rt_subframes | depth=same | depth lags | all planes lag | semantic current | class_in_near | rgb change (current / previous mask) |
|---:|---:|---:|---:|---:|---:|---|
| 2 | 6/6 | 0/6 | 0/6 | 6/6 | 0.99-1.00 every tick | 14.7-50.1 / 8.4-39.0 levels |
| 1 | 6/6 | 0/6 | 0/6 | 6/6 | 0.99-1.00 every tick | 18.0-52.5 / 14.7-33.8 levels |

`class_in_near = 0.99-1.00` is the decisive number: every semantic car pixel has a depth on the car's own surface.
A depth plane one capture behind has road at that crop (the taxi moved 13.4-24 m), which the same check reports as
0.0 and as a large near-mask in the previous crop. The state read-back agrees to **0.001 m** for all six ticks. So
depth, semantic and rgb are from the same render/tick at both `rt_subframes` values, and the state block is current
too (the only offset is the core's state/capture frame numbering above). Both runs also report 0 dropped ticks.

**Negative control.** The same subframes-2 run with `VALDADA_DEBUG_STALE_DEPTH=1` (Kit serves the previous capture's
depth buffer) reports depth=same 0/6, depth=LAGS 6/6, dropped 0/6 and `class_in_near` 0.00-0.03. The depth check
therefore prints `[FAIL]` by design, the separate control check passes, and the run exits 0 with `RESULT: negative
control passed — stale depth was reported as depth=LAGS on every tick` (6/7 checks passed). This proves the
classifier flips on a one-capture lag instead of accepting whatever planes it is given.

**Cause note / what was ruled out.** The S4 rig's "depth one capture late" does not reproduce on this capture path.
`capture.py` already attaches rgb, `distance_to_image_plane` and `semantic_segmentation` to one render product, calls
`rep.orchestrator.step(rt_subframes=k)` once per capture, and reads every plane after it; k=1 and k=2 both pass. No
`app.update()`-first or extra-step workaround is needed, so `capture.py` keeps the one-step-per-capture path and its
cost for depth. The annotator attach order was left as it was (`rgb`, `depth`, `semantic`); the S4 rig itself was
not re-run, so the difference from that rig is inferred from this API-path result, not from a direct rig comparison.

### (2) First capture after a spawn now contains the new actor (F3)

The conformance run measured the failure on the old client: `quickstart`'s first saved frame lacks the spawned taxi
and the next frame has it (`000287.png` / `000288.png`, F3 above). `check_step0.py` reproduces that scenario with a
second `vehicle.taxi2` (a new pre-created prim path in the pool's batch: `m1add frame=15 actor=104
path=/Sim/Vehicles/V104`, attach count 1 -> 2) and a `walker.pedestrian.0050`, both at a fixed point in front of the
camera, and asserts the very next capture.

Fix:

* `capture.Capturer.settle(width, height)` renders one throwaway frame at the capture's product size. On a new
  render product this is the warm-up render `__call__` would do anyway, not an extra one.
* `kit_host.Host._settle_attach()` runs before the capture's own step. When a writer reports `attach_pending()` and
  `needs_render()` (a genuinely new prim that has not been through a render), it settles, calls `rendered()` on every
  writer (every rendered frame is counted), then `sync()`: the attach happens after the render (S3's build-then-attach
  safety kept, outside the USD edit context). The capture's own step then draws the new prim at the tick's pose.
* `writers.FabricWriter._latest` + `_replay_latest()`: an attach creates fresh Fabric attributes, so it replays the
  newest pose of EVERY active prim, not only the tick's changed batch. Without this part, the spawn's re-attach reset
  a parked, unchanged taxi's body matrix to `(0,0,0)` and it dropped out of later captures (measured: `bodypos` 0 at
  frames 16-22 before this part, correct at frame 16+ after it). `walker_writers.FabricSkelWriter` already replays all
  active walkers (its `_replay_current`); both Fabric writers gained the same `attach_pending()`/`needs_render()`
  predicates for the host.

Final result at both subframe counts: the new actor has the same pixels on the first and second tick (3621 px for the
taxi2, 81-84 px for the walker), and the parked probe taxi keeps 3539 px across both spawns' re-attaches. Added cost,
from the capture-side `settle=` field in `m1capture`:

| rt_subframes | settle captures | settle p50 | settle max | spawn tick (vehicle / walker) | next tick |
|---:|---:|---:|---:|---:|---:|
| 2 | 3 | 640.9 ms | 5584.3 ms | 862 / 870 ms | 146 / 150 ms |
| 1 | 3 | 671.7 ms | 5518.9 ms | 860 / 785 ms | 153 / 133 ms |

The 5.5-5.6 s maximum is the session's first capture (cold PSO/MDL, the same cost as the old warm-up render); an
actor spawn's settle is ~0.6 s. Normal captures have `settle=0.0` and keep their cost (capture total p50 129.8 ms at
k=2, 106.4 ms at k=1).

### (3) Tick regression

`check_m1_walkers.py` (its defaults: real core with `--pedestrians photoreal`, 150 ambient walkers, 220 measured ticks
after 20 warm-up, the full scene, both pools, `rt_subframes=2`):

```bash
cd /tmp
~/.local/bin/uv run --no-config --no-project --with numpy python -u \
    /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m1_walkers.py
```

`12/12` checks passed. Tick **p50 180.0 ms / p95 181.1 ms** over 220 ticks (previous M1-walkers run 184.2 / 185.8);
capture total p50 115.0 ms (step 94.1), walker `on_state` p50 23.2 ms; 220/220 rgb+semantic+depth frames, 220/220
API-walker projection and depth hits, RSS/GPU unchanged, prim slots 156-157, no renderer errors. No settle render fell
inside the measured window (all normal captures log `settle=0.0`), so the spawn-time cost above is not in the tick
p50/p95.

### Lamp lens after a vehicle prim is reused (closed, 2026-12-11: not a defect of the writer)

Earlier `lampstick` runs (spawn, brake on/off, destroy, day/night alternating, the pool reusing the freed prims) showed one
car per run whose `LampLens` stayed at its old colour at night. Re-run on a healthy dev Kit (guard state `ok`, probe median luma 83 after the
attach, 10 reloads since the cold start), `check_actors_parity.py --sections lampstick --stick-modes merged --stick-cycles 12
--lens-variant <v>`, 3 police cars, 12 cycles (day, night, day, ...), the pool re-using `/Sim/Vehicles/V102-V104` every cycle
(the baseline renderer log names only those three prim paths for the cars): the frames are not black (lens px per car 630 / 577 / 538 in every
cycle, whole-frame change when the brake toggles 2.3-4.3 mean abs RGB), and **no car is stuck in any variant**
(36 car-cycles each, lowest lens change 157, median 173, every car 157-188 of a steady ~173; back-to-off 3-7):

| `--lens-variant` | stuck (cycle, id) | lens change on brake, min / median / max | log |
|---|---|---|---|
| `baseline` (the shipped writer, stays the default) | none | 158 / 173.2 / 188 | `out/spikes/actors_parity/final/stick_baseline.log` |
| `unique_offset` | none | 157 / 173.2 / 188 | `.../stick_unique_offset.log` |
| `attr_set` | none | 158 / 173.3 / 188 | `.../stick_attr_set.log` |

Conclusion: with a working renderer a re-used prim's lens updates in every day/night cycle, so the earlier stuck lens was the
black-renderer defect of the dev session ([INFERENCE]: those runs were made on a session reloaded more than once), not RTX / OmniHydra
deduplicating the shared lens arrays. The default stays `baseline`; `writers.LENS_VARIANTS`, `UsdWriter.set_lens_variant`, the
control-file key `lens_variant` and `--lens-variant` remain as the experiment switch (host-tested in
`check_actors_parity_host.py`). `lampstick` now judges itself: a "frames are not black" check (every lens mask has pixels and the
whole frame changes when the lamps toggle) and a "no static lens" check per mode, and writes `lampstick_<variant>.json`.

### Final actors-parity run (2026-12-11, dev-session Kit, healthy, default `baseline` writer, merged lens)

`--sections lamps` day and night, then `boxes,walkers,trains,glass,glassev,lampcost`: **21 of 21 checks** (8 + 13) plus the
three lampstick variants (6 of 6). Lamps, all 3 cars x day and night: brake, tail, both blinkers (rear) and head (front) lens
lag 0 / 0 ticks on / off at 50 % and 90 %, and the state the render carried 0 / 0; steady 0.98-1.01 on, 0.01-0.10 off; colours
red / red / amber / amber / white, sirens red and blue; the flashing blinker and the siren show the pool clock's state on 27/27
ticks (pool byte = clock 27/27) on every car, both phases; render step p50 234 ms (day) / 246 ms (night). Lamp cost: 92 vehicles,
lamp phase p50 4.48 ms toggling (1.66 writes + 2.84 change notice) vs 0.28 ms steady. The per-row table with numbers, logs and
images is `out/spikes/actors_parity/FINAL.md`.
