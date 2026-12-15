# Spike S3 — per-tick pose write throughput (Isaac Sim 4.5, headless)

## Status and what to rely on

* **Established — speed and no leak:** direct USDRT/Fabric Sets (`_localMatrix`, 2650 flat prims) are leak-free over 1000 ticks at **14.0 ms p50 / 15.5 ms p95**.
* **Established — body visibility:** a body written by `_localMatrix` is same-frame visible (depth probe, 50-vehicle non-instanceable layout).
* **Established — limits:** instance proxies are read-only; `XFormPrim`/warp writes deadlock `app.update()` and SIGSEGV in long `rep.orchestrator.step` loops.
* **Not established:** wheel steer (only a marker spin of pi was shown), paint refresh (live repaint failed and changed the neighbour, open anomaly), and churn (leak run wrote a static stage).
* **Not established:** the 500-vehicle real layout (~29k prims); only 50 non-instanceable refs ran, and 500 x 5 with rendering wheels is extrapolated at ~12 ms.
* **Verdict — FAIL** on the 10 ms criterion: the stable path is **~14 ms** p50 for 2650 `_localMatrix` Sets (~12 ms extrapolated for the 4500-Set wheel layout).

Original run (sections 1-8), superseded by section 9: **PASS for the primary criterion, on one method**:
`isaacsim.core.prims.XFormPrim.set_world_poses(usd=False)`
(fast delegate, one batched warp call per body/wheel/walker group) wrote **500 vehicles x 5 prims + 150 walkers
(2650 prims) in p50 1.51 ms / p95 1.79 ms** per tick, and the written pose was found in the **same rendered frame in
4/4 trials** (semantic plane, 1280x720, AA off, `rt_subframes=2`). Everything else failed either the time bar (plain
USD 128 ms, Fabric per-prim `_worldPosition` 14.1 ms, OmniHydra `_localMatrix` 13.6 ms) or the same-frame bar
(PointInstancer instances were not drawn at all under the fast delegate; only their visible prototype was drawn at the
world origin).

**Section 9 (Completion run) supersedes this status.** The warp method above is not usable in a per-frame client loop:
a bare `app.update()` after a warp write deadlocks, and a 1000-tick warp run SIGSEGVs in `rep.orchestrator.step`.
The stable direct-Fabric path passes the no-leak check but costs 14.0 ms for 2650 prims (and ~12 ms at 500 x 5 with
the wheel pose path that actually renders); see section 9.5 for the verdict.

The leak check and the real `out/usd/vehicles/<kind>.usda` instanceable-reference run in the original run **did not
complete**: the process crashed (SIGSEGV, exit 139) in the `combo_view_pi` write loop, which mixes `XFormPrim` warp
Fabric writes with PointInstancer USD array writes in one tick. Sections 8 and 9 state exactly what is therefore
unverified.

## 1. What ran

Image `valdrada-omniverse:4.5.0` (Isaac Sim 4.5.0, Kit 106.5, usdrt 7.5.1, `omni.replicator.core` 1.11.35), RTX 3090
24 GB, AMD Ryzen 5 2600 (6C/12T), 62 GB RAM. The machine was otherwise idle (no other Kit container; the run had an
exclusive GPU window). Script: `renderer/experiments/spikes/s3_pose_throughput.py`; raw log
`out/spikes/s3/full_run.log`; structured results were **not** written (the crash happened before the final JSON).

```
docker run --rm --name s3full --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/renderer/experiments/spikes/s3_pose_throughput.py \
  --out /workspace/valdrada/out/spikes/s3/full > out/spikes/s3/full_run.log 2>&1
```

Renderer configuration, measured from the process: `/omnihydra/useFastSceneDelegate = True`,
`/app/useFabricSceneDelegate = False`, `/rtx/post/aa/op` set to `0` (AA off), `/rtx/post/dlss/execMode = 0`. Kit is
started with `SimulationApp({"headless": True, "create_new_stage": False, "extra_args":
["--/omnihydra/useFastSceneDelegate=true"]})` and the stage is created with `ctx.new_stage()`; the default
`create_new_stage=True` still hangs headless in `_wait_for_viewport` (S3/S1, unchanged).
This is **OmniHydra**, not the USD scene delegate; that distinction decides which Fabric attributes are rendered.

Anonymous in-memory stage, 5904 prims, built in **61.5 s**:
`/World/U` (500 vehicle Xform roots with a 2 m cube `Geo` child + 4 wheel cubes each, 150 capsule walkers; translate +
orient ops), `/World/F` (the same 2650 written prims, flat: body cube / wheel cube / capsule, no children),
`/World/P` (7 PointInstancers: 1 body, 4 wheel instancers of 500, 1 walker, 1 marker; `def` Xform prototypes with
geometry children, outside the instancers), `/World/Real` (50 instanceable references to
`out/usd/vehicles/mini.usda`), ground slab, sun, one 1280x720 camera, 3 floating 8 m green markers (semantic classes
`building`, `scaffold`, `bridge`). The camera is aerial at (0,120,160) looking at (0,0,-20).

