# Semantic uid census — Omniverse export

Host-only, read-only census of `out/usd/scene.usda` (the 24-tile block composed by `tools/usd/compose_scene.py`),
run 2026-12-06. It uses plain usd-core, mirrors `valdrada_omni.scene.semantic_instances` exactly, and validates its
per-class count against that function (the tables below are the output of that check). No Kit, GPU or Docker was
used, and no exported layer was modified.

```sh
cd /tmp
~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/uid_census.py \
  --json /tmp/uid_census.json
```

## Result

The exported stage needs **137,774** semantic uids: **18,796** labelled prims plus
**118,978** PointInstancer instances. `SdStageSemanticInstanceMapping` stops at
`0xfffd` = **65,533** uids, so the stage overflows and Kit writes no annotator data at all. The live host
releases `roof_structure` (314 prims, 90,406 uids); the result is
**47,368** stage uids, which matches the M0 measurement in `README_M0.md`. With the default ground release
as well (`scene.fit_semantic_budget` calls `release_ground_labels`), a fresh stage measures **45,845** uids.

Headline numbers:

| state | stage uids | tile uids | far-ring uids |
|---|---:|---:|---:|
| (a) as exported | **137,774** | 130,377 | 7,397 |
| (b) roof_structure released (M0 host) | **47,368** | 39,971 | 7,397 |
| (c) also tree/furniture PointInstancer labels released | **17,633** | 10,236 | 7,397 |
| (c2) also tree/furniture prototype labels released | **16,398** | 9,001 | 7,397 |
| Strategy 1 route 1 (merged geometry): one class carrier prim per tile, all labels | **457** | 454 | 3 (classes) |
| Strategy 1 route 2 (labelled parent Xform per class per tile; instances still charged) | **119,435** | 119,432 | 3 (classes) |
| Strategy 2: one uid per labelled prim (hypothetical; see §5.2) | **18,796** | 11,399 | 7,397 |
| Strategy 3: class-id texture/primvar | **1,000** | 0 | 0 |

The 60,000 target minus 5,000 for actor pools leaves **55,000** scenery uids. The actor pools actually need
**1,000** uids (800 vehicle slots + 200 walker slots, one labelled root each), so the 5,000 reserve has
4,000 spare. Under that budget:

- The live host state fits **33 tiles at the mean / 21 at p95** (28 / 18 if the 7,397-uids far ring must also be
  resident). It fits the actual 24-tile block, but **not the 37-tile unload ring**.
- Strategy 1 route 1 (merged geometry) fits **2,907 tiles at the mean / 2,750 at p95** (2,516 / 2,380 with the
  far ring). That covers every streaming ring; it does not cover all **3,532** near tiles at once
  (3,532 × 18.92 + 1,000 = **67,814** mean, **71,640** p95 uids).
- Strategy 1 route 2 (one labelled parent Xform per class per tile, descendants unlabelled) fits only **11 tiles
  at the mean / 6 at p95** (9 / 5 with the far ring). Kit still charges every PointInstancer instance under the
  inherited label: **119,435** stage uids. It saves the ~18.3 k per-prim label carriers, not the instances; the
  roof release is still required and 3,532 tiles project to 17.6 M uids.
- Strategy 2 may sound like an authoring change but is not: Kit already receives one label per instancer and still
  charges every instance (118,978 of them). Even if it did not, 3,532 tiles project to 1.68 M uids.
- Strategy 3 is the only labelling scheme that puts all 3,532 tiles under 60,000 (1,000 actor uids).

**Recommendation:** adopt Strategy 1 **route 1** for static scenery now — merge the instances of each class into
one carrier per class per tile — and keep per-instance labels only for actor pool roots. It is the only class-only
route whose uid count (457) clears the cap; route 2 does not reduce the count (119,435 uids) and does not remove
the roof release. Merging the instances also stops `roof_structure` from overflowing the table, so its label release
is unnecessary, and route 1 fits the unload ring with ~1.7 k uids. Do not pursue Strategy 2 as an authoring-only
change, and do not adopt route 2 expecting the 457 figure. Whole-city 3,532-tile residency needs Strategy 3
(class-id texture/AOV), which is unproven in this pipeline and should be a spike, not a drop-in; it is not required
for the 20–37-tile streaming ring.

