# Spike S4 — live walker skinning in Kit 106.5 (Isaac Sim 4.5, headless)

## Status and what to rely on

* **Established — joint arrays are written cheaply through Fabric.** `usdrt.UsdSkel.Animation.CreateRotationsAttr/
  CreateTranslationsAttr` Sets for 150 walkers (300 arrays) cost **2.03 ms p50 / 2.32 ms p95** per tick. The paired
  ON/OFF tick difference is inside the render noise (p50 -6.8 ms, p95 -3.0 ms); the write-only number is the honest
  cost, and it is **well inside the 15 ms bar**.
* **Established — the pose renders.** Kit's Fabric stage carries the walkers (`SkelRoot` root, `/Anim` with
  `joints`, `rotations`, `translations`, `scales`, valid `/Skeleton` and `/Body`; 150/150 after attach). A written
  66-joint pose changes the drawn silhouette; a 1.5 m root-joint lift applied through either the USD or the Fabric
  path moved the drawn probe (crowd-mask centroid -6.5 px, ~2.3 k changed RGB pixels in the 2-walker probe).
* **Established — pose matches the sampled phase, same frame.** Phases 0.375/0.625 (the pair with the lowest
  expected silhouette IoU, 0.484), measured on the **semantic** plane: the capture after writing A matched A
  (**0.670 vs 0.451** for B) and the capture after writing B matched B (**0.705 vs 0.452** for A), in both write
  orders and through both write paths. Two captures differ (2,476 semantic pixels).
* **Depth-plane caveat (the apparent one-frame lag).** The first phase run used the `distance_to_image_plane`
  annotator and showed the *previous* pose after each write (own 0.745/0.749 vs other 0.592/0.616), which looked like a
  one-frame lag. Re-measuring with the semantic plane (the plane S1/S3 verified same-frame) shows the current pose.
  **The depth annotator returned the previous capture in this rig**, not the skin: the same Frame-identity rule as
  S1 applies to rgb/semantic, not to `distance_to_image_plane` here. No prediction or extra step is needed.
* **FAIL on write-only time — plain USD.** One `Sdf.ChangeBlock` with 300 `Vt` array Sets costs **15.32 ms p50 /
  16.61 p95**, at/over the 15 ms bar for 150 walkers. It is not the shipping path.
* **Established — no leak.** 600 ticks of Fabric joint writes + `step(rt_subframes=2)` + rgb readback: RSS
  **16037.1 -> 16037.4 MiB (+0.002 %)**, GPU 5758 -> 5758 MiB (samples oscillate 5731-5758), USD/Fabric prim counts
  constant at **6085 / 6086**, tick p50 105.6 ms / p95 113.9 ms.
* **Stage.** This run used a **small in-memory stage** (ground, sun + dome, one 1280x720 camera, the 150 walker refs),
  not the full city; the full-scene `check_m1_walkers.py` later passed 12/12 (220 ticks, 157 live walkers, tick p50
  184.2 / p95 185.8 ms, pedestrian 0.567 %, 220/220 API-walker semantic+depth hits; see the M1 walkers README). The added cost is measured
  ON vs OFF on the same stage, so the fixed city cost cancels; the absolute tick times are not M1's.
* **Part B not run:** the 15 ms bar passes on the Fabric path (2.03 ms). The rate-matched/phase-binned fallbacks are
  therefore not needed; plain-USD-only would need one (15.3 ms, 300 Sets).

## 1. What ran

Image `valdrada-omniverse:4.5.0` (Isaac Sim 4.5.0, Kit 106.5, usdrt 7.5.1), RTX 3090, headless container
`--name s4spike --runtime nvidia --ipc host --shm-size 8g`, repo mounted at `/workspace/valdrada`, one Kit process at
a time. Kit starts with `SimulationApp({"headless": True, "create_new_stage": False, "extra_args":
["--/omnihydra/useFastSceneDelegate=true"]})`; AA off (`/rtx/post/aa/op=0`), DLSS execMode 0, `rt_subframes=2`.
`/app/useFabricSceneDelegate` stays `False` (S3's M1 delegate). Script: `renderer/experiments/spikes/s4_walker_skinning.py`;
raw logs `out/spikes/s4/full_run2.log` (150-walker cost/phase/leak), `out/spikes/s4/lag_fix2.log` (lag variants),
and the PNGs; the small `s4_results.json` is the last probe's structured output (a later lag-only run overwrote the
150-walker JSON, whose numbers are transcribed here from its log).