## 2. Per-tick write time, 100 ticks, 500 vehicles x 5 prims + 150 walkers

Pose generation is outside the timer; every numpy -> Gf/Vt conversion is inside it. `p50/p95` in ms.

| method | what is written | Sets/tick | p50 | p95 | mean | min | max |
|---|---|---|---|---|---|---|---|
| `usd_changeblock` | `xformOp:translate` + `xformOp:orient`, one `Sdf.ChangeBlock` | 5300 | **128.19** | **137.99** | 128.65 | 116.27 | 140.69 |
| `fabric_localmatrix` | OmniHydra `_localMatrix` (`Rt.Xformable.CreateLocalMatrixAttr`) | 2650 | **13.57** | **14.43** | 13.57 | 12.06 | 14.99 |
| `fabric_usdrt` | `_worldPosition` + `_worldOrientation` (`Rt.Xformable`) | 5300 | **14.13** | **15.99** | 14.30 | 12.89 | 17.13 |
| `fabric_primview` | `XFormPrim.set_world_poses(usd=False)`, 3 views / 6 warp launches | 6 launches | **1.507** | **1.789** | 1.563 | 1.440 | 1.945 |
| `point_instancer` | 7 instancers x positions + orientations (quath) | 14 | **1.099** | **1.398** | 1.134 | 0.900 | 1.621 |
| `combo_fabric_pi` | Fabric Sets bodies+walkers (1300) + 4 PI wheel instancers (8) | 1308 | **4.696** | **5.137** | 4.696 | 3.954 | 5.478 |
| `combo_view_pi` | XFormPrim bodies+walkers (4 launches) + PI wheels (8) | 12 | **CRASH** (SIGSEGV) | — | — | — | — |

Readbacks (last tick, world ground truth):
* USD: body error 0.0 m, **wheel error 2.9e-7 m** — the old world-in-local wheel bug is fixed (`make_poses` returns
  local offsets + `q_local = Ry(steer) * Rx(spin)` for the wheel children).
* `fabric_localmatrix`: body error 0.0 m.
* `fabric_usdrt`: body 0.0 m, wheel 0.0 m, quaternion |dot| = 0.99999998; **USD read-back after the Fabric write is
  (0,0,0)** — Fabric does not write back to USD.
* `fabric_primview`: body error 4.4e-6 m, quaternion |dot| = 0.99999994.
* `point_instancer`: 500 positions, body error 4.4e-6 m, quaternion |dot| = 1.00005 (quath, half precision).
* After the 100 plain-USD ticks, the first render step took **251.3 ms**: the USD change processing is deferred to the
  step, so the 128 ms is not the whole tick for that method.

Scaling note from the 20-vehicle smoke (`out/spikes/s3/smoke_attempt.log`, 110 prims):
USD 5.97 ms, `fabric_localmatrix` 0.61 ms, `fabric_usdrt` 0.61 ms, `fabric_primview` 1.48 ms, PI 0.70 ms. The
`XFormPrim` path is launch-bound, not prim-count-bound: 110 prims cost 1.48 ms, 2650 prims cost 1.51 ms.

## 3. Same-frame visibility (one `rep.orchestrator.step(rt_subframes=2)` after the write)

A labelled 8 m marker is moved left <-> right *through the method under test*; the single rendered frame is read from
the **semantic** and rgb annotators. "same frame" means the marker's semantic centroid is within 70 px of the
projection of the target position; the old position must not be the hit.

| method | trials | same frame | lag 1 | never | measured centroid / area |
|---|---|---|---|---|---|
| `usd_changeblock` | 4 | **4** | 0 | 0 | 938.0 / 341.0 px, 3751 px |
| `fabric_localmatrix` | 4 | **4** | 0 | 0 | 905.6 / 372.7 px, 4202 px |
| `fabric_usdrt` | 4 | **4** | 0 | 0 | 903.1 / 376.1 px, 2816 px |
| `fabric_primview` | 4 | **4** | 0 | 0 | 903.1 / 376.1 px, 2816 px |
| `point_instancer` | 4 | **0** | 0 | 4 | **639.5, 413.1 px, 2062 px at every trial** |
| `combo_fabric_pi` | not run | — | — | — | — |
| `combo_view_pi` | crashed at 547.5 s | — | — | — | — |

The PointInstancer result is the decisive finding: the 2062 labelled pixels sit at image centre in every trial — that
is the marker **prototype** (a visible `def` Xform under `/World/P/Protos`, at the world origin) being drawn directly.
The marker **instance** at the written position never appears. The same happened after wrapping every prototype in an
Xform and making them visible (the first attempt used invisible Cube/Capsule prototypes, which also drew nothing).
So, on this build, OmniHydra renders the prototype prims but not the `positions`/`orientations` instances.