**Owner decision — class-only static scenery vs the documented static-instance rows.** Route 1 — like Strategy 3
— gives class-only static scenery: one class per pixel, no per-object id for trees, street furniture, roof clutter
or buildings.
That matches Unreal, which labels only road users (parity spec row 33), but it does not match the documented
Python API's per-instance rows: `docs/api/python_api.md` (~96–105) documents `ObjectLabel` instance rows for
trees, street furniture and buildings (`actor_id` 0; trees and furniture carry `location`), and those are thing
classes in `client/src/perception/segRender.js` (`vegetation`, `street_light`, `street_furniture`, `hydrant`,
`scaffold`, `building_appurtenance`, `roof_structure`, …). The API's actor ids are unaffected by this choice: each
pool root keeps its own `SemanticsAPI` (`pools.py:481`, `walker_pool.py:477`), so vehicle and walker ids stay
intact. Choosing route 1 therefore accepts that this pipeline can never serve the documented static-instance
rows; choosing those rows means keeping ≥119 k uids and the roof release and not reaching the streaming ring.
This is an owner decision, not an implementation detail.

## 1. Counting rule and scope

The census is the same walk as `scene.semantic_instances`:

- every prim with `semantic:<instance>:params:semanticType = "class"` contributes **1** uid (including labelled
  prototypes and labelled PointInstancers);
- a labelled `UsdGeom.PointInstancer` contributes **one uid per `protoIndices` element**, even though the label is
  authored once; an unlabelled PointInstancer inherits the nearest labelled ancestor's class first;
- the script sums its per-tile, per-source and far-ring buckets and compares the per-class table with
  `scene.semantic_instances(stage)`; a mismatch is a hard error, and it did not occur.

Per-tile attribution is `/World/Tiles/T<tx>_n<tz>/…`; prims below `Trees` and `Furniture` are attributed to those
source layers, everything else in a tile to `city`. Prims outside `/World/Tiles` are the far ring and are never
mixed into per-tile means. All 24 `out/usd/city/*.usda` tile layers are referenced by the stage and all 24 composed
tiles have a layer; `0_-8` is the declared missing tile in the 5×5 radius-2 block (`city.usda` `missingTiles`).

One documentation number is stale or loosely worded, and the measurement here supersedes it:

- `README_M0.md` says "1,006 rooftop AC/vent point instancers". 1,006 is the total number of labelled
  PointInstancers in the stage: 157 roof, 460 tree, 389 furniture. `roof_structure` is 314 labelled prims (157
  instancers + 157 prototypes) and 90,092 instance uids, for 90,406 uids.

## 2. Per class, whole stage

`prims` counts prims carrying a class label; `PI instances` counts `protoIndices`; uids are their sum. The
carrier column shows layer and `prims+instances`. `building` and `terrain` include the far ring; the per-tile
tables below exclude it.

| class | labelled prims | PI instances | uids | carriers (prims+instances) |
|---|---:|---:|---:|---|
| `roof_structure` | 314 | 90,092 | 90,406 | city 314+90,092 |
| `building` | 14,728 | 0 | 14,728 | city 7,408+0; far 7,320+0 |
| `vegetation` | 920 | 10,376 | 11,296 | trees 920+10,376 |
| `building_appurtenance` | 379 | 7,787 | 8,166 | furn 379+7,787 |
| `traffic_signal` | 92 | 2,964 | 3,056 | furn 92+2,964 |
| `street_light` | 46 | 2,728 | 2,774 | furn 46+2,728 |
| `street_furniture` | 278 | 1,574 | 1,852 | furn 278+1,574 |
| `street_sign` | 85 | 1,684 | 1,769 | furn 85+1,684 |
| `hydrant` | 120 | 1,355 | 1,475 | furn 120+1,355 |
| `road` | 1,452 | 0 | 1,452 | city 1,452+0 |
| `scaffold` | 46 | 176 | 222 | furn 46+176 |
| `bus_shelter` | 48 | 117 | 165 | furn 48+117 |
| `pedestrian_signal` | 40 | 70 | 110 | furn 40+70 |
| `subway_entrance` | 30 | 55 | 85 | furn 30+55 |
| `terrain` | 68 | 0 | 68 | city 24+0; far 44+0 |
| `water` | 33 | 0 | 33 | far 33+0 |
| `curb` | 24 | 0 | 24 | city 24+0 |
| `grass` | 24 | 0 | 24 | city 24+0 |
| `sidewalk` | 23 | 0 | 23 | city 23+0 |
| `road_marking` | 23 | 0 | 23 | city 23+0 |
| `lane_marking_yellow` | 23 | 0 | 23 | city 23+0 |

Totals: **18,796 labelled prims + 118,978 PI instances =
137,774 uids**. The far ring is 7,397 uids: building 7,320, terrain 44, water 33.

## 3. Per tile

Tile uids under the variants defined in §5.1. `classes` is the number of distinct labelled classes present, i.e. the
Strategy 1 route 1 uid demand for that tile; `labelled prims` is the Strategy-2 demand.

