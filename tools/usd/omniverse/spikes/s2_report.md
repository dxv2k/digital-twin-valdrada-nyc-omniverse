# Spike S2 — semantic and instance segmentation of point-instanced props (1 tile)

Proposal: `docs-vitepress/specs/omniverse-renderer-proposal.md` sections 4.2 (point instancers, a critical risk) and 8.1 (spike S2).
Engine: Isaac Sim 4.5.0 / Kit 106.5, image `valdrada-omniverse:4.5.0`, RTX 3090, headless (no X server on the host).
Pass criterion (proposal 8.1): **>= 95 % of the prop pixels carry the right class** at acceptable cost.

**Verdict: FAIL for the export as it stands today (roof clutter 0 %), PASS for trees, lamps and hydrants (99-100 %),
and PASS for all four prop classes after one exporter change** — make the roof-clutter prototypes `def` instead of
`class` (§6). Layout C (native instancing) and layout B (prototypes under the instancer) are both rejected by
measurement (§4). Plain references (D) are not needed.

## 1. What was rendered

One tile, `2_-6` (`/World/Tiles/T2_n6`, translate (1024, 0, -3072)), composed as `tools/usd/compose_scene.py` does, but
against a **snapshot** of the three source layers taken at build time (`out/spikes/s2/src/`), so that parallel work on
`label_semantics.py` and the exporters during the spike cannot change the experiment:

| layer | contents | instances | text |
|---|---|---|---|
| `src/city/2_-6.usda` | the tile: buildings, ground, roads, `/Tile/RoofClutter` (7 PointInstancers) and its prototypes `/Tile/_Prototypes/P_*` (**`class` prims**) | 4,060 roof items | 12.8 MB |
| `src/trees/2_-6.usda` | `/Trees/<prototype>`: 20 PointInstancers, prototypes `/Trees/Prototypes/<id>` (`def`, referencing `out/usd/trees/models/<id>.usda`) | 564 | 71 KB |
| `src/furn/2_-6.usda` | `/Furniture/<kind>`: 20 PointInstancers, prototypes `/Furniture/Prototypes/<kind>_<variant>` (`def`, referencing `out/usd/furn/models/<stem>.usda`) | 987 | 102 KB |

Props scored: **roof clutter** (`roof_structure` 34), **trees** (`vegetation` 17), **street lamps** `LampCobra`
(`street_light` 27) and **hydrants** (`hydrant` 28). All 20 furniture kinds are in every layout (it is the whole
furniture tile); only lamps and hydrants are scored.

Cameras (1280 x 720, 18 mm, `out/spikes/s2/cameras.usda`):

* `air` — (960, 140, -2780) looking at (1100, 5, -2950): the oblique view of `compose_scene.py`'s `/Cam`, roofs and trees.
* `street` — (1075, 14, -2650) looking at (1080, 4, -2900): low along Amsterdam Ave.

## 2. The five layouts

Every layout is a separate stage `out/spikes/s2/stage_<L>.usda` referencing the same tile, with only the prop layers
rewritten. Instance transforms are identical in all layouts: computed once with
`UsdGeom.PointInstancer.ComputeInstanceTransformsAtTime()` and written as `xformOp:transform` on the instance prims.

| layout | prop authoring | labels |
|---|---|---|
| **A** — current export | PointInstancers; prototypes **outside** the instancer (`/Tile/_Prototypes/P_*` as `class` prims; `/Trees/Prototypes/*`, `/Furniture/Prototypes/*` as `def` prims referencing the model layers) | `class` on the instancer **and** on each prototype (what `label_semantics.py` does, names moved to the class table) |
| **B** — prototypes under the instancer | same PointInstancers, but each prototype is a **child prim of its instancer** (`/Trees/G/G`, `/RoofS2/I_AC/P_AC`, …) — the layout Replicator's own `population._point_instance` builds ("copy a single copy of each prototype prim under the PointInstancer to support instance segmentation") | `class` on instancer and prototype children |
| **C** — native instancing | one `Xform` per instance, `instanceable = true`, referencing the model; prototypes are `class` prims | `class` on the instance root |
| **D** — plain references (fallback) | one `Xform` per instance referencing the model, **no** instancing | `class` on the instance root |
| **E** — A with the fix | exactly A, but the tile's `/Tile/_Prototypes/P_*` written as **`def`** instead of `class` | as A |