**Replicator semantic segmentation still sees Fabric-moved prims**: yes. The `fabric_usdrt`, `fabric_localmatrix` and
`fabric_primview` markers were all found in the semantic plane in 4/4 trials; the semantic ids followed the Fabric
transform. The plain-USD path also stayed same-frame.

## 4. Cold start and compile

| phase | measured |
|---|---|
| `SimulationApp` headless start (`create_new_stage=False`) | 9.6 s |
| build the whole stage (5904 prims, 500+500 vehicles, PI, 50 refs) | **61.5 s** |
| Fabric attributes on 2650 prims | 0.4 s |
| XFormPrim views (500 + 2000 + 150 paths) | 3.3 s |
| first rendered frame after the render product (cold `RtPso` compile) | **~7.3 min** (render product at 508.7 s, warm at 511.9 s of a 0-based clock that includes the 61.5 s build; the Kit log waits on `RtPso async group async compilation` for ~440 s with 0 % GPU and 300-900 % CPU) |

The shader/PSO cache on this box is effectively cold (`/opt/ov/cache/DerivedDataCache` is only ~40 KB); budget
**8-15 min** for the first frame of any Kit process here, and do not conclude a hang from 0 % GPU during it.

## 5. Best method (the only passing one)

`isaacsim.core.prims.XFormPrim` — one batched object per group, `set_world_poses(usd=False)`, **p50 1.51 ms / p95
1.79 ms** for 2650 prims. (Isaac Sim 4.5 has no `XFormPrimView` class; `XFormPrim` is the batched one.)

```python
# setup once, after the stage exists (Fabric must already see the prims; an usdrt stage attached before the prims
# exist does not see them later - build the stage first, then attach)
from isaacsim.core.prims import XFormPrim

body_view = XFormPrim(["/World/F/Bodies/B%04d" % i for i in range(500)],
                      name="bodies", reset_xform_properties=False, usd=False)
wheel_view = XFormPrim(["/World/F/Wheels/W%04d_%d" % (i, w) for i in range(500) for w in range(4)],
                       name="wheels", reset_xform_properties=False, usd=False)
walk_view = XFormPrim(["/World/F/Walkers/P%04d" % j for j in range(150)],
                      name="walkers", reset_xform_properties=False, usd=False)

# per tick; numpy arrays are float32, quaternions are scalar-first (w, x, y, z), positions are WORLD metres
body_view.set_world_poses(positions=body_pos, orientations=body_quat, usd=False)
wheel_view.set_world_poses(positions=wheel_world_pos, orientations=wheel_world_quat, usd=False)
walk_view.set_world_poses(positions=walker_pos, orientations=walker_quat, usd=False)
```

The prims written this way must be the prims that carry the geometry (or have no children): `_world*` attributes are
absolute and **do not propagate to descendants**. For a prim with children (e.g. an instanceable vehicle reference
root) use the hierarchy-preserving local transform instead.

For a hierarchy root, `Rt.Xformable(prim).CreateLocalMatrixAttr()` (OmniHydra `_localMatrix`, one `Gf.Matrix4d` per
prim) is the working Fabric path; it was same-frame visible in 4/4 trials at **13.57 ms** per 2650 prims. Note that
`omni:fabric:localMatrix` (the Kit 106 IFabricHierarchy attribute) is **ignored by OmniHydra** — a measured attempt
using it read back correctly from Fabric but never moved the marker. Use `_localMatrix` (OmniHydra) when
`useFastSceneDelegate=true`, or the `omni:fabric:localMatrix`/IFabricHierarchy path only with the Fabric Scene Delegate
(`app.useFabricSceneDelegate=true`).

## 6. Pitfalls found (all measured)

1. **OmniHydra requires `--/omnihydra/useFastSceneDelegate=true`.** Without it the USD scene delegate renders from USD;
   a Fabric-only write is not visible. Isaac Sim's own `isaacsim.exp.full.fabric.kit` sets this.
2. **World vs local, and descendants.** `_worldPosition`/`_worldOrientation` are absolute and break the hierarchy for
   that prim: they moved a flat marker in 4/4 trials, but a reference root's descendant meshes would not follow.
   `_localMatrix` is the local-to-parent attribute that participates in the hierarchy.
3. **`omni:fabric:localMatrix` is FSD-only.** Under OmniHydra (`useFastSceneDelegate`) it is ignored for rendering.
   The two local-matrix attributes are different: `_localMatrix` (OmniHydra) and `omni:fabric:localMatrix`
   (IFabricHierarchy / Fabric Scene Delegate).
4. **PointInstancer under OmniHydra:** `positions` and `orientations` updated per tick (readback correct, 500 entries)
   do not produce drawn instances; a visible prototype is drawn at its own origin instead. `Vt.QuathArray.FromNumpy`
   also expects columns in **(x, y, z, w)** order, not USD's (w, x, y, z); without the reorder the orientations read
   back orthogonal (dot ~0) and are wrong. Prototype prims must be `def` Xforms with a geometry child; invisible
   prototypes are not replaced by instances.