| tile | labelled prims | classes | (a) exported | (b) roof released | (c) tree/furn instancers released | (c2) all tree/furn labels released |
|---|---:|---:|---:|---:|---:|---:|
| `0_-7` | 37 | 8 | 63 | 63 | 28 | 16 |
| `0_-6` | 195 | 19 | 2,122 | 670 | 151 | 104 |
| `0_-5` | 405 | 20 | 6,267 | 1,886 | 353 | 300 |
| `0_-4` | 548 | 20 | 8,685 | 2,350 | 497 | 445 |
| `1_-8` | 177 | 19 | 1,201 | 558 | 138 | 102 |
| `1_-7` | 265 | 19 | 3,314 | 1,046 | 215 | 164 |
| `1_-6` | 284 | 19 | 4,764 | 1,228 | 235 | 179 |
| `1_-5` | 327 | 19 | 5,024 | 1,299 | 277 | 220 |
| `1_-4` | 609 | 19 | 7,874 | 2,165 | 559 | 508 |
| `2_-8` | 376 | 20 | 4,446 | 1,114 | 324 | 267 |
| `2_-7` | 415 | 20 | 4,573 | 1,247 | 364 | 308 |
| `2_-6` | 478 | 19 | 6,089 | 2,015 | 424 | 365 |
| `2_-5` | 658 | 19 | 8,451 | 2,293 | 611 | 563 |
| `2_-4` | 366 | 19 | 3,782 | 1,216 | 316 | 261 |
| `3_-8` | 258 | 20 | 2,945 | 1,028 | 205 | 147 |
| `3_-7` | 501 | 20 | 5,933 | 1,587 | 448 | 390 |
| `3_-6` | 640 | 20 | 7,419 | 2,351 | 586 | 527 |
| `3_-5` | 733 | 20 | 7,049 | 2,537 | 681 | 624 |
| `3_-4` | 333 | 19 | 4,631 | 1,333 | 283 | 232 |
| `4_-8` | 1,038 | 19 | 9,158 | 3,046 | 988 | 937 |
| `4_-7` | 816 | 19 | 7,713 | 2,583 | 767 | 717 |
| `4_-6` | 801 | 20 | 8,053 | 2,511 | 749 | 696 |
| `4_-5` | 581 | 19 | 4,976 | 1,954 | 528 | 470 |
| `4_-4` | 558 | 19 | 5,845 | 1,891 | 509 | 459 |
| **24-tile total** | **11,399** | **454** | **130,377** | **39,971** | **10,236** | **9,001** |

## 4. Per tile and per class

Each cell is **uids (labelled prims)**. A PointInstancer cell therefore shows `instances + 1 (1)`; a plain mesh
cell shows `N (N)`. Cells are per tile, so the far ring is absent from these matrices (see §2 for the stage total).

### 4.1 Heavy classes

