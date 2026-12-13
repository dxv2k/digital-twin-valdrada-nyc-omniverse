# M1 walkers — pool, skeleton writers, live gait and the Kit path

Milestone M1 of the Omniverse renderer (`docs-vitepress/specs/omniverse-renderer-proposal.md` section 8.2) draws the core's road
users on the Kit stage. This half maps each live walker to a Rocketbox body, creates one SkelRoot prim per walker, and
writes the root pose and the 66-joint skeleton pose every tick. The host half is exercised against the real core with
`usd-core` only (no Kit, no GPU); spike S4 then measured the Kit path (`FabricSkelWriter`: direct USDRT/Fabric joint
arrays + `_localMatrix` roots) and `kit_host.py` now wires the pool in beside the vehicles. S4's cost, pose and
same-frame bars pass (semantic plane); the full-scene M1 Kit check (`check_m1_walkers.py`) is written but has not
produced a passing run yet — see "Where the Kit host plugs in" and "What stays to do". Vehicles
are the other agent's half (`README_M1.md`); instance mapping and labels stay M2.

```
core ──render.state──► RendererClient (client.py, B1) ──ActorTable──► WalkerPool.update(table)
                                                                          ├─ adds/removes  → SkelWriter.create_walker / remove
                                                                          ├─ frame block   → clip + phase + amp → 66-joint pose
                                                                          └─ add record    → body (variant/substitution), semantics, key
                                                                     UsdSkelWriter ──► Usd.Stage (host: in-memory; Kit: the live stage)
```

| file | role |
|---|---|
| `walker_writers.py` | the abstract `SkelWriter`, the plain-USD `UsdSkelWriter`, and the Kit `FabricSkelWriter` (spike S4: direct USDRT/Fabric joint arrays and root matrices) |
| `walker_pool.py` | `WalkerPool`: variant/substitution table, per-body freelist, clip/style choice, per-tick root and joint arrays |
| `check_walkers_pool_host.py` | end-to-end acceptance against the real core on a host usd-core stage (no Kit, no GPU) |
| `README_M1_walkers.md` | this file |

The 49 Rocketbox layers and `clips.npz` are built by `tools/usd/walkers_to_usd.py` (see `out/usd/walkers/README.md`
for the layer contract, the clip-clock rule and the substitution rule, and `out/usd/walkers/NOTICE.md` for the
licences: Rocketbox MIT bodies and CC BY 4.0 100STYLE clips). The CARLA-converted peds24 bodies and their `AS_*`
animation clips (`walker.pedestrian.0000..0036`, CC BY 4.0 and MetaHuman terms) are never exported or drawn; a renderer
substitutes a Rocketbox body.

## The prim tree and what is written

```usda
/Sim/Walkers                               Xform (pool root; created by WalkerPool)
  /W<id>                                   SkelRoot; reference @out/usd/walkers/<body>.usda@ (defaultPrim /Walker)
    xformOpOrder = [translate, orient, scale]        authored once (T*R*S)
    xformOp:translate (double3)            every tick, tile frame metres (x east, y up, z south), the record's feet y
    xformOp:orient (quatd)                 every tick, R_y(yaw - 90 deg): the model faces +X, the sim faces +Z at yaw 0
    xformOp:scale (float3)                 every tick, the record's (sxz, sy, sxz); overrides the layer's prototype scale
    xformOp:scale (layer)                  the prototype default only (manifest.byBody.<body>.scale)
    apiSchemas += "SemanticsAPI:Semantics"
    semantic:Semantics:params:semanticType = "class"
    semantic:Semantics:params:semanticData = "pedestrian"      (the semantic class table's pedestrian name, id 23)
    valdrada:key = "ped:api<id>" (API actors) | "ped:<id>" (the core's own ids)
    /Skeleton                              composed from the layer (66 joints, bind/rest transforms)
    /Anim                                  inherited from the layer; per-walker over opinions:
        rotations (quatf[66])              every tick, xyzw, local joint space
        translations (float3[66])          every tick; hips scaled to the body, root lowered by the ground track
    /Body, /Hair                           skinned meshes, composed from the layer
```

* **Frame.** The layer is Y-up metres, front +X, feet on y=0 at the rest pose; the tiles and ATRK are x east, y up,
  z south (`docs-vitepress/specs/actor-tracks.md`). The record's `x, y, z` is the feet point, so `translate` is applied as-is and
  the instantiation orientation is `R_y(yaw - 90 deg)`; the root y is the record's ground y with no other offset.