5. **`XFormPrim` + PointInstancer in one tick segfaults.** `combo_view_pi` (warp `set_world_poses` + PI array writes)
   crashed with SIGSEGV inside `XFormPrim.set_world_poses`/the warp/Fabric path after the combo benchmark started;
   `combo_fabric_pi` (direct attribute Sets + PI) completed its 100 ticks. Do not mix the warp XFormPrim path with PI
   array writes in one frame on this build. `combo_view_pi` is now gated behind `--try-combo-view-pi` in the script.
6. **USD writes are deferred and slow.** 5300 Sets = 128 ms, and the first step after 100 ticks took 251 ms extra;
   this is 13x over the 10 ms bar. USD -> Fabric does not flow back: `UsdGeom.Xformable.ComputeLocalToWorldTransform`
   returns the USD value (identity for the Fabric-written flat prims), so post-write reads must use
   `XFormPrim.get_world_poses(usd=False)` or the Fabric attribute, never `get_transform` on USD.
7. **Headless start** still needs `create_new_stage=False` + `ctx.new_stage()`; the default hangs in
   `_wait_for_viewport` without a display.
8. **Cold PSO compile** is ~7.3 min on this machine (see section 4); it is CPU, not GPU, activity.

## 7. What is NOT verified (honest limits)

* **1000-tick leak check did not run.** The process crashed in the `combo_view_pi` write loop before the best method
  was selected, so there is no RSS / prim-count / GPU-memory series. The script's leak phase is implemented and should
  be run with `--skip combo_view_pi` (best method then `fabric_primview`) on a quiet machine.
* **The real `out/usd/vehicles/mini.usda` instanceable-reference run did not run.** The script builds 50 instanceable
  refs, places them with `_localMatrix` (the hierarchy path), and probes depth at the projected body centre; it also
  tests that a `_worldPosition` on the root does **not** move the descendant meshes (the doc says it should not). None
  of those numbers exist. The 50 refs were built (stage build completed) and the real pool was shown during warm-up;
  no pose sweep was executed.
* **PointInstancer cost is measured but useless for poses on this build** (instances not drawn). The 1.10 ms p95 is
  the array-write cost only.
* **Combo view+PI is not measured** (segfault at the first ticks); the 4.70 ms p95 of `combo_fabric_pi` is real, but
  its PI wheels would not be drawn for the same reason as section 3.
* One machine, one run, AA off, `rt_subframes=2`. The p95s are 100-tick statistics; the first render after the cold
  compile and the catch-up step after the USD writes are excluded from the write p95 by construction.

## 8. Pass/fail against the proposal (section 8.1)

**SUPERSEDED by section 9.** The `fabric_primview` PASS and the `XFormPrim` recommendation below are not usable in a
per-frame client loop: a bare `app.update()` after a warp write deadlocks and a 1000-tick warp run SIGSEGVs in
`rep.orchestrator.step`. This section records the original measurements only; use section 9 for the verdict.

Criterion: "<= 10 ms a tick for 500 vehicles x 5 prims with poses visible in the same frame".

* **PASS — `fabric_primview`** (SUPERSEDED by section 9: the warp path deadlocks/SIGSEGVs in a client loop): p50 1.51 ms, p95 1.79 ms, 4/4 same-frame semantic hits in the short-run test.
* **FAIL — plain USD**: p50 128.2 ms / p95 138.0 ms (12.8-13.8x over), although same-frame.
* **FAIL on time — Fabric per-prim Sets**: `_worldPosition`+`_worldOrientation` 14.13/15.99 ms (1.6x over),
  `_localMatrix` 13.57/14.43 ms (1.4x over); both same-frame.
* **FAIL on visibility — PointInstancer**: 1.10/1.40 ms but the instances are not drawn; only the prototype at the
  origin is.
* **Not measured — combinations**: `combo_fabric_pi` 4.70/5.14 ms (time pass, PI visibility fail by section 3);
  `combo_view_pi` segfault.

**SUPERSEDED by section 9.** The recommended client path is the batched `XFormPrim.set_world_poses(usd=False)` for every rendered prim, with the
geometry on the written prim (flat wheel/body prims, or a per-actor prim hierarchy whose leaves are written), plus
`_localMatrix` for any written prim that has children. At 1.5-1.8 ms it leaves the 10 ms budget with room for the
semantic/lamp primvar work of S6.

## 9. Completion run (2026-12-03): crash isolation, 1000-tick leak, real prototypes

Status: the open items of sections 1 and 7 are closed, but they change the verdict. The batched `XFormPrim` /
warp path that section 8 recommends is **not usable in a per-frame client loop** on this build: it deadlocks a bare
`simulation_app.update()` after ~2-6 writes and SIGSEGVs in `rep.orchestrator.step` in a longer run. The stable path is
direct USDRT/Fabric attribute Sets, and it does not meet the 10 ms bar at 500 x 5 when the wheels actually have to
move. Details and evidence below.