| tile | `roof_structure` | `building` | `vegetation` | `building_appurtenance` | `traffic_signal` | `street_light` | `street_furniture` | `street_sign` | `hydrant` | `road` | `scaffold` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `0_-7` | 0 (0) | 2 (2) | 34 (14) | 0 (0) | 0 (0) | 0 (0) | 6 (2) | 0 (0) | 7 (5) | 11 (11) | 0 (0) |
| `0_-6` | 1,452 (12) | 66 (66) | 294 (38) | 82 (17) | 44 (4) | 50 (2) | 14 (4) | 31 (3) | 23 (5) | 32 (32) | 22 (2) |
| `0_-5` | 4,381 (14) | 227 (227) | 760 (42) | 255 (17) | 156 (4) | 147 (2) | 77 (8) | 96 (3) | 60 (5) | 67 (67) | 19 (4) |
| `0_-4` | 6,335 (14) | 369 (369) | 675 (42) | 471 (17) | 216 (4) | 166 (2) | 160 (8) | 105 (3) | 82 (5) | 70 (70) | 8 (2) |
| `1_-8` | 643 (14) | 36 (36) | 86 (24) | 50 (9) | 76 (4) | 66 (2) | 30 (6) | 44 (5) | 34 (5) | 60 (60) | 59 (2) |
| `1_-7` | 2,268 (12) | 106 (106) | 384 (40) | 134 (13) | 76 (4) | 110 (2) | 33 (12) | 75 (5) | 43 (5) | 52 (52) | 17 (4) |
| `1_-6` | 3,536 (12) | 129 (129) | 495 (40) | 108 (17) | 80 (4) | 104 (2) | 113 (16) | 59 (3) | 65 (5) | 44 (44) | 0 (0) |
| `1_-5` | 3,725 (12) | 184 (184) | 475 (40) | 196 (17) | 76 (4) | 102 (2) | 94 (18) | 57 (3) | 64 (5) | 30 (30) | 3 (2) |
| `1_-4` | 5,709 (14) | 448 (448) | 596 (42) | 527 (17) | 144 (4) | 131 (2) | 83 (8) | 79 (3) | 81 (5) | 54 (54) | 4 (2) |
| `2_-8` | 3,332 (14) | 199 (199) | 191 (40) | 207 (17) | 124 (4) | 121 (2) | 53 (16) | 73 (3) | 58 (5) | 62 (62) | 4 (2) |
| `2_-7` | 3,326 (14) | 229 (229) | 220 (36) | 261 (17) | 112 (4) | 117 (2) | 60 (16) | 78 (5) | 64 (5) | 73 (73) | 5 (2) |
| `2_-6` | 4,074 (14) | 297 (297) | 604 (40) | 428 (17) | 168 (4) | 140 (2) | 117 (20) | 98 (5) | 74 (5) | 62 (62) | 8 (2) |
| `2_-5` | 6,158 (14) | 508 (508) | 565 (36) | 568 (17) | 132 (4) | 135 (2) | 146 (8) | 89 (3) | 74 (5) | 49 (49) | 7 (2) |
| `2_-4` | 2,566 (14) | 169 (169) | 359 (38) | 188 (17) | 112 (4) | 109 (2) | 52 (14) | 79 (5) | 38 (5) | 86 (86) | 0 (0) |
| `3_-8` | 1,917 (14) | 98 (98) | 366 (40) | 131 (17) | 80 (4) | 98 (2) | 50 (18) | 66 (3) | 64 (5) | 43 (43) | 4 (2) |
| `3_-7` | 4,346 (14) | 325 (325) | 364 (40) | 374 (17) | 108 (4) | 115 (2) | 65 (16) | 73 (3) | 68 (5) | 59 (59) | 4 (2) |
| `3_-6` | 5,068 (14) | 466 (466) | 566 (42) | 646 (17) | 172 (4) | 143 (2) | 107 (16) | 92 (5) | 73 (5) | 55 (55) | 5 (2) |
| `3_-5` | 4,512 (14) | 545 (545) | 675 (40) | 528 (17) | 232 (4) | 152 (2) | 130 (16) | 93 (3) | 78 (5) | 73 (73) | 8 (2) |
| `3_-4` | 3,298 (14) | 148 (148) | 413 (42) | 192 (17) | 144 (4) | 121 (2) | 77 (8) | 73 (3) | 70 (5) | 78 (78) | 4 (2) |
| `4_-8` | 6,112 (14) | 875 (875) | 721 (42) | 830 (17) | 172 (4) | 140 (2) | 67 (8) | 86 (3) | 71 (5) | 56 (56) | 12 (2) |
| `4_-7` | 5,130 (14) | 650 (650) | 662 (40) | 646 (17) | 184 (4) | 131 (2) | 71 (8) | 86 (3) | 70 (5) | 61 (61) | 5 (2) |
| `4_-6` | 5,542 (14) | 641 (641) | 657 (42) | 627 (17) | 148 (4) | 130 (2) | 81 (8) | 74 (5) | 71 (5) | 49 (49) | 8 (2) |
| `4_-5` | 3,022 (14) | 312 (312) | 717 (40) | 299 (17) | 128 (4) | 112 (2) | 75 (16) | 71 (5) | 62 (5) | 152 (152) | 4 (2) |
| `4_-4` | 3,954 (14) | 379 (379) | 417 (40) | 418 (17) | 172 (4) | 134 (2) | 91 (8) | 92 (3) | 81 (5) | 74 (74) | 12 (2) |

### 4.2 Remaining classes