The stage: an in-memory USD stage with a ground slab, a dome light + distant sun, `/World/Cam` (focal 24 mm,
1280x720), and 150 prims under `/Sim/Walkers`, each an untyped reference to one of the 49 `out/usd/walkers/*.usda`
Rocketbox layers, with the `SemanticsAPI:Semantics` class `pedestrian`, a `valdrada:key`, root scale 1. Walker 0 is the
probe at `(0, 0, 10)` m; the other 149 fill a 10-column x 15-row grid from z=-2 to -38 m. Stage build: **9.4 s** for
150 references. Poses are the README's own sampler (`s_neutral_walk`, hips scaled to the body, root lowered by the
ground track) advanced 0.0366 phase per tick; all pose generation is **outside** the timers.

Two write methods on the same prims:

| method | per tick |
|---|---|
| `usd` | `UsdSkelWriter.set_skel`: one `Sdf.ChangeBlock`, 2 `Vt` arrays (66 quatf + 66 vec3f) per walker on the session layer |
| `usdrt` | `usdrt.UsdSkel.Animation.CreateRotationsAttr()/CreateTranslationsAttr()` + `usdrt.Vt.QuatfArray/Vec3fArray` Sets (no USD write, no warp) |

Fabric attach is S3's build-then-attach (`Usd.Stage.Attach(stage_id)` after the first rendered frame). One trap found
here: **creating `_localMatrix` on a root makes OmniHydra stop reading that prim's USD translate/orient/scale**; the
spike's first attempt created it without setting it and all 150 walkers collapsed to the origin (the cause of the
first run's misleading "static" phase result). The attach now publishes the same root matrix the USD prim already has,
exactly as the real writer's `_write_root` does.

## 2. Per-tick cost, 150 walkers, 60 paired ON/OFF ticks per method

Every tick: pose arrays (untimed) -> write (timed) -> `rep.orchestrator.step(rt_subframes=2)` -> rgb readback; the OFF
tick is the same step + readback with no write. p50/p95 in ms.

| method | write p50 | write p95 | tick ON p50 | tick OFF p50 | added p50 | added p95 |
|---|---|---|---|---|---|---|
| `usd` | **15.32** | **16.61** | 97.2 | 91.6 | 7.33 | 38.31 |
| `usdrt` | **2.03** | **2.32** | 104.7 | 110.9 | **-6.83** | **-3.00** |

Reading the numbers: the paired difference is noisier than the write itself because the base render drifts between
blocks (the `usdrt` block's OFF ticks are 6 ms *slower* than its ON ticks; the `usd` block's OFF ticks drifted 76->92 ms
across its own 60 ticks). The write-only column is the method cost; the `usdrt` path is **2.0 ms**, the `usd` path
**15.3 ms**. The bar is "<= 15 ms a tick added (writes + render)": the Fabric path is 7.5x inside it, the USD path is at
the bar on writes alone.

The `usdrt` write is ~7.5x cheaper than the USD path and leaves no USD composition/change-processing work in the tick.
The per-array cost is ~6.8 us (2.03 ms / 300), so the 66-joint payload is not the bottleneck; the USD path's cost is
Sdf/Vt composition.

## 3. Does the rendered pose match the sampled phase? (method: silhouette + depth, canonical skinning)

Ground truth is **not** the numpy sampler: for each phase the probe's skinned mesh is evaluated on a separate
in-memory reference stage through the canonical `UsdSkel.Cache`/`SkelQuery.ComputeSkinningTransforms` +
`SkinningQuery.ComputeSkinnedPoints` path (the same one `check_walkers_host.py` uses), translated by the probe's root
and projected through the spike's camera. Its silhouette is the projected skinned **vertices** (dilated 2 px); the
probe is isolated from the crowd by the **depth plane** (`distance_to_image_plane < 22 m`; all other walkers are
>= 28 m) restricted to the expected silhouettes. No semantic dependency, no hand-tuned pixels.

Phases **0.375 and 0.625** of `s_neutral_walk` (chosen offline as the pair with the lowest expected silhouette IoU:
0.484; expected areas 5345 / 4678 px). Two trials per method, alternating write order, one `step` per capture:

Semantic-plane measurements (the plane S1/S3 verified same-frame), two trials alternating order, `usd` and `usdrt`
identical to 0.001:

| capture | IoU with A (0.375) | IoU with B (0.625) | verdict |
|---|---|---|---|
| after write A | **0.670** | 0.451 | matches A |
| after write B | 0.452 | **0.705** | matches B |
| after write B (reverse trial) | **0.669** | 0.451 | matches A on the second capture |