Runs (one Kit process at a time, same image and host as sections 1-4):

```
# probes (one process per case, no render unless stated); results out/spikes/s3/probe/run/
... /opt/isaac/bin/python .../s3_pose_throughput.py --quick --probe <case> --probe-ticks 20..60
# 1000-tick leak on the stable path, then the real pool in the same process; out/spikes/s3/completion2/
... s3_pose_throughput.py --leak-method fabric_localmatrix --leak-ticks 1000 --real-ticks 100
# real-only reruns; out/spikes/s3/completion3, completion4, completion5
... s3_pose_throughput.py --only-real --real-count 50 --real-ticks 100
... s3_pose_throughput.py --only-real --real-count 10 --real-ticks 100
```

### 9.1 Isolating the `combo_view_pi` SIGSEGV

Every case is a separate process (a SIGSEGV kills Kit without a Python traceback); the script writes
`s3_probe_<case>.json` after every step. `--probe-ticks` was 20-60; "hang" means exit 124 with the main thread blocked
in `SimulationApp.update` (confirmed by `faulthandler` via SIGUSR1: all worker threads idle in `concurrent.futures`,
main thread in `simulation_app.py:535 update`). `step` means `rep.orchestrator.step(rt_subframes=2, pause_timeline=True,
delta_time=0)`.