| tile | `bus_shelter` | `pedestrian_signal` | `subway_entrance` | `terrain` | `water` | `curb` | `grass` | `sidewalk` | `road_marking` | `lane_marking_yellow` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `0_-7` | 0 (0) | 0 (0) | 0 (0) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 0 (0) | 0 (0) | 0 (0) |
| `0_-6` | 3 (2) | 3 (2) | 0 (0) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `0_-5` | 8 (2) | 3 (2) | 5 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `0_-4` | 11 (2) | 4 (2) | 7 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `1_-8` | 3 (2) | 8 (2) | 0 (0) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `1_-7` | 6 (2) | 4 (2) | 0 (0) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `1_-6` | 10 (2) | 8 (2) | 7 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `1_-5` | 7 (2) | 5 (2) | 0 (0) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `1_-4` | 7 (2) | 5 (2) | 0 (0) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `2_-8` | 8 (2) | 5 (2) | 3 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `2_-7` | 11 (2) | 6 (2) | 5 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `2_-6` | 3 (2) | 10 (2) | 0 (0) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `2_-5` | 8 (2) | 0 (0) | 6 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `2_-4` | 7 (2) | 6 (2) | 5 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `3_-8` | 4 (2) | 10 (2) | 8 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `3_-7` | 11 (4) | 8 (2) | 7 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `3_-6` | 11 (2) | 5 (2) | 4 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `3_-5` | 8 (2) | 3 (2) | 6 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `3_-4` | 0 (0) | 3 (2) | 4 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `4_-8` | 7 (2) | 3 (2) | 0 (0) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `4_-7` | 5 (2) | 0 (0) | 6 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `4_-6` | 10 (2) | 3 (2) | 6 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `4_-5` | 8 (4) | 8 (2) | 0 (0) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |
| `4_-4` | 9 (2) | 0 (0) | 6 (2) | 1 (1) | 0 (0) | 1 (1) | 1 (1) | 1 (1) | 1 (1) | 1 (1) |

## 5. Variant totals and labelling strategies

### 5.1 Variants

`tile uids` is the tile-only sum; the stage column adds the far ring. The (c) definition is literal: the tree and
furniture **PointInstancers** lose their labels, so both their one carrier uid and all their instance uids go;
their labelled prototypes stay. (c2) additionally removes those prototype labels.

| variant | labelled prims | PI instance uids | tile uids | far-ring uids | stage uids |
|---|---:|---:|---:|---:|---:|
| (a) as exported | 18,796 | 118,978 | 130,377 | 7,397 | **137,774** |
| (b) live host: roof_structure labels released | 18,482 | 28,886 | 39,971 | 7,397 | **47,368** |
| (c) also tree/furniture PointInstancer labels released | 17,633 | 0 | 10,236 | 7,397 | **17,633** |
| (c2) also tree/furniture prototype labels released | 16,398 | 0 | 9,001 | 7,397 | **16,398** |

`scene.fit_semantic_budget(stage)` default `ground=True` additionally removes the ground labels on the live stage:
road 1,452, grass 24, terrain 24, sidewalk 23 (1,523 prims, all unique), measured 47,368 → **45,845**. That extra
release is not part of (b)/(c) because it removes classes the core fills itself.

### 5.2 Budget and extrapolation to the 3,532-tile city

`client/public/tiles/manifest.json` declares **3,532** tiles, and every manifest entry's file exists (the check
found 0 missing). `out/usd/city/city.usda` is a 24-tile sample of a
5×5 radius-2 block; the extrapolation applies its per-tile mean and 95th percentile (linear interpolation over 24
samples) to the rest. It assumes the sample is representative; see §7. The fit columns use
`60,000 − 5,000 = 55,000` scenery uids. The city columns use the 1,000 actual actor uids (not the
full 5,000 reserve; add 4,000 more if the reserve is kept) and exclude the fixed far ring. If the far ring is also
resident, subtract its 7,397 uids from the scenery budget: the mean/p95 tile fits become (a) 8/5, (b) 28/18,
(c) 111/62, (c2) 126/66, Strategy 1 route 1 all-label 2,516/2,380, route 1 roof-released 2,650/2,505,
Strategy 1 route 2 all-label 9/5, route 2 roof-released 38/25, Strategy 2 all-label 100/58, Strategy 2
roof-released 103/59, Strategy 3 all 3,532.

| labelling base | mean uids/tile | p95 uids/tile | tiles fit at mean | tiles fit at p95 | city 3,532 at mean | city 3,532 at p95 | city ≤ 60,000? |
|---|---:|---:|---:|---:|---:|---:|---|
| (a) as exported | 5,432.4 | 8,649.9 | 10 | 6 | 19,188,148.5 | 30,552,446.8 | **no** |
| (b) host: roof_structure released | 1,665.5 | 2,576.1 | 33 | 21 | 5,883,398.8 | 9,099,785.2 | **no** |
| (c) tree/furn instancers released | 426.5 | 764.3 | 128 | 71 | 1,507,398 | 2,700,507.6 | **no** |
| (c2) all tree/furn labels released | 375.0 | 713.9 | 146 | 77 | 1,325,647.2 | 2,522,318.2 | **no** |
| Strategy 1 route 1 (merged geometry) — one class prim per tile, all labels | 18.9 | 20 | 2,907 | 2,750 | 67,813.7 | 71,640 | **no** |
| Strategy 1 route 1 (merged geometry) — roof released | 18.0 | 19 | 3,062 | 2,894 | 64,428.8 | 68,108 | **no** |
| Strategy 1 route 1 (merged geometry) — tree/furn labels released | 7.9 | 8 | 6,984 | 6,875 | 28,814.5 | 29,256 | yes |
| Strategy 1 route 2 (class Xform per tile; instances still charged) — all labels | 4,976.3 | 8,090.0 | 11 | 6 | 17,577,409.3 | 28,574,703.4 | **no** |
| Strategy 1 route 2 (class Xform per tile; instances still charged) — roof released | 1,221.5 | 1,836.7 | 45 | 29 | 4,315,485.2 | 6,488,224.4 | **no** |
| Strategy 2 — one uid per labelled prim, all labels | 475.0 | 813.8 | 115 | 67 | 1,678,552.8 | 2,875,165 | **no** |
| Strategy 2 — one uid per labelled prim, roof released | 461.9 | 799.8 | 119 | 68 | 1,632,342.5 | 2,825,717 | **no** |
| Strategy 3 — class-id texture / primvar | 0 | 0 | 3,532 | 3,532 | 1,000 | 1,000 | yes |