* **Root scale.** The layer's `xformOp:scale` is only the blueprint-default prototype scale. The writer authors the
  referencing prim's `xformOp:scale = (sxz, sy, sxz)` from the 44-byte record every tick; because it is the same
  composed attribute, that opinion **overrides** the layer's scale (it is not multiplied). The drawn body therefore has
  the core's own box size: `sxz` across (`peds.js`'s `build`) and `sy` in height (`peds.js`'s
  `0.92 + (slot*29 % 10)/55`, decomposed by `core/tracks/recorder.mjs` into the record; `docs-vitepress/specs/actor-tracks.md`).
  Until the first record row for a walker, the layer's prototype scale (`manifest.byBody.<body>.scale`) is the
  fallback; from the first state the record's `(sxz, sy)` replaces it. The gait uses the height part only:
  `gait = body.hipsH / 1.05008 * sy`.
* **Clip and clock.** Walk while the record's `amp` > 0.5, idle otherwise. The walk style index follows crowd.js
  (`build == heavy` and `hsd < 0.2` → the heavyset style; `speed > 1.62` and `hsd < 0.12` → the rushed style; else the
  weighted style bag from `manifest.styles[*].weight27`, seeded by the walker's skin), then the clip is picked from that
  style's walk/idle names: idle by `floor(seed*7.13*len)`, walk by `min |log(speed / (clip.speed * gait))|`.
  `gait = body.hipsH / 1.05008 * sy` (the record's height scale). The export holds only 100STYLE `s_*` clips, so the
  child gen2 clips map to the neutral pair: `walk_f`/`walk_m` → `s_neutral_walk`, `idle_b` → `s_neutral_idle`.
  Playback is a **per-slot clip clock in frames**, exactly crowd.js `st.tA`: first sight seeds it with
  `(phase*13.7 % 1) * clip.frames`; a clip change or reused slot resets it (`0` for a walk, `(variant*97.1 % 1) *
  clip.frames` for an idle); each state adds `dt * clip.fps * rate * (pace if walk else 1)`, with
  `rate = clamp(v / (clip.speed * gait), 0.5, 2.3)` and `pace` the record's `/10000`. The sampled phase is
  `(clock % clip.frames) / clip.frames`. The record's `phase` is only the seed: the core's gait cycle is one per
  1.43 m while the clips loop their own stride, so using it as clip time made the feet slide.
* **Pose.** `pose_at(clip, phase)` is the reference sampler (copied from `tools/usd/walkers_to_usd.py` and the README)
  at the clock's sampled phase: shortest-arc nlerp over rotations, lerp over translations, phase 0..1 loops. Then: hips
  translation scaled by `body.hipsH / clip.hipsH`; every other joint keeps the layer's rest translation; the root joint
  becomes `(0, -ground, 0)` with the per-body ground offset of `clips.npz` interpolated with the same `i0/i1/a`; a
  `valid == 0` joint keeps its rest value (the exported 100STYLE clips are all-valid today). Blend to the idle pose by
  `w = clamp(amp, 0, 1)`; `w == 1` is exactly the walk sample and `w == 0` exactly idle, so a walking API walker's
  authored joint rotation is bit-equal to `pose_at(clip, clock phase)`.
* **Bodies and substitution.** The hello's `walker_variants` has 86 entries: the 37 CARLA peds24 variants then the 49
  Rocketbox rb27 bodies (`index = 37 + rb27 index`). An add record's `variant` is the crowd's skin fraction [0, 1);
  it indexes the crowd's weighted pool exactly as `sim/sim/crowd.js` does:
  `pool[min(len-1, floor(variant * len(pool)))]`, with the weights from the rb27 manifest and crowd.js's default rule
  (`police 1`, `child 2`, `heavy 4`, else `10`) for the peds24 entries. A CARLA variant index is substituted with
  `manifest.substitutions` (gender/age class bucket, `variant % bucket.length`; empty bucket → `variant % 49`) and the
  substitute's own `byBody` entry is used. `walker.pedestrian.procedural` (no variant table, the core's
  `--pedestrians procedural` mode) sends its skin [0, 1) as `variant`; the pool maps it uniformly over all 49 bodies
  with `body_order[int(hash(variant * 1e6, actor_id) * 49)]`, so every Rocketbox body is drawn and no draw takes the
  CARLA substitution path (`manifest.proceduralRule`; 4900 skins hit all 49 in the host check). The old
  `int(variant * 49) % 49` was then read as a blueprint index, so 37 of every 49 draws went through substitution and
  only 12 bodies were hit directly.
* **Prim reuse.** An `actors.remove` hides and deactivates the prim (`MakeInvisible` + `SetActive(False)`) and returns
  its path to the *body's* freelist, so a later actor of the same body reuses it. A reused prim keeps the path name of
  the actor that created it (`/Sim/Walkers/W<first id>`); `valdrada:key` always names the current actor. Slots are
  bounded by each body's high-water mark, not by the number of spawns. `create_walker` rebuilds the cached attribute
  handles after every re-activation (deactivation expires the subtree's attributes).

## Interfaces

### `walker_writers.SkelWriter` (abstract)

| method | arguments (frames/units fixed) |
|---|---|
| `create_walker(path, body)` | create/re-activate the SkelRoot Xform at `path`, referencing `<body>.usda`; rebind if the body differs |
| `remove(path)` | take it out of the drawn scene (the pool keeps the path for reuse) |
| `set_root_poses(paths_or_indices, pos, quat)` | `pos` (N,3) float64 tile metres; `quat` (N,4) float64 xyzw (`R_y(yaw - 90 deg)`); paths or ints into creation order |
| `set_walker_scales(paths_or_indices, scales)` | root scale per walker: (N,) uniform or (N,3) = the record's `(sxz, sy, sxz)`; overrides the layer's prototype scale |
| `set_skel(paths_or_indices, rotations, translations)` | `rotations` (N,66,4) float32 xyzw local; `translations` (N,66,3) float32 metres; the whole `/Walker/Anim` state |
| `flush()` | close the batch (no-op for USD; the Fabric/Hydra sync later) |

All calls are on the thread that owns the stage (in Kit: the main thread, from `pump()`); nothing here is thread-safe.

### `walker_writers.UsdSkelWriter(stage, walkers_dir, *, log=None)`

Plain pxr USD. One `Sdf.ChangeBlock` per batch; the referencing prim is created untyped so the referenced layer's
`SkelRoot` type and `/Walker` subtree compose; `xformOp:translate`/`xformOp:orient` (double) are added once, the
layer's `xformOp:scale` is ordered last and overridden with the live scale. Attribute handles for `/Anim.rotations` and
`/Anim.translations` are resolved once per (re)activation and written with `Vt.QuatfArray.FromNumpy` /
`Vt.Vec3fArray.FromNumpy`; arrays whose value is unchanged are skipped. No USD time samples are authored: there is no
timeline in the live client, every value is at the default time code. Writes go to `stage.GetEditTarget()`, never to the
exported walker layers.

### `walker_writers.FabricSkelWriter(stage, walkers_dir, *, stage_id=None, log=None)`

The Kit writer. Same interface as `UsdSkelWriter`; `set_root_poses`/`set_walker_scales`/`set_skel` record one tick's
values and `flush()` combines them into direct USDRT/Fabric Sets (`_localMatrix` per root with the scale folded in;
`usdrt.UsdSkel.Animation` rotations/translations per walker), skipping unchanged values. `sync()` must be called after
the host's USD edit context: it attaches Fabric after the prims have been through one rendered frame (S3's
build-then-attach), rehydrates reused prims, and replays the latest record. Before the attach (and for a prim Fabric
does not carry) it authors the same tick through plain USD, so the first drawn frame is the real pose. The counters
`stats[fabric_root|fabric_skel|usd_root|usd_skel]`, `attach_count/attach_ms/sync_ms`, `missing_prims` and `anim_usd`
are logged by the Kit host (`m1walkers`). See "Where the Kit host plugs in" above for the measured S4 numbers and the
depth-annotator frame offset.

### `walker_pool.WalkerPool(stage, writer, walkers_dir='out/usd/walkers', clips=None, *, variant_table=None, semantic_classes_path=..., root_path='/Sim/Walkers', log=None)`

* `walkers_dir`: `out/usd/walkers` (relative paths resolve against the repository): `manifest.json`, `clips.npz` and
  the 49 `<body>.usda` layers; `clips` overrides the npz path.
* `variant_table`: the hello's `walker_variants`; `set_variants(...)` does the same when the hello arrives. Until it is
  set (the procedural blueprint), a float skin maps uniformly over the 49 bodies with
  `procedural_body_index(variant, actor_id, 49)`; an explicit index/blueprint still resolves as a blueprint.
* `on_state(table)` is the `RendererClient` handler (`pool.update(table, table.diff)`); `update` returns
  `{live, active, slots, walkers}` and fills `stats`.
* Views for hosts and tests: `active_count`, `slot_count`, `active_paths()`, `path_for(id)`, `body_for(id)`,
  `scale_for(id)` (the last `(sxz, sy, sxz)`), `gait_for(id)` (body, clip, kind, phase, clock/frames/fps, walking,
  amp, pace, speed, rate, gait, sxz/sy, blend weight), `clip_arrays(name)` (the npz slice the sampler uses),
  `key_for(id)`, `live_count(table)`, `body_counts()`, `slot_body_counts()`, `missing_bodies`,
  `carla_substituted` (CARLA requests substituted, never drawn), `rb27_layer_stems`, `carla_body_stems`.

## Where the Kit host plugs in (wired) and the spike S4 result

`kit_host.py` now creates a `WalkerPool` beside the vehicle pool and wires the same handlers; `--no-walkers` disables
it (and `--no-actors` disables both). The writer is `walker_writers.FabricSkelWriter` when `--writer fabric` (the
default), `UsdSkelWriter` otherwise:

```python
# kit_host.main(), after scene_mod.setup_look(...)
from valdrada_omni.walker_pool import WalkerPool
from valdrada_omni.walker_writers import FabricSkelWriter, UsdSkelWriter
with Usd.EditContext(stage, stage.GetSessionLayer()):
    skel_writer = FabricSkelWriter(stage, repo / "out" / "usd" / "walkers", log=_log)
    walkers = WalkerPool(stage, skel_writer, log=_log, cull=cull)     # the same CullPolicy as the vehicles
host = Host(capturer, pool=vehicles, writer=veh_writer, walkers=walkers, ...)

# Host.on_hello:  self.walkers.set_variants(hello.walker_variants)
# Host.on_state:  with Usd.EditContext(stage, stage.GetSessionLayer()):
#                     drawn = self.pool.on_state(table)
#                     walker_counts = self.walkers.on_state(table)
#                 self.writer.sync(); self.walkers.writer.sync()   # Fabric attach outside the edit context
# Host.on_capture: inside the same edit context: self.walkers.apply_cull(request.camera)
#                  after the capture: self.walkers.writer.rendered()
```

Each walker root still gets `SemanticsAPI:Semantics` class `pedestrian` and `valdrada:key = ped:api<id>` /
`ped:<id>` **when the prim is created** (in `WalkerPool._author_identity`, before its first composition), exactly as
the vehicle pool authors the car class before first draw. The pool hides walkers whose bounding sphere is outside the
capture camera's frustum (`apply_cull`, the same rule as vehicles); hidden walkers keep being posed, so one that
re-enters shows the current pose.

### `FabricSkelWriter` (spike S4's path)

The prim tree, references, identity and semantics stay `UsdSkelWriter`'s. Per tick the writer sends direct USDRT/
Fabric Sets (no warp, no `Sdf.ChangeBlock` in the steady state):

* root: one `Rt.Xformable.CreateLocalMatrixAttr()` Set, composed from the record's position, `R_y(yaw - 90 deg)` and
  `(sxz, sy, sxz)`. The scale must be folded into the matrix: a Fabric `_localMatrix` replaces the USD
  translate/orient/scale composition for that prim.
* joints: `usdrt.UsdSkel.Animation.CreateRotationsAttr()/CreateTranslationsAttr()` with
  `usdrt.Vt.QuatfArray/Vec3fArray` (66 quatf + 66 vec3f per walker).

The first tick (and any tick before the attach) is authored through plain USD, so the first drawn frame is the real
pose and the attach snapshots it; `sync()` then attaches on the next state (S3's build-then-attach) and replays the
current record. A walker whose `SkelAnimation` Fabric does not carry falls back to USD writes for that part
(`anim_usd` / `missing_prims` counters). The factory/attach sequence is the same as `writers.FabricWriter`'s.

### Spike S4 numbers (150 Rocketbox walkers, small stage, 2026-12-04)

Full report `tools/usd/omniverse/spikes/s4_report.md`, raw `out/spikes/s4/` (results JSON, PNGs, logs). Kit 106.5,
`--/omnihydra/useFastSceneDelegate=true`, AA off, `rt_subframes=2`, in-memory stage (ground, sun, one 1280x720
camera, 150 refs), 60 paired ON/OFF ticks per method:

| method | joint write p50 / p95 | tick ON / OFF p50 | added p50 / p95 |
|---|---|---|---|
| Fabric `usdrt` arrays | **2.03 / 2.32 ms** | 104.7 / 110.9 ms | -6.8 / -3.0 ms |
| plain USD arrays | 15.32 / 16.61 ms | 97.2 / 91.6 ms | 7.3 / 38.3 ms |

* Cost bar **<= 15 ms added: PASS on the Fabric path** (2.0 ms of writes; the paired difference is inside the render
  noise). Plain USD is at/over the bar at 150 walkers and is not the shipping path.
* **Pose matches the sampled phase: PASS.** The probe's canonical `UsdSkel` skinned silhouette (reference stage,
  projected, isolated by depth `< 22 m`) was matched at phases 0.375/0.625 with IoU **0.745 / 0.744** for the written
  phase against **0.592** for the other; the rendered mask changed between the captures (IoU 0.916).
* **Same frame: PASS on the semantic plane.** Write A -> one step -> capture matches A (0.670 vs 0.451), write B ->
  one step -> capture matches B (0.705 vs 0.452), both write orders, both write paths (USD and Fabric). The phase test
  first used the `distance_to_image_plane` annotator and appeared one frame late; switching to the semantic plane (the
  plane S1/S3 verified same-frame) showed the current pose. **The depth annotator, not the skin, lagged one capture**
  in this rig; pose checks should use rgb/semantic (or read depth one step later).
* **Leak: PASS.** 600 ticks: RSS 16037.1 -> 16037.4 MiB (+0.002 %), GPU flat (5758 MiB, samples 5731-5758), USD/Fabric
  prims constant 6085/6086, tick p50 105.6 / p95 113.9 ms (with step + readback).

### Full-scene Kit check (`check_m1_walkers.py`, 2026-12-04)

`node tools/core/serve.mjs --pedestrians photoreal` + the `kit_host.py` walker wiring, full `out/usd/scene.usda`,
150 ambient walkers, a **stationary** API `walker.pedestrian.0050` 6 m in front of a 1280x720 rgb+semantic+depth group
on Amsterdam's west sidewalk, 20 warm-up + 220 measured synchronous ticks. **12 of 12 checks pass**:

* **Frames every tick**: 220/220 ticks with rgb + semantic + depth; 325 `m1walkers` states; active == live ==
  frame-block rows every state (20..157), no missing state.
* **Walkers drawn where the API says**: the API walker's projected body centre is on a `pedestrian` semantic pixel
  **220/220** ticks (pixel pedestrian 220/220), and the depth at that pixel is its view-axis distance within 0.6 m
  **220/220** (median error **-0.142 m**, the front surface of the torso). Ambient crowd: pedestrian semantic share
  **0.567 %** of the image (car 0.00 %).
* **Leak over 220 ticks**: RSS **16414.72 -> 16414.72 MiB (+0.00 %)**, GPU 8938 -> 9002 MiB (+0.72 %), walker prim slots
  20..157 with the measured window 156..157 (per-body high-water; active max 157), no dispatch errors.
* **Tick and phase breakdown**: `world.tick` p50 **184.2 ms** / p95 **185.8 ms** (220 ticks; the owner accepted p95
  334 ms on 2026-12-04, so this is under it); walker `on_state` p50 **23.5** / p95 **23.9 ms** for 150+ live walkers
  (sampling + Fabric writes + sync); vehicles pose p50 2.8 ms; capture total p50 117.1 (step 97.2, read 3.7,
  convert 8.2). Warm-up first tick 15.5 s (150 first-sight prims + first Fabric attach + material compile), then
  ~220-250 ms.
* The first run AI-drove the API walker and it left the projected pixel after ~7 ticks (213/220 "occluded"); the check
  now keeps it stationary — the pose still animates from the walker's clip, the root is the geometric ground truth.

The annotated PNGs are `out/spikes/m1_walkers/walker_first.png` / `walker_last.png`; the camera looks at a dark facade
(the walker is the green-tinted silhouette, crosshair at its projected centre), so the semantic and depth planes, not
the RGB scene, are the evidence there. Result JSON: `out/spikes/m1_walkers/walkers_result.json`.

The walker pool's own error that blocked the first attempt was a missing `time` import in `FabricSkelWriter.sync`
(fixed); `WalkerPool.apply_cull` had also landed after a renderer was already running (a stale in-process module).

## Running the host check

`uv` cannot run from inside `/media/ubuntu_data` on this machine (an ancestor symlink `/media/ubuntu_data/.venv` is
broken). Run from any directory outside that tree; the script resolves the repository itself:

```sh
cd /tmp
~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_walkers_pool_host.py
```

Options: `--port 2016` (refuses to start when the port is taken), `--ticks 100`, `--ready-timeout`, `--load-timeout`.
The script starts

```sh
env -u DISPLAY node tools/core/serve.mjs --port 2016 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

attaches `RendererClient` with `WalkerPool` + `UsdSkelWriter` over an in-memory `Usd.Stage` referencing the real
Rocketbox layers, sets **530 ambient walkers and no vehicles**, puts the world in synchronous mode at 0.05 s, spawns
`walker.pedestrian.0050` (`RB_Female_Adult_17`) on Amsterdam's west sidewalk 20 m south of W 120th St, attaches
`controller.ai.walker`, starts it at 1.4 m/s and sends it to a point 60 m away, then drives 100 `world.tick()` calls.
Because no camera is attached there is no capture that would make `tick()` wait for the renderer, so the check waits for
each tick's state (the pool's write can outrun the tick).

### Measured (2026-12-04, this machine, host `usd-core`, plain USD — **not** Kit numbers)

```
  [PASS] render.hello received with the walker variant table — 86 variants, 37 classes; first SK_EuBoy02_GEN2_v2,
         last RB_Male_Child_02
  [PASS] class table carries pedestrian (the walker's semantic class) — pedestrian id 23; missing []
  [PASS] the library offers the Rocketbox walker blueprints — 86 walker blueprints; walker.pedestrian.0050 present
         (RB_Female_Adult_17)
ambient    : {'vehicles': 0, 'walkers': 530} (walkers target 530)
  [PASS] world.wait_until_loaded returned — {"loaded": true, "seconds": 0, "tiles": 17, "macro": 0}
actor      : walker.pedestrian.0050 id 100 (RB_Female_Adult_17) at API (1012.86, 2886.78, 3.37);
             controller.ai.walker -> 60 m away: 8 path points, state walking
  [PASS] render.state arrived for every tick — 100 ticks, dt 0.05; state.frame = tick - 1
  [PASS] every state: active walker prims == live walkers in the frame block, no prim outside the pool — 100 states;
         live max 534
  [PASS] prim count bounded by each body's high-water mark (freelist, no leak) — slots after warm-up 372, window min
         372 max 534; sum of per-body peaks 534; adds 534 removes 0 creates 534 reuses 0
  [PASS] API walker root translate == actor.get_transform within 1 cm — n=100 max=0.006 cm mean=0.004 cm
  [PASS] API walker facing yaw == actor.get_transform yaw within 0.5 deg — n=100 max=0.000 deg mean=0.000 deg
  [PASS] API walker facing yaw == its ATRK record yaw within 0.5 deg — model +X facing vs record yaw: max 0.000 deg
  [PASS] the API walker's record variant resolves to its own Rocketbox blueprint body — walker.pedestrian.0050 ->
         RB_Female_Adult_17 (expected RB_Female_Adult_17); crowd pool 499 entries
  [PASS] the API walker's skeleton rotations change over the run while it walks — 101 skeleton samples, 101 walking;
         joint 62 (crl_leg__L) range 65.71 deg over the run
  [PASS] one authored joint rotation equals pose_at(pool clip, phase) — {'frame': 8, 'clip': 's_neutral_walk',
         'phase': 0.17799532702968782, 'joint': 57, 'dot': 1.0, 'max_abs': 0.0}
  [PASS] no CARLA peds24 body is ever referenced (only the 49 rb27 layers) — 534 prims, 49 rb27 layers
  [PASS] 5 sampled walkers: lowest CPU-skinned point within 5 cm of the record's ground y — 1000412 RB_Male_Adult_18
         low +3.520 record +3.520 diff 0.0 cm; 1000413 RB_Male_Adult_03 low +3.520 record +3.520 diff 0.0 cm;
         1000414 RB_Female_Adult_08 low +3.521 record +3.520 diff 0.1 cm; 1000415 RB_Business_Female_02 low +3.520
         record +3.520 diff 0.0 cm; 1000416 RB_Male_Adult_14 low +3.520 record +3.520 diff 0.0 cm
  [PASS] the walker root scale is the record's (sxz, sy) every state — n=100 max|sx-sxz|=6.66e-16 max|sy-sy|=0.00e+00;
         last sxz=1.0000 sy=1.0291
  [PASS] walking stride: recorded distance per clip cycle == clip.speed*gaitK*frames/fps within 10% — s_neutral_walk
         100 steady samples, 6.03 cycles, measured 1.162 m vs expected 1.162 m (gaitK 0.9551, 41 frames at 30 fps),
         error 0.0%
  [PASS] procedural walkers map uniformly over all 49 Rocketbox bodies (no CARLA substitution) — 4900 skins: 49
         bodies, counts 76..122, missing 0, substitutions 0
  [PASS] every active walker root carries pedestrian semantics and the ped: key contract — 534 prims, 533 ambient
         ped:<id>, API key ped:api100
  [PASS] no renderer dispatch errors — client errors 0, states 103

=== summary ===
core              node tools/core/serve.mjs --port 2016 --seed 1 --idle-fps 0
hello             86 walker variants (37 CARLA + 49 Rocketbox), 37 classes
states            103   dt=0.05, ticks 100; ambient walkers target 530
live walkers      534 max (frame block, within the core's 300 m radius)
prims             534 active max, 534 pool slots over 49 bodies, 534 created, 0 reused, 0 removed
slots window      after warm-up 372, min 372, max 534 (states after the first 8)
Carla variants    300 substituted -> Rocketbox (0 drawn)
API pose          n=100 max=0.006 cm mean=0.004 cm; yaw max=0.000 deg mean=0.000 deg
sampler           s_neutral_walk phase 0.1780, joint 57 dot 1.00000000, max|dq| 0.00e+00
skeleton          joint 62 (crl_leg__L) range 65.71 deg; 101/101 samples walking
feet              1000412:0.0cm, 1000413:0.0cm, 1000414:0.1cm, 1000415:0.0cm, 1000416:0.0cm (5 sampled, max 0.1 cm)
pool.update       p50 122.34 ms, p95 162.79 ms over 95 states for 534 live walkers (530 ambient target)
                  (host usd-core, plain USD; NOT a Kit number)
warm-up           first-state prim creation + binding: 1063.5 ms (534 prims)
world.tick        p50 21.0 ms, p95 50.6 ms (no camera; state only)
writer            164285 attribute writes total

RESULT: all 20 checks passed
```

Reading the numbers:

* **Live = active = children = pool paths.** The ActorTable's live walkers are the frame block's rows; the stage's
  active prims under `/Sim/Walkers`, its children and the pool's active path set are equal every state.
* **Slots are the per-body high-water sum.** `slots == Σ max(active per body)` at every state, i.e. a prim is created
  only when its body's running peak rises. This 100-tick window ramps the ambient crowd from 0 to 534 and has no
  removals (`removes 0`), so the freelist's reuse path is covered by the per-body high-water assertion rather than by
  observed churn; the vehicle run exercised 10 removals/9 reuses. The pool's `_remove`/`_acquire` are the same pair as
  `VehiclePool`.
* **Pose.** The API walker's root world translate is within 0.06 mm of `actor.get_transform()` converted to the tile
  frame `(x, z, -y)` and its +X facing within 0.000° of the API yaw + 90° (the tile yaw of a model facing +Z at yaw 0);
  it also equals the ATRK record's `yaw` exactly.
* **Gait.** The skeleton changes on every one of the 101 sampled states while the controller walks; the largest joint
  excursion is the left leg, 66° over the run. The pool's per-slot clip clock advanced `s_neutral_walk` from the seeded
  phase; the authored rotation of `crl_leg__R` (joint 57) is bit-equal to `pose_at(s_neutral_walk, clock phase)`
  (`dot == 1.0`, `max|dq| == 0`). The recorded distance per clip loop was **1.162 m** against the clip's own
  `clip.speed * gaitK * frames / fps = 1.162 m` (0.0 % error over 6.03 cycles), i.e. the clock, not the core's
  1.43 m gait phase, makes the feet plant.
* **Scale.** Every state's root world scale equalled the record's `(sxz, sy)` (`max|sx-sxz| = 6.7e-16`,
  `max|sy-sy| = 0`; the API walker's `sy = 1.0291`), so the Rocketbox body is drawn in the core's own box.
* **Feet.** The five sampled walkers' CPU-skinned lowest point is the record's ground y to the printed precision (the
  ground track puts the lowest sole on the local y = 0 and the root translate carries the record's y).
* **No CARLA body.** Every layer composed under the pool root and every layer the writer created is one of the 49 rb27
  layers; 300 CARLA variant requests were substituted (`carla_substituted`), none referenced.
* **Body mapping.** The API actor's record `variant` (the crowd's skin) resolves through the reconstructed weighted
  crowd pool (499 entries, 209 of them Rocketbox) back to `walker.pedestrian.0050`'s own body,
  `RB_Female_Adult_17`; the run's 300 CARLA variant requests became Rocketbox substitutes, not CARLA layers.
  Separately, 4900 procedural skins hashed over all 49 bodies with counts 76..122 and no substitution.
* **`pool.update` p50 122 ms / p95 163 ms for 534 walkers** is a host `usd-core` measurement with 534 live UsdSkel
  subtrees and ~1,640 USD attribute writes per tick (two 66-element `Vt` arrays per walker plus root
  translate/orient/scale);
  it is **not** a Kit number and it does not meet a 10 ms budget. It is the baseline spike S4's `FabricSkelWriter` has
  to beat. The host is shared, so runs have spanned p50 77–157 ms (and this final run 122 ms) and p95 92–214 ms; the
  ambient count reaches 534 because the core's region radius admits slightly more than the 530 target.

## What stays to do

* **The Kit M1 walker check has run and passed** (12/12, numbers above). It uses a stationary API walker for the
  geometric ground truth; an AI-driven walker leaves the projected pixel and is not a stable check. The ambient crowd
  in the camera's view is sparse (0.567 % pedestrian share) because 150 walkers are spread over the core's 300 m
  radius; a denser crowd in view is an authoring/shot choice, not a renderer limit.
* **The depth annotator's frame offset**: S4's pose test saw the previous pose through
  `distance_to_image_plane` while rgb/semantic were current. The vehicle M1 depth check tolerates it (0.5 m at 90 %+),
  but any frame-exact depth test (walkers or otherwise) should read depth one step later or use the semantic plane.
* **Per-walker appearance**: outfit bits, bag/backpack props, umbrellas and the top's tint (`col`) are received and
  ignored; the record's `sxz`/`sy` body scale *is* applied, and the tint cannot be expressed on the shared layer
  materials without per-slot materials (the vehicles' S6 issue).
* **Seated poses and gestures**: `pose` ids 1..7 (`sim/crowd.js`, `crowdSit.js`) are read but always drawn as the
  walk/idle locomotion clips; no sit clips are exported in `clips.npz`. Gaze, phones as props and table items are not
  drawn.
* **Crossfade**: the blend is `w = clamp(amp, 0, 1)` per tick, not the page's 0.28 s crossfade curve; the core's amp is
  a byte (0/255) so the rendered pose is the walk or idle sample in practice.
* **Culling/LOD**: every live walker is drawn at LOD0; the page's distance LODs and near-fade are not ported.
* **`instanceable`** is not used: every walker composes its layer's mesh subtree once (534 prims in the measured run).
  Whether Kit can instance a SkelRoot and still take per-walker Anim overrides is S4's question.
* **Labels/instance segmentation (M2):** the `valdrada:key` and the per-walker subtree are the mapping inputs, and the
  semantic class is authored; the instance code = label × 3635641 mod 2^24 is `protocol.code_for_id`.

## Not verified

* The host half has not run inside Kit; `UsdSkelWriter` is exercised on host `usd-core`, and `FabricSkelWriter` is
  exercised by spike S4 in Kit (150 walkers, small stage) and by the full-scene M1 walker check (150 ambient + one
  API walker, 220 ticks). Kit's USD 22.11
  acceptance of the authoring calls (untyped reference prim + composed `SkelRoot`, `xformOp` ordering, over opinions
  on referenced `/Anim` attributes, `Vt` arrays) was measured by S4; one portability fix was required:
  `UsdGeom.Xformable` in 22.11 has no `GetTranslateOp/GetOrientOp/GetScaleOp`, so `walker_writers._find_op` is used.
* Skinning was measured on the CPU with `UsdSkel.Cache` / `SkelQuery` / `SkinningQuery.ComputeSkinnedPoints`, the same
  path as `check_walkers_host.py`; Hydra/RTX deformation was not run.
* The walker pool has no capture handler of its own: semantic and instance planes were not rendered (no Replicator), so
  "the walker appears as class pedestrian" is asserted on the authored `SemanticsAPI` instance, not on a semantic plane.
* The 60 m `controller.ai.walker` route is planned by the core (8 points in the measured run); the check does not assert
  that it arrives, only that the walker walks and its pose tracks the actor transform while it does.