| case | writes per tick | between writes / frame pump | result |
|---|---|---|---|
| `view_only` | warp `XFormPrim` (bodies, wheels, walkers) | none | 40 ticks OK |
| `pi_only` | PointInstancer arrays | none | 40 ticks OK |
| `view_pi_noupdate` | warp, then PI | none | 40 ticks OK |
| `pi_view_noupdate` | PI, then warp | none | 40 ticks OK |
| `pi_only_update` | PI | bare `app.update()` | 20 ticks OK |
| `localmatrix_update` | direct `_localMatrix` Sets | bare `app.update()` | 20 ticks OK |
| `view_only_update` | warp | bare `app.update()` | **hang at tick 2** |
| `view_pi_update` | warp; PI | `app.update()` after each | **hang at tick 1 update** |
| `pi_update_view` | PI; warp | `app.update()` after each | **hang at tick 0-1 update** |
| `view_sync_update` | warp, `warp.synchronize()` | bare `app.update()` | **hang at tick 3** |
| `view_pi_sync_update` | warp+sync; PI+sync | `app.update()` | **hang at tick 2** |
| `pi_view_sync_update` | PI+sync; warp+sync | `app.update()` | **hang at tick 1** |
| `localmatrix_warp_update` | `_localMatrix` Sets, then warp | `app.update()` | **hang** |
| `fabric_pi_then_view_pi` | 40 x (Fabric Sets + PI, `app.update()`), then warp+PI, `app.update()` | yes | **SIGSEGV, exit 139, at combo tick 2** |
| `view_pi_render` | warp + PI | `rep.orchestrator.step(rt_subframes=2)` | 20 ticks OK |
| 1000-tick leak with `fabric_primview` (section 8's best) | warp | `step` + rgb readback each tick | **SIGSEGV in `orchestrator.step`**, died before the first 100-tick sample |

What this rules out and what it establishes:

* **Not an order-of-writes problem.** PI-then-warp, warp-then-PI, and warp alone all hang once a bare `app.update()`
  follows. `warp.synchronize()` does not help. The trigger is the warp (`XFormPrim`) write path plus a Kit app update,
  not the PointInstancer array writes (PI + `app.update()`, and PI + direct Fabric Sets + `app.update()`, are fine).
* **Not a PointInstancer visibility accident.** The 1000-tick crash used `fabric_primview`, which writes no PI at all.
* **`rep.orchestrator.step` is not a fix.** 20 ticks work; the 1000-tick loop and the 10-tick real-layout hybrid
  (`fabric_world` bodies + XFormPrim wheels, section 9.3) both end in SIGSEGV. This is a latent corruption that a
  short visibility test does not expose.
* **The stable interleaving is direct USDRT/Fabric Sets** (`CreateLocalMatrixAttr`, `CreateWorldPositionAttr`,
  `CreateWorldOrientationAttr`) with either `app.update()` or `step`. It survived every probe and the 1000-tick leak.
* **`simulation_app.update()` after an `XFormPrim.set_world_poses(usd=False)` call deadlocks.** In a client whose
  state-only ticks call `app.update()`, that is a hang, not a slow frame. If a warp write is unavoidable, the frame
  pump must be `rep.orchestrator.step(...)`, and the process still must not be expected to survive long runs.

Crash-free rule for M1: **do not put `XFormPrim`/warp writes and the frame pump in the same tick**, and prefer
direct Fabric Sets for every per-tick transform. The `combo_view_pi` crash in section 7 is one instance of this rule,
not a separate PointInstancer bug.

### 9.2 1000-tick leak check (stable path)

`--leak-method fabric_localmatrix`: 500 vehicles x 5 prims (2650 written prims) + 150 walkers, one
`_localMatrix` Set per prim plus `step`/rgb readback per tick. Sampled at tick 0 and every 100 ticks.

| tick | RSS MiB | GPU MiB (`nvidia-smi`) | USD prims | Fabric prims |
|---|---|---|---|---|
| 0 | 14037.8 | 4143 | 8871 | 8872 |
| 100 | 14098.4 | 4170 | 8871 | 8872 |
| 200 | 14098.7 | 4170 | 8871 | 8872 |
| 300 | 14098.8 | 4170 | 8871 | 8872 |
| 400 | 14098.8 | 4170 | 8871 | 8872 |
| 500 | 14098.9 | 4170 | 8871 | 8872 |
| 600 | 14098.9 | 4170 | 8871 | 8872 |
| 700 | 14098.9 | 4170 | 8871 | 8872 |
| 800 | 14098.9 | 4170 | 8871 | 8872 |
| 900 | 14098.9 | 4170 | 8871 | 8872 |
| 1000 | 14099.0 | 4170 | 8871 | 8872 |

* RSS: +61.2 MiB from tick 0 (+0.44 %) and +0.55 MiB from tick 100 to 1000 (+0.004 %). **Flat within 2 %**; the
  first-tick step is the Fabric/render warm allocation, not growth.
* GPU: +27 MiB by tick 100 (+0.65 %), then exactly flat for 900 ticks. **Flat within 2 %.**
* Prim counts constant at 8871 USD / 8872 Fabric. No prim churn.
* Write p50 **14.00 ms** / p95 15.50 ms (1000 ticks); full tick p50 94.70 ms / p95 97.84 ms (includes
  `step(rt_subframes=2)` and an rgb readback). The leak passes; the 10 ms write bar does not.

### 9.3 Real prototypes: `out/usd/vehicles/<kind>.usda`

Layout A (non-instanceable, the only one whose wheels can be posed) and Layout B (instanceable) were both built:
50 refs dealt round-robin over `mini, taxi, suv, van, boxtruck`. Measured prims: **/Sim 2931 prims (58.6 per
vehicle)**, **/SimI 51 prims (1.02 per vehicle**; instance children are not traversed).

**Instance proxies are read-only.** On Layout B, `IsInstanceProxy` is true for the wheel and Body prims, and both
`xformOp:rotateX` and `primvars:displayColor` writes fail with
`Cannot create property spec at path </SimI/Vehicles/V000/...>; authoring to an instance proxy is not allowed.`
A root `displayColor` write succeeds but has no effect: the prototype Body's own `displayColor` shadows it
(the inherited lookup still returns `(0.3564, 0.002125, 0.003035)`), and the rendered pixel did not change
(`root_tint_effect_max_channel_delta 0.0`). **No per-instance colour or wheel animation through an instanceable
reference.**

Per-tick write time, 100 ticks, pose generation untimed, 50 vehicles (the same stage as section 9.2):

| layout / path | Sets or launches per tick | p50 | p95 |
|---|---|---|---|
| body `_localMatrix` (50) + wheel `_localMatrix` (200), non-instanceable † | 250 Matrix4d Sets | **1.70** | **1.88** |
| body `_localMatrix` (50) + wheel world poses via one `XFormPrim` view (200) | 50 Sets + 1 warp | 1.11 | 1.36 |
| instanceable bodies only, `_localMatrix` (50) | 50 Sets | 0.38 | 0.42 |

† The 1.70 ms row times wheel `_localMatrix` writes that are **not rendered**: the marker probe below moved 1.4 px
for a spin of pi, so this row is not a cost for a visible wheel pose (the rendering wheel path needs 2 world-attribute
Sets per wheel).

Fabric readback: body translation error 0.0 m, wheel local-matrix translation error 0.0 m. Body same-frame visibility:
after one `step`, depth at the moved vehicle is 5.391 m against the 6.468 m ray (present), and at the old pixel
13.118 m against 8.749 m (absent); `same_frame: true`.

**Wheel Xforms inside a reference: which write reaches the renderer.** An emissive marker (0.22 m cube) was added
under `/Sim/Vehicles/V000/Wheels/W_FL`; its screen centroid was compared before and after a spin of pi:

| write on the inline wheel prim (non-instanceable reference) | marker moved | verdict |
|---|---|---|
| `_localMatrix` (`CreateLocalMatrixAttr`) | **1.4 px** | ignored by OmniHydra for the child wheel |
| USD `xformOp:rotateX` (USD edit, one step) | **0.1 px** | ignored in this one probe; a one-frame USD→Fabric delay was not excluded |
| direct Fabric `_worldPosition` + `_worldOrientation` | **41.6 px** | **works** |
| `XFormPrim.set_world_poses(usd=False)` on the wheel | **31.6 px** | works, but the warp path is unsafe (9.1) |

The local-matrix path moves the body root but not the wheel Xform children. USD `xformOp:rotateX` authored on the
inline wheel also did not move the marker, but that rests on **one probe of one frame** (write, one step, read); a
one-frame USD-to-Fabric delay was not ruled out, so treat USD xformOps as unverified rather than proven ignored.

**The working layout is: body root `_localMatrix` + wheel world pose via
`_worldPosition`/`_worldOrientation` Sets** (2 Sets per wheel). The same-frame body and wheel-spin changes are therefore
available, but at 2 Sets per wheel, not 1; wheel **steer** was not tested on the marker (section 9.7).

Cost at 500 x 5 with that working layout (body 500 Sets + 4 wheels x 500 x 2 Sets = 4500 Sets) is not directly
measured; the measured `fabric_usdrt` rate of section 2 (5300 Sets in 14.13 ms p50) puts it at **~12 ms**. The
50-vehicle equivalent (50 + 400 = 450 Sets) is **extrapolated at ~1.4 ms, not measured**: the 50-vehicle runs measured
250 Sets at 1.70 ms and 50 Sets + one warp at 1.11 ms, and no 450-Set row was run. The 1.1 ms hybrid is not usable
because its wheel half is the warp path that crashes.

### 9.4 Paint per instance

Non-instanceable reference: two neighbours' Body `displayColor` set to red and green before the frame. After one
`step`, the red car's Body samples `[184, 45, 45]` and the green car's `[0.08, 12.8, 0.08]`; the two instances clearly
have their own paint. `first_application_same_frame: true`.

Re-painting an already-drawn prim did **not** take effect in the same frame, nor one frame later, nor after a raw
`primvars:displayColor` attribute retry: the red car stayed red (`[127, 59, 44]` after the retry) while the other car
went dark red. **Open anomaly:** that other car was written red in the swap and changed from green
(`[0.08, 16.7, 0.08]`) to a much darker red (`[3.17, 1.82, 0.045]`), not the bright red of the first car, and this is
unexplained (reproduced in completion4 and completion5). One of the two repaint writes therefore partially applied
while the other did not; do not rely on a live repaint or assume a neighbouring instance stays untouched. For M1's
first-draw case this is acceptable because paint arrives on `actors.add`/spawn, before the slot's first draw; a live
paint change needs a material/primvar refresh path that this spike did not find.

Instanceable reference: per-instance paint is impossible (9.3); the only options are non-instanceable references or
one prototype per colour.

### 9.5 Verdict on the pass criteria

Criterion 1: **<= 10 ms a tick for 500 vehicles x 5 prims with poses visible in the same frame.**

* **FAIL.** The fast path (1.1-1.8 ms) is not stable: a bare `app.update()` after a warp write hangs, and a 1000-tick
  warp loop SIGSEGVs in `rep.orchestrator.step`; the 10-tick real-layout hybrid also ended in SIGSEGV. The stable
  direct-Fabric path costs **14.0 ms** p50 for 2650 `_localMatrix` Sets, and the layout that actually animates wheels
  needs 4500 Sets (body + 2 per wheel), **~12 ms** extrapolated at 500 vehicles. Poses written by the stable path are
  same-frame visible (body depth probe; wheel marker 41.6 px on a spin of pi, steer untested), so the failure is the
  time bar, not lag.
* For 400 in-radius vehicles (the proposal's own 100-400 estimate) the stable working layout is ~9.6 ms and would sit
  at the bar; that is an extrapolation, not a measured run.

Criterion 2: **no leak.**

* **PASS (narrow scope)** for the stable direct-`_localMatrix` path: 1000 ticks, RSS +0.44 % total (+0.004 % after
  warm-up), GPU +0.65 % then flat, USD and Fabric prim counts constant. **Scope:** these ticks write `_localMatrix` on
  2650 flat prims in a static stage — no add/remove, no reference/reattach, no world-attribute writes. M1's pattern
  (references + wheel world attributes + `actors.add`/remove/reattach) was **not** leak-tested, so this PASS does not
  cover it. The valid wheel world-attribute path uses the same direct-Set mechanism but its own 1000-tick series was
  not run; no leak is inferred from mechanism, not measured.

Criterion 3 (real prototypes) — **partially verified, not a clean PASS.** Body same-frame: PASS (depth probe). Wheel:
only a 0.22 m emissive **marker cube** moved by a **spin of pi** through `_worldPosition`/`_worldOrientation` was shown
to render (41.6 px); steer was never tested on the marker, and the real-tyre pixel-difference spin+steer test was
inconclusive (mean |delta| 3.3 in the wheel region vs 3.6 for the identical-pose restore, `same_frame: false`, in
completion3/4/5). Per-instance paint: first application at spawn is visible, but a live repaint did not apply and
changed the neighbouring car (open anomaly, 9.4), so the PASS covers first draw only. Instanceable references cannot
be posed or painted.

### 9.6 Recommended M1 write path (copy-pasteable)

Build the pools, then attach Fabric; per tick write body local matrices and wheel **world** poses with direct
`usdrt` Sets, then pump the frame with `rep.orchestrator.step`. Do not use `XFormPrim` per tick and do not call
`simulation_app.update()` in the same tick.

```python
# once, AFTER all prims exist (an attach before the prims does not see them later)
from usdrt import Usd as UUsd, Rt as URt, Gf as UGf, Sdf as USdf
ustage = UUsd.Stage.Attach(omni.usd.get_context().get_stage_id())
body_attrs = {p: URt.Xformable(ustage.GetPrimAtPath(USdf.Path(p))).CreateLocalMatrixAttr()
              for p in body_paths}
wheel_attrs = {}
for p in wheel_paths:
    xf = URt.Xformable(ustage.GetPrimAtPath(USdf.Path(p)))
    xf.CreateWorldPositionAttr(UGf.Vec3d(0, 0, 0))       # absolute world pose: the only inline-wheel path
    xf.CreateWorldOrientationAttr(UGf.Quatf(1, 0, 0, 0))  # that OmniHydra renders on this build
    wheel_attrs[p] = (ustage.GetPrimAtPath(USdf.Path(p)).GetAttribute("_worldPosition"),
                      ustage.GetPrimAtPath(USdf.Path(p)).GetAttribute("_worldOrientation"))

# per tick: body matrix = R(q_body) * T(body_pos), row-vector Gf convention;
# wheel world pos = body_pos + R_y(yaw) * pivot; wheel world q = q_body * R_y(steer) * R_x(spin)
for p, m in zip(body_paths, body_mats):
    body_attrs[p].Set(UGf.Matrix4d(*[float(x) for x in m.reshape(-1)]))
for p, pos, q in zip(wheel_paths, wheel_world_pos, wheel_world_q):
    pa, qa = wheel_attrs[p]
    pa.Set(UGf.Vec3d(float(pos[0]), float(pos[1]), float(pos[2])))
    qa.Set(UGf.Quatf(float(q[0]), float(q[1]), float(q[2]), float(q[3])))

# frame pump (the client's capture path): never simulation_app.update() in the same tick as a warp write
rep.orchestrator.step(rt_subframes=2, pause_timeline=True, delta_time=0.0)
```

Pitfalls, all measured here:

1. Fabric attach after the prims exist; `Usd.Stage.Attach(stage_id)` sees prims created before it, not after.
2. Body root with children needs `_localMatrix`; `_worldPosition`/`_worldOrientation` on a root do not propagate to
   descendants.
3. Inline wheel children: `_localMatrix` is ignored by OmniHydra, and USD `xformOp:rotateX` was ignored in a single
   one-frame probe (a one-frame delay was not excluded); use world attributes
   (2 Sets per wheel) or put the wheels outside the vehicle reference as separate prims.
4. `XFormPrim.set_world_poses(usd=False)` followed by `simulation_app.update()` deadlocks; in a long loop it SIGSEGVs
   even with `rep.orchestrator.step`. Do not mix it with PI array writes either (section 7's `combo_view_pi`).
5. PointInstancer instances are still not drawn under `useFastSceneDelegate` (section 3); the 1.1 ms array cost is
   not a usable wheel/crowd path.
6. Paint: author Body `displayColor` before the actor's first draw. A re-tint of an already-drawn prim did not update
   in 1-2 frames even via the raw attribute. Instanceable references cannot be tinted per instance at all.
7. Per-instance layout: non-instanceable references (58.6 prims/vehicle measured, 2931 prims for 50) are needed for
   editable wheels and paint; instanceable refs are only 1.02 prims/vehicle but freeze wheels and colour.

### 9.7 What remains unverified

* The 500-vehicle real-prototype layout (500 non-instanceable refs, ~29k prims) was not built; 50 were. The 500 cost
  is extrapolated from the 2650-Set benchmark and the 50-vehicle runs.
* Leak of the valid wheel world-attribute path was not run for 1000 ticks (same direct-Set mechanism as the passing
  leak, but not measured).
* The 41.6 px marker move proves the inline wheel world pose is rendered; the marker was spun by pi and **steer was
  never exercised on it**. A real tyre's dark, untextured surface made the direct pixel-difference spin/steer test
  inconclusive (mean |delta| 3.3 vs a 3.6 identical-pose noise floor), so steering visibility is not visually confirmed
  at all, only the transform's frame of reference.
* Live re-paint of an already-drawn prim (a material/primvar refresh mechanism was not found); the attempt also
  changed the neighbouring car to an unexplained dark red (9.4).
* One machine, one GPU, AA off, `rt_subframes=2`, cold PSO compile ~7 min per process; timings are for these runs.