Interpretation:

- The exported stage fits **10 mean / 6 p95 tiles**. The host release raises that to 33 / 21, still short of the
  37-tile unload ring.
- Dropping the tree/furniture instancers raises the cap to 128 / 71 tiles, but sacrifices those classes.
- Class-only **merging** per tile (route 1) is two orders of magnitude below the cap and is the only strategy
  besides the texture/AOV that clears the ring with margin. It still cannot hold every one of the 3,532 tiles
  simultaneously: 3,532 × 18.92 + 1,000 = 67,814 mean, 71,640 p95, against 60,000. Even the hard Kit table with
  the code's 4,096 reserve (61,437) is exceeded: a class-only pass fits 3,247 mean / 3,071 p95 tiles, not 3,532.
  Authoring a class Xform per tile without merging (route 2) is not class-only: the inherited instance charge
  leaves 4,976.3 mean / 8,090.0 p95 uids, 11 / 6 tiles, and 17.6 M for the city; even with `roof_structure`
  released it reaches only 45 / 29 tiles and 4.3 M / 6.5 M.
- Strategy 2 is shown as a counterfactual ceiling, not an available option (see §6.2). At 115 / 67 tiles it also
  cannot reach the whole city.
- Strategy 3 has no scenery uids, so every tile count fits; its cost is a custom annotator path, not uids.

### 5.3 Ring sizes and ring demand

`core/world/streamer.mjs` selects tiles whose centre is within `R + 0.7 × 512 m`, and unloads only beyond the
1320 m radius plus the same margin. The measured resident set:

| radius | metres | tiles (radius) | effective metres (+0.7 tile) | effective tiles | resident at a tile centre | resident over positions |
|---|---:|---:|---:|---:|---:|---:|
| load | 1000 | 1.953 | 1358.4 | 2.653 | 21 | 20–24 |
| unload | 1320 | 2.578 | 1678.4 | 3.278 | 37 | 32–37 |

The load ring is 21 tiles at a tile-centre position (20–24 depending on where the spectator sits in a tile); the
unload ring is 37 at a centre (32–37). Hysteresis means the resident set can reach the unload count before any
tile unloads, so 37 is the design point to budget for, not 21.

Tile uids plus the 1,000 actual actor uids, at the two ring sizes. The 24-tile column is also the exact current
block total; the 37-tile column multiplies the per-tile mean/p95 by 37. Add the 7,397-uids far ring where it is
resident; it does not change any verdict below except making the host case worse.

| labelling | 24-tile load ring, mean / p95 | 37-tile unload ring, mean / p95 | verdict |
|---|---:|---:|---|
| As exported (a) | 131,377 / 208,597.6 | 201,997.9 / 321,046.3 | **fails** |
| Host (b) | 40,971 / 62,826.4 | 62,622.0 / 96,315.7 | load mean fits; unload fails |
| (c) tree/furn instancers released | 11,236 / 19,343.2 | 16,780.5 / 29,279.1 | fits load and unload |
| Strategy 1 route 1 (merged geometry) | 1,454 / 1,480 | 1,699.9 / 1,740 | fits load and unload |
| Strategy 1 route 2 (class Xform per tile), all labels | 120,432 / 195,158.8 | 185,124.3 / 300,328.2 | **fails** |
| Strategy 1 route 2 (class Xform per tile), roof released | 30,317 / 45,080.8 | 46,197.0 / 68,957.9 | load fits; unload p95 fails |
| Strategy 2 (one uid per labelled prim) | 12,399 / 20,530 | 18,573.5 / 31,108.8 | fits load and unload |
| Strategy 3 (class-id texture) | 1,000 / 1,000 | 1,000 / 1,000 | fits |