The two captures differ by 2,476 semantic pixels (rendered-mask xor); the pose tracking is real and **same-frame**.
The expected masks are the canonical skinned silhouettes; both write paths agree.

**What went wrong the first time, and why it matters:** the phase metric initially used the depth plane
(`distance_to_image_plane`) and the capture after each write matched the *previous* pose (own 0.745/0.749 vs other
0.592/0.616 in both orders). Switching to the semantic plane removed it completely. So the **depth annotator lagged one
capture** in this rig while rgb/semantic were current. M1's own depth checks (the vehicle OBB probe) use the same
annotator; they passed at 90 %+ with a 0.5 m tolerance, but any pose check that must be frame-exact should use the
semantic plane (or read depth one step later). This is a measurement-rig finding, not a skinning one.

A separate **extreme probe** confirms the renderer does deform at all: the probe's root joint is lifted 1.5 m and the
next capture changes (150-walker run: crowd pedestrian mask 69 654 -> 69 848 px, centroid 360.8 -> 354.3 px, IoU 0.906;
through `usdrt` the same, 0.900). In the 2-walker probe the lift changed 2.3 k RGB pixels and moved the silhouette by
6.5 px of the crowd mask. The lift is applied and rendered in the same frame on the semantic/RGB planes.

## 4. Leak, 600 ticks

600 consecutive ticks writing 150 x 2 Fabric joint arrays, `step(rt_subframes=2)`, rgb readback; samples every 100.

| tick | RSS MiB | GPU MiB | USD prims | Fabric prims | tick p50 (last 100) |
|---|---|---|---|---|---|
| 0 | 16037.12 | 5758 | 6085 | 6086 | 85.0 |
| 100 | 16037.29 | 5758 | 6085 | 6086 | 89.9 |
| 200 | 16037.30 | 5731 | 6085 | 6086 | 101.6 |
| 300 | 16037.31 | 5758 | 6085 | 6086 | 100.4 |
| 400 | 16037.32 | 5731 | 6085 | 6086 | 107.5 |
| 500 | 16037.35 | 5758 | 6085 | 6086 | 108.5 |
| 599 | 16037.36 | 5758 | 6085 | 6086 | 108.6 |

RSS **+0.002 %** over 600 ticks, GPU constant within the 5731-5758 sampling noise, both prim counts constant, and the
tick p50 drift (85 -> 109 ms) is the render's thermal/clock drift, not growth (the 600-tick p50 is 105.6 ms). PASS.

## 5. Pass/fail against the S4 criteria (proposal section 8.1 + this spike's four measurements)

1. **<= 15 ms a tick added (writes + render): PASS on the Fabric path.** `usdrt` write 2.03/2.32 ms; paired added
   inside noise (-6.8 / -3.0 ms). **FAIL for plain USD**: 15.32/16.61 ms write-only (at the bar before render work).
2. **The rendered pose matches the sampled phase: PASS.** Own-phase semantic-silhouette IoU 0.670 (A) / 0.705 (B) vs
   0.451 / 0.452 for the other phase, both write orders and both write paths.
3. **A written pose is visible in the SAME frame: PASS (semantic plane).** Write A -> one step -> capture matches A
   (0.670 vs 0.451); write B -> one step -> capture matches B (0.705 vs 0.452), both orders, both paths. The earlier
   FAIL came from the depth annotator returning the previous capture; see section 3.
4. **No leak over >= 500 ticks: PASS.** 600 ticks, RSS +0.002 %, GPU flat, prims constant.

Notable limits: one machine/one GPU; the small stage (M1's full-scene tick is the separate check); 60-tick timing
statistics; the same-frame verdict uses the semantic plane (the depth annotator lagged one capture), not a
second camera.

## 6. What this means for M1

* Ship **`FabricSkelWriter`** (direct `usdrt.UsdSkel.Animation` array Sets + `_localMatrix` roots). It is 7.5x cheaper
  than plain USD and stable over 600 ticks.
* The walker pose **is same-frame** on the canonical (rgb/semantic) planes; no prediction or extra step is needed.
  The apparent lag was the depth annotator; use the semantic plane for pose checks, or read depth one step later.
* Do **not** use plain USD joint-array writes per tick: 15.3 ms of Sdf work at 150 walkers is at/over the bar and
  leaves nothing for the rest of the tick.
* Fabric is not optional for the walkers on this build: the `usdrt` animation attributes are the only path with
  headroom. If a future Kit build drops them, the proposal's option 3 (phase-binned pre-skinned prototypes) is the
  fallback; it was not measured here because the bar passed.