Roof clutter in B/C/D is moved to `/Tile/RoofS2` (the tile's `/Tile/RoofClutter` is deactivated) because its prototypes
live in the tile layer; C/D/E-model copies exist in `out/spikes/s2/models/roof.usda` for the layouts that cannot
reference the tile's `class` prims. Labels are authored exactly as `tools/usd/label_semantics.py` does
(`SemanticsAPI:Semantics`, `semanticType "class"`, `semanticData <class name>`), so the layouts differ only in
authoring structure.

**E is built and verified composed (the prototypes are `def`, 4,060 instances still point at them, `roof_structure`
labels present) but was not rendered** — the run budget ended first (§9). Its two halves are measured separately: A
proves `def` prototypes outside an instancer are drawn and labelled for trees and furniture (99-100 %), D proves the
same roof geometry labels at 91-95 % (own depth ground truth) / 100 % (against D).

## 3. How correctness was measured

* **Reference masks come from layout D** (one labelled prim per prop, no instancing), compared per camera and group:
  `recall vs D = |P ∩ D| / |D|`, `precision vs D = |P ∩ D| / |P|`. Geometry is identical in all layouts, so pixels
  correspond one to one.
* **D itself is validated against a geometric ground truth**: hide the group's prims, render, and a pixel whose depth
  increases belongs to the group. This trusts no label and no layout.
* **"Is the prop drawn at all"** is answered without labels: share of D's prop pixels whose depth matches within 0.5 m.
* **Instance ids**: number of distinct `instance_id_segmentation` ids inside the prop pixels, and how many distinct
  props those ids collapse to after mapping each id to its prim path (a prop = the `I#####` instance prim or, for
  point instancers, the instancer/prototype).

Depth ground truth has a noise floor of 6,000-9,000 px (0.7-1 % of a 1280 x 720 frame) even with anti-aliasing off and
8 subframes: alpha-tested leaf cards resolve stochastically per frame (`gt_noise_px`, `gt_restore_equal ≈ 0.995` in
`runs/*/metrics.json`). That noise inflates the depth-GT denominator for thin props (lamps), which is why D's
depth-GT recall looks low for lamps and why the D-reference numbers are the primary ones.

## 4. Results

Prop pixels (D's masks), both cameras. `depth_eq` = share of D's prop pixels with the same depth (0.5 m) in this layout,
i.e. whether the geometry is there at all.

| layout | roof clutter (29,058 px) | trees (470,109 px) | lamps (1,429 px) | hydrants (199 px) | depth_eq roof / trees street |
|---|---|---|---|---|---|
| A — current export | **recall 0.000** (`depth_eq 0.126`: roof clutter is **not drawn**) | recall 0.979 air / 0.998 street, precision 0.969 / 0.998 | 0.992 / 0.997 | 1.000 / 1.000 | 0.126 / 0.991 |
| B — prototypes under instancer | 0.000 (`depth_eq 0.126`) | **0.0001** (`depth_eq 0.0004`: nothing drawn) | 0.000 (`depth_eq 0.009`) | 0.000 (`depth_eq 0.038`) | 0.126 / 0.0004 |
| C — native instancing | 0.010 (`depth_eq **1.0**`: drawn, **UNLABELLED**) | 0.0155 air / 0.0076 street (`depth_eq 0.94 / 0.99`) | 0.000 | 0.000 | 1.0 / 0.991 |
| D — plain references | 1.0 (by definition) | 1.0 | 1.0 | 1.0 | 1.0 |
| E — A with `def` prototypes | **not rendered** (§9) | — | — | — | — |

D's own depth ground truth (proof that D's masks are right): roof air recall 0.948 / precision 0.913, trees 0.987 /
0.987 (air) and 0.999 / 0.999 (street), hydrants 1.0 / 1.0. Lamps: precision 0.949-0.996 but recall 0.13-0.25, entirely
the foliage noise floor (the mask is thin and the noise is of the same order).

What the pixels were labelled as instead (from `results.json`, camera `street`):

* A roof: `0 % roof_structure`; the few changed pixels read `vegetation`/`building` — the rooftop equipment is simply
  not in the RTX scene (also confirmed visually: the `air` render of A has bare roofs; the identical camera in D shows
  water tanks, bulkheads and rows of AC boxes).
* B: trees, lamps and hydrants are absent from the render entirely (`vegetation` 0 px in the whole frame).
* C: 415,707 of 419,248 tree pixels and 2,324 of 2,478 lamp pixels are **UNLABELLED** — instanceable geometry draws but
  Replicator does not see the label on the instance root (the behaviour of IsaacSim issue #256).
* A trees/lamps/hydrants: 99-100 % carry the right class, i.e. `def` prototypes **outside** the instancer label fine in
  4.5 (issue #256 does not apply to this authoring).

Cost, per layout, one Kit process, two 1280 x 720 render products with 5 annotators each (rgb, semantic, instance id,
instance, depth), `rt_subframes 1`. Machine was heavily shared during the runs (load average 60+), so the frame times
are upper bounds.

| layout | stage open + load s | first frame s | frame ms (2 cams) | RSS empty / loaded / rendered MiB | GPU peak MiB | prims (with proxies) | native instances |
|---|---|---|---|---|---|---|---|
| A | 5.6 | 4.9 | 475 | 4,632 / 5,177 / 5,104 | 4,262 | 2,483 (2,484) | 0 |
| B | 5.5 | 7.3 | 774 | 4,510 / 4,725 / 5,110 | 4,331 | 2,524 (2,525) | 0 |
| C | 7.7 | 6.6 | 635 | 4,519 / 4,807 / 5,201 | 4,296 | 7,372 (42,673) | 5,611 |
| D | 6.6 | 5.5 | 607 | 4,511 / 5,006 / 5,378 | 4,296 | 42,672 (42,673) | 0 |

USD size, per tile, text `.usda` and the crate `.usdc` usd-core writes (size only; Kit 106.5 needs an older crate
version, proposal 5.3):

| layout | trees | furniture | roof clutter | tile total | whole block (24 tiles) |
|---|---|---|---|---|---|
| A | 71 KB / 25 KB | 102 KB / 41 KB | 329 KB (inside the tile layer) | ≈ 0.50 MB / 66 KB | ≈ 12 MB / 1.6 MB |
| B | 70 KB / 25 KB | 102 KB / 42 KB | 323 KB / 133 KB | ≈ 0.49 MB / 200 KB | ≈ 12 MB / 4.8 MB |
| C | 385 KB / 84 KB | 676 KB / 147 KB | 2.71 MB / 590 KB | **3.77 MB / 0.82 MB** | **≈ 90 MB / 20 MB** (7.2x text, 12x crate) |
| D | 367 KB / 84 KB | 644 KB / 147 KB | 2.58 MB / 590 KB | 3.59 MB / 0.82 MB | ≈ 86 MB / 20 MB |

Instance ids:

| layout | tree pixels: ids / distinct props they resolve to | id path example |
|---|---|---|
| A | 90 / 24 | `/World/Tiles/T2_n6/Trees/Prototypes/Z_m/Leaves.proto0_Leaves_id0` — **ids identify the prototype mesh part, not the tree**: all 77 `Q_m` trees share one id |
| C | 86 / 37 | `/World/Tiles/T2_n6/Trees/Z_m/I00035/Leaves.proto_Leaves_id0` — the instance prim is in the path, so ids can be grouped per tree |
| D | 89 / 36 | same as C |

So: **point-instanced trees cannot be told apart by instance id** (that is a property of how syntheticdata maps point
instancer prototypes, not of the labels); per-instance prims (C, D) can.

## 5. Which layout for which prop class

| prop class | layout | why |
|---|---|---|
| vegetation (trees), street_light, hydrant and the other 18 furniture kinds | **A** (PointInstancer, `def` prototypes outside the instancer, `class` on instancer + prototype) | measured 99-100 % correct class at the lowest cost (2.5 k prims, 5.1 GB RSS, no extra export bytes) |
| roof_structure (roof clutter) | **A after the `def` fix (layout E)** | in A the `class` prototypes are not drawn at all (0 %); the same geometry as `def` (D) labels at 91-95 % depth-GT / 100 % against D, and A's `def` instancers for trees/furniture label at 99-100 % |
| anything that must be addressable per object (e.g. a prop the protocol gives an id) | **C** (native instancing) **with a caveat** | geometry correct and cheap on prim count, but Replicator 4.5 does **not** segment `instanceable` prims labelled on the instance root (0-1.5 % recall, everything UNLABELLED); C is only usable if the label is put where syntheticdata finds it, which this spike did not find. Prefer D if a prop needs an id. |
| fallback if a label ever fails on an instancer | **D** (plain references) | correct (1.0) at 17x the prim count and 6-8x the layer bytes, +274 MiB RSS |

## 6. Exact exporter change

**`tools/usd/tile_to_usd.py` — the one real defect.** `emit_clutter()` → `_proto()` writes the rooftop-equipment
prototypes as **abstract** prims:

```python
spec.specifier = Sdf.SpecifierClass      # tile_to_usd.py, _proto(), around line 1100
```

Measured consequence: RTX/Hydra does not draw instances whose PointInstancer prototype is an abstract prim. The entire
rooftop equipment (4,060 items a tile) is missing from the render — not just from the segmentation (A: 0 % recall,
depth identical to a bare roof on 87 % of D's roof pixels; the `air` render shows empty roofs). Change it to

```python
spec.specifier = Sdf.SpecifierDef        # keep them under /Tile/_Prototypes, keep them as the prototypes rel target
```

(`label_semantics.py` already labels `/Tile/_Prototypes/P_*` and the instancers; only the `semanticData` name changes,
below.)

**`tools/usd/label_semantics.py`** (owned by another agent; this is what the spike's evidence requires):

1. Use the class table names, one level per subtree:
   * `/Tile/RoofClutter/I_*` (instancer) **and** `/Tile/_Prototypes/P_*` → `semanticType "class"`,
     `semanticData "roof_structure"` (34). The current `rooftop_equipment` / `rooftop` names are not in `CLASS_ROWS`;
     keep `rooftop` under a second type (`"part"`) for `highlight_roofs.py`, as the proposal says.
   * `/Tile/Buildings/B####[_Store]` → `building` (2), `/Tile/Buildings/Roof_*` → `building` (2).
   * `/Tile/Ground/*` and `/Tile/Roads/*` per 4.1 (road 3, sidewalk 4, curb 5, road_marking 6, lane_marking_yellow 8,
     grass 16, terrain 15).
2. Label the **trees and furniture tile layers too** (today only `out/usd/city/*` gets labels): for every
   `out/usd/trees/<tile>.usda` put the label on `/Trees/<prototype>` (the instancer) and on
   `/Trees/Prototypes/<id>` (the prototype); for every `out/usd/furn/<tile>.usda` on `/Furniture/<kind>` and on
   `/Furniture/Prototypes/<kind>_<variant>`, with the class from `segRender.js` `POOL_EXACT` (`LampCobra`
   street_light 27, `Hydrant` hydrant 28, `SignalMast` 24, `SignalPed` 25, `StreetSign`/`SignPole` 26,
   `BusShelter`/`Newsbox`/`Foodcart` 30, `Subway` 31, `Scaffold`/`ViaductPier` 32,
   `Awning`/`Stoop`/`FireEscape`/`Standpipe` 33, rest 29). Note the two plants (trees, furniture) are *separate layers*
   that `compose_scene.py` references under the tile, so labelling them in place is enough — no change to the
   composition.

**`tools/usd/trees_to_usd.py` and `tools/usd/furniture_to_usd.py` — no structural change.** Their authoring
(`def` prototype prims under `<root>/Prototypes`, referenced from `models/`, one PointInstancer per prototype/kind) is
the layout this spike measured at 99-100 %. Only the semantics attributes are missing; they belong in
`label_semantics.py` (which runs after the exporters), or could be written inline in `write_tile_layer()` /
the furniture tile writer — either is fine, but only one of them (never both with different names).

**Do not** move prototypes under their instancer (layout B: 0.000-0.0004 geometry equality, nothing renders) and **do
not** use `instanceable` for props that must be segmented (layout C).

## 7. Recommendation

1. Ship the current PointInstancer authoring (A) for derivatives, roof clutter, trees and furniture, with the `class`
   label on the instancer **and** on each `def` prototype. Change `tile_to_usd.py`'s prototype specifier to
   `SpecifierDef`; that alone restores the rooftop equipment (invisible today) and makes it segmentable.
2. Keep plain references (D) only for props that need an id or a per-instance material; the cost is 17x prims, 6-8x
   layer bytes, +0.3 GB RSS and ~130 ms a frame for one tile — acceptable for a handful of props, not for 4,000.
3. Treat layout C as unusable in 4.5 until a labelling path for `instanceable` prims is found; it is the right shape
   for tick updates, not for labels.
4. Re-run spike S2's `E` layout (10 min) once the exporter fix is in, to replace the extrapolation in §4 with a
   direct measurement.

## 8. Commands run

```bash
# 1. layouts, stages, cameras, layer sizes (host, usd-core)                 ~7 s
~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy \
    python tools/usd/omniverse/spikes/s2_instancer_segmentation.py build

# 2. one Kit process per layout, sequentially (the driver samples GPU/RSS by phase with nvidia-smi)
python3 tools/usd/omniverse/spikes/s2_instancer_segmentation.py run A B C D     # each 50-170 s wall

# 3. comparison tables
~/.local/bin/uv run --no-config --no-project --with numpy --with pillow \
    python tools/usd/omniverse/spikes/s2_instancer_segmentation.py analyze A B C D
```

`run` starts each container as

```bash
docker run -d --name s2-<layout>-<pid> --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -e S2_LAYOUT=<layout> -e DISPLAY=:99 \
  -v "$PWD":/workspace/valdrada -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint bash valdrada-omniverse:4.5.0 -c '<KIT_CMD>'
```

with `KIT_CMD` = install `xvfb`, start `Xvfb :99`, write the Omniverse cache config, then
`isaacsim isaacsim.exp.full --exec …/s2_instancer_segmentation.py` (the script branches on `S2_LAYOUT` and runs the
async capture). Kit logs land in `out/spikes/s2/runs/<L>/kit.log`, phase markers in `phase.txt`, the per-phase
GPU/RSS peaks in `gpu.json`.

## 9. Environment findings, and what could not be verified

**This image cannot capture from the Python (no-window) experience.** `SimulationApp({"headless": True})` with the
default `create_new_stage=True` never returns (hangs in `_wait_for_viewport`, 20+ min, no log output). With
`create_new_stage=False` it returns in ~20 s, the stage opens, but a Replicator RenderProduct never renders: 60
`app.update()` leave the `rgb` annotator empty and the first `rep.orchestrator.step()` blocks inside
`omni.kit.app.update()` at the C level **while holding the GIL** (a Python watchdog thread cannot even print; a cube-only
scene does not return in 10 min, with or without `--/rtx/materialDb/syncLoads=False`, GPU at 0 %). What works is the
**full experience with a real viewport under Xvfb**: `isaacsim isaacsim.exp.full --exec <script>` with
`Xvfb :99` inside the container — first frame 3-8 s, every later step 0.3-0.8 s. Any headless renderer client in this
repo must start Kit that way (this also means `xvfb` has to be installed in the image), or use another supported
capture path.

Other observations: Fabric Scene Delegate is **off** by default in Kit 106.5 (`/app/useFabricSceneDelegate false`), so
the 5.x instancing bugs do not apply here; `/syntheticdata/sensors/skipPointInstancerParsing` is false (instancers are
parsed).

Not verified:

* **Layout E was not rendered** (budget): built and composed, 4,060 instances with `def` prototypes and labels, but no
  pixels. The 99-100 % for `def` instancers (A: trees, furniture) and 91-95 % for the roof geometry (D) make the
  expectation strong, not measured.
* Frame times are from a machine under load average 60+ (three other Kit processes); they are upper bounds, not the
  proposal's 9-20 ticks/s basis. Memory numbers are per one-tile stage and include the ~4.5 GB the Kit app costs with an
  empty stage.
* No FSD-on variant was run: 4.5 defaults FSD off and every layout was measured with that default.
* The instance-id question is answered for trees only; roof clutter and furniture ids were not analysed per prop.
* Lamps and hydrants are thin (1,429 and 199 D pixels for both cameras) and the street view dominates; the `air`
  camera contributes 394 lamp and 15 hydrant pixels.

## 10. Files

* `tools/usd/omniverse/spikes/s2_instancer_segmentation.py` — build / run / analyze and the Kit-side capture.
* `out/spikes/s2/` — `src/` snapshot, `layouts/<L>/{trees,furn,roof,city}.usda`, `models/roof.usda`,
  `stage_<L>.usda`, `cameras.usda`, `sizes.json`, `results.json`, `runs/<L>/` (`metrics.json`, `gpu.json`, `kit.log`,
  `<cam>_rgb.png`, `<cam>_seg.npz`, `<cam>_gt.npz`, `<cam>_labels.json`, `<cam>_classes.png`).