- As exported (a) fails both rings by 2–5×, which is the M0 empty-capture failure.
- Host (b) fits the actual 24-tile block at its mean (40,971) but its p95 (62,826) is already over 60,000, and the
  37-tile unload ring is over at the mean (62,622). The current configuration is safe only because the stage is
  fixed at 24 tiles; it does not scale to the streaming ring.
- (c), Strategy 1 route 1 and Strategy 2 all fit the unload ring with ≥28,000 uids of headroom (route 1 uses
  ~1,700). Route 2 does not: all labels fail both ring sizes, and even with `roof_structure` released its p95
  unload ring (68,958) is over 60,000.
- Strategy 3 uses only the 1,000 actor uids.

## 6. Strategy evaluation

### 6.1 Merge static instances of one class under one labelled prim per tile (class-only)

The **457** figure belongs to **route 1 only**, the route that merges geometry. On merged geometry, demand is
**18.92 uids/tile mean, 20 p95** (454 uids for the 24 tiles; 457 stage-wide with the far ring's three classes).
That 457 assumes the far ring is merged to its three classes too; leaving the far ring per-prim adds 7,394 uids
(7,851 total), still far below the cap. If `roof_structure` is merged rather than released, the class set is
18.92/tile; with roof released it is 17.96/19. Relative to the export this is a 300× reduction (137,774 → 457) and
relative to the host pass a 100× reduction (47,368 → 457).

Route 2 does **not** reach 457. `scene.inherited_class_label` (`scene.py:209-215`) charges an *unlabelled*
PointInstancer under a labelled ancestor one uid per instance, and the census mirrors that rule. A labelled parent
Xform per class per tile therefore leaves 454 class uids but still charges all 118,978 instance uids: **119,432
tile + 3 far-ring class uids = 119,435 stage uids**, essentially the as-exported instance load. It saves only the
18,339 per-prim label carriers (18,796 − 457), not the instances; `roof_structure`'s 90,092 instances remain
charged, so route 2 still forces the roof release. All-label route 2 fits 11 tiles at the mean / 6 at p95; with
`roof_structure` released it is 29,317 uids and 45 / 29 tiles, and 3,532 tiles still project to 4.3 M. Route 2 is
an authoring convenience, not a uid fix. (Both route-2 figures are the census's model; Kit was not run to confirm
the inherited charge.)

Why route 1 is acceptable for the product: it gives class-only static scenery — a class per pixel, not an id per
object — which is the Unreal parity choice (parity spec row 33). That is an **owner decision**, not a free win: the
documented API does serve per-instance rows for static things (see "Owner decision" above). The API's per-instance
identity is needed for actors, and both pools already author exactly one `SemanticsAPI` on each root
(`pools.py::_author_semantics`, `walker_pool.py::_author_identity`), independent of this change. S2 measured that
the current PointInstancer instance ids do **not** identify individual props anyway: 90 ids over 24 distinct
prototype parts for the tree group, with all 77 `Q_m` trees sharing one id. Paying 10,376 tree instance uids plus
18,510 furniture instance uids across the stage buys no per-prop id today.

What has to be built: one API-carrying carrier per class per tile whose rendered geometry that class owns. Two
implementation routes, neither present in the exporter today:

1. **Merge the geometry** per class per tile (a baked object like layout D but one mesh per class). This is
   unambiguous for Kit and needs no inheritance assumption, but changes materials/LODs and adds bake cost; the
   current exporter is instancer-shaped. The S2 spike measured the same non-instanced shape at 17× the prims of
   layout A (42,672 vs 2,483 prims per tile) and 6–8× the layer bytes (`spikes/s2_report.md` §2 and §5).
2. **Author the class on a shared parent** (one Xform per class per tile) and leave descendants unlabelled,
   relying on semantic inheritance. `scene.inherited_class_label` is only used for PointInstancers, and the S2
   evidence labels both the instancer and the prototypes rather than assuming inheritance. This route is
   **unverified** and must be tested in Kit before shipping; if descendant meshes do not inherit the parent's
   class, their pixels become class 0. Even if inheritance works perfectly, it does not reduce the uid count
   (119,435, previous paragraph).

Either route should be validated on one tile with the S2 harness: compare the semantic plane against the current
labelled export (and the depth ground truth) before scaling. For route 1 the risk is semantic correctness, not the
uid count (the 457 demand has ~54,000 spare); route 2 has no spare and does not solve the overflow.

### 6.2 Label PointInstancers once instead of per instance

This is already the authoring: `label_semantics.py` puts the class on `/Trees/<prototype>`, `/Furniture/<kind>`,
and their prototype prims; each instancer is one labelled prim. Kit nevertheless charges every instance:
118,978 PI uids of the 137,774 total. The documented probes are unambiguous: 70,000 prims all carrying
class semantics overflow; 70,000 prims with 1,000 labelled prims do not; adding a semantic filter for
`class: * & !roof_structure` still overflows because uids are allocated before filters. There is no authoring
flag that makes a labelled instancer count once. To realise the strategy you must either collapse the instances
into merged geometry (6.1) or replace the annotator (6.3).

Its counterfactual ceiling is measured above: 18,796 stage uids (11,399 tile + 7,397 far), 474.96/tile mean,
813.75 p95; 115 / 67 tiles. That fits the 37-tile ring, but 3,532 tiles project to 1.68 M uids, so even a Kit
change would not make the whole city fit. S2 also shows why the current per-instance cost is poor value: layout A
instance ids identify the prototype mesh part, not the tree; native per-instance prims (C/D) identify the tree but
C is unlabelled in 4.5 and D costs 17× the prims and 6–8× the layer bytes (`spikes/s2_report.md` §2 and §5). For
static scenery, class-only ids are the better trade — but only route 1 (merged geometry) actually realises them;
route 2 does not (see 6.1).

### 6.3 Class-id texture or primvar

A class-id texture/primvar is the only scheme that takes static scenery to zero semantic uids and leaves only the
1,000 actor-root uids; all 3,532 tiles then fit with 59,000 uids of headroom, and the ring cost is trivial.

Evidence against treating it as available today:

- `README_M0.md` describes the current path as Replicator's `semantic_segmentation` with `semanticTypes: ["class"]`,
  `info.idToLabels`, then `class_u8` mapped through `semantic_classes.json`. `scene.py` counts
  `SdStageSemanticInstanceMapping` entries; nothing in either reads a texture or primvar as a class source.
- The protocol and M0/M1 outputs are rgb, depth and semantic; `instance`, `labels`, `albedo` and `normal` answer
  `unsupported_output`. There is no class-id AOV, custom OGN, or host-side decoder to extend.
- A texture/AOV route must author class ids onto every material/primvar, keep them aligned to the rgb frame
  (anti-aliasing, alpha-tested foliage, depth), and add a per-camera readback. None of that is measured; latency and
  memory are unknown.
- Actor per-instance ids would still need semantic instances or a separate instance-segmentation path; this only
  removes the static scenery load.

Verdict: technically the highest ceiling and the only whole-city answer, but it is a new annotation path, not a
labelling tweak. Fund it only if 3,532-tile simultaneous residency is a requirement; otherwise Strategy 1 route 1
is sufficient and far cheaper.

## 7. What could not be verified

- **No Kit run.** All counts are usd-core on the exported stage. The uid table behaviour, filter result and the
  70,000-prim probes are quoted from the M0 measurements (`omni.syntheticdata 0.6.10`, Kit 106.5); they were not
  re-run here because Kit/GPU were not available.
- **Semantic inheritance from a labelled parent to unlabelled descendants** was not tested. If route 2 of 6.1 is
  chosen, this is the blocking experiment; a negative result forces merged geometry. The census also assumes Kit
  charges every instance of an unlabelled PointInstancer under a labelled ancestor (scene.inherited_class_label's
  rule, 119,435 uids); that charge was not measured either.
- **Merged-geometry cost/quality** (materials, LOD, bake time, draw calls) was not measured. The uid arithmetic is
  independent of it.
- **Class-id texture/AOV** support, accuracy and cost were not measured; no implementation exists in M0/M1.
- **The other 3,532 tiles** may not match the 24-tile Harlem block. The p95 is over 24 samples and is a coarse
  upper-tail estimate; the city projection assumes stationarity across tile positions.
- **Actor children**: one uid per pool slot is inferred from the code (`_author_semantics` on the root only) and
  README_M1's "~800 pooled prims". No live stage was counted to prove no hidden labelled child exists. The 1,000
  figure (800 + 200) is therefore a code-level count, and the 5,000 reserve is conservative.
- **Far ring in a full city**: the measured 7,397 uids belong to this block's far ring; a 3,532-tile world would
  have a different far ring, so city projections exclude it and note the fixed-overhead effect separately.
- **Ground release** is measured (45,845) but deliberately excluded from (b)/(c); a renderer that keeps ground
  classes has a higher floor than the (c) columns suggest.
- **`0_-8`** is absent from the 24-tile sample by design; no count was extrapolated as if it existed inside this
  block.

