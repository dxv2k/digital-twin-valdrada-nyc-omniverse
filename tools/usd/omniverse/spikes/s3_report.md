# Spike S3 — per-tick pose write throughput (Isaac Sim 4.5, headless)

Status: **PASS for the primary criterion, on one method**: `isaacsim.core.prims.XFormPrim.set_world_poses(usd=False)`
(fast delegate, one batched warp call per body/wheel/walker group) wrote **500 vehicles x 5 prims + 150 walkers
(2650 prims) in p50 1.51 ms / p95 1.79 ms** per tick, and the written pose was found in the **same rendered frame in
4/4 trials** (semantic plane, 1280x720, AA off, `rt_subframes=2`). Everything else failed either the time bar (plain
USD 128 ms, Fabric per-prim `_worldPosition` 14.1 ms, OmniHydra `_localMatrix` 13.6 ms) or the same-frame bar
(PointInstancer instances were not drawn at all under the fast delegate; only their visible prototype was drawn at the
world origin).

The leak check and the real `out/usd/vehicles/<kind>.usda` instanceable-reference run **did not complete**: the process
crashed (SIGSEGV, exit 139) in the `combo_view_pi` write loop, which mixes `XFormPrim` warp Fabric writes with
PointInstancer USD array writes in one tick. Sections 8 and 9 state exactly what is therefore unverified.

## 1. What ran

Image `valdrada-omniverse:4.5.0` (Isaac Sim 4.5.0, Kit 106.5, usdrt 7.5.1, `omni.replicator.core` 1.11.35), RTX 3090
24 GB, AMD Ryzen 5 2600 (6C/12T), 62 GB RAM. The machine was otherwise idle (no other Kit container; the run had an
exclusive GPU window). Script: `tools/usd/omniverse/spikes/s3_pose_throughput.py`; raw log
`out/spikes/s3/full_run.log`; structured results were **not** written (the crash happened before the final JSON).

```
docker run --rm --name s3full --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/spikes/s3_pose_throughput.py \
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

Criterion: "<= 10 ms a tick for 500 vehicles x 5 prims with poses visible in the same frame".

* **PASS — `fabric_primview`**: p50 1.51 ms, p95 1.79 ms, 4/4 same-frame semantic hits.
* **FAIL — plain USD**: p50 128.2 ms / p95 138.0 ms (12.8-13.8x over), although same-frame.
* **FAIL on time — Fabric per-prim Sets**: `_worldPosition`+`_worldOrientation` 14.13/15.99 ms (1.6x over),
  `_localMatrix` 13.57/14.43 ms (1.4x over); both same-frame.
* **FAIL on visibility — PointInstancer**: 1.10/1.40 ms but the instances are not drawn; only the prototype at the
  origin is.
* **Not measured — combinations**: `combo_fabric_pi` 4.70/5.14 ms (time pass, PI visibility fail by section 3);
  `combo_view_pi` segfault.

The recommended client path is the batched `XFormPrim.set_world_poses(usd=False)` for every rendered prim, with the
geometry on the written prim (flat wheel/body prims, or a per-actor prim hierarchy whose leaves are written), plus
`_localMatrix` for any written prim that has children. At 1.5-1.8 ms it leaves the 10 ms budget with room for the
semantic/lamp primvar work of S6.
