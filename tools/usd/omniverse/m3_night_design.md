# M3 night emission — design and host prototype (2026-12-07)

Scope: the night part of milestone M3 (`docs-vitepress/specs/omniverse-renderer-proposal.md` §8.2; parity rows 10, 42–44, 46,
67 in `docs-vitepress/specs/omniverse-ue5-parity.md`). Everything here was built and measured on the host with `usd-core`
(no Kit, no GPU, no Docker); every number below is a host measurement unless marked **[INFERENCE]** or
**UNVERIFIED**. The prototype is `tools/usd/night_windows.py`; it writes only under `/tmp/m3_night/`, and nothing in
`out/usd` or in the committed exporters was modified.

Owner decisions honoured: ACES tone mapping (no AgX LUT); rain stays undrawn; the weather preset applies what the core
sends; four presets day/golden/dusk/night from the core's env with Unreal's sun table; dome per preset; night emission
(windows, lamps, vehicle headlamps nearest the camera); per-camera exposure metered from the previous readback (that
part is not this document).

---

## 0. Result in one screen

| item | number | note |
|---|---|---|
| facade + storefront materials in the 24-tile stage | **4,498** (3,642 `W_*` + 856 `S_*`) | measured on the committed `out/usd/scene.usda`, composed |
| distinct atlas sets those materials need an emissive map for | **107** | = distinct (kind, family, bay, floor/store) |
| new texture files if the mask is baked per set | **107**, **1.53 MB** | +2.0 % on today's 466 files / 77.5 MB |
| new texture files if baked per set **× albedo variant** | 237 (**+~3.4 MB**) | rejected: rm/nrm are already variant-shared |
| overlay layer per tile / for the block | **163 KB** / **4.36 MB** | 10 authored values per material |
| live preset switch | **4,498 writes, 48.8 ms** | session layer, one `float4` per material |
| street lamps in the block | **2,728** (0 Bishop's Crook) | `LampCobra` instancers in `out/usd/furn/*.usda` |
| lamps per tile | min 48, mean 114, max 164 | |
| nearest-64 lamp radius from a street camera | **171–222 m** | 48–88 lamps inside 200 m |
| prototype street lights for tile `2_-6` | **138** SphereLights (64 with `--cap 64`) | fixture split 90 / 32 / 16 = 65 / 23 / 12 % |
| vehicle lamp-role meshes / shared lamp materials | **226 / 33** | one `Lamp` material per kind, displayColor primvar |
| daytime lamp behaviour | 0 intensity, 0 emissive | day/night switch at `night >= 0.06` (browser threshold) |

---

## 1. What the stage has today

### 1.1 Facade materials (the objects the night layer must touch)

`tools/usd/tile_to_usd.py` gives each building wall a material from `usd_tex.facade_material()`: a `UsdPreviewSurface`
over a generated **atlas** (three maps: albedo sRGB, normal, roughness/metallic) plus a `UsdPrimvarReader_float2`
(`/St`, varname `st`) and three `UsdUVTexture` nodes (`/Albedo`, `/Normal`, `/RoughMetal`). Material names encode the
atlas set and the building tint:

```
W_<family>_<bay*10>_<floor*10>_v<variant>_<rrggbb>    masonry / siding / panel
W_glass_<bay*10>_<floor*10>_<bronze|bluegreen|silver|gold>   curtain wall (no tint suffix)
S_<family>_<bay*10>_<store*10>_v<variant>_<rrggbb>    storefront band
```

In the committed stage (`out/usd/scene.usda` → `city/city.usda` → 24 tile layers) there are **4,498** such materials
(3,642 facade + 856 storefront), **1,396 distinct names** (a name repeats across tiles); the rest of each tile's Looks scope is 18 flat `C_*` colours,
8 roof membranes, ground/road. Per tile: 12–440 materials (mean 216), of which 0–344 are facade/storefront (mean 187); a per-tile overlay touches **209** materials for
`2_-6`.

Note: `out/usd/2_-6.usda` at the top level is a *stale flat-colour flatten* (148 materials, no texture references) and
must not be used as the subject; the live stage payloads `out/usd/city/2_-6.usda` (229 materials, 646 texture nodes).

Textures are shared by name across tiles (`fac_<fam>_<bay>_<floor>_v<n>.jpg`, `sft_*` for storefronts): the block
references **466 files / 77.5 MB** of the 477-file `out/usd/textures` folder, and **107** distinct atlas sets.

**There is no emissive input anywhere in a facade or storefront material** — that is the whole M3 row 44 gap: the
renderer's `UsdPreviewSurface.inputs:emissiveColor` is unauthored, so no night scalar can light a window.

### 1.2 How the browser does it (the reference look)

`sim/world/materials.js` generates window emission inside the facade shader, not from a texture:

* occupancy per **room per floor**: `lit = step(1 - litFrac, id3)` with `litFrac` = 0.44 apartments / 0.56 offices at
  night (0.20 / 0.42 by day), `smoothstep(0.15, 0.60, ENV.night)` blending (lines 2036–2046);
* room colour 88 % warm `mix((1,.72,.27),(1,.89,.61))`, 12 % cool `mix((.87,.91,1),(.62,.71,1))` (2064–2079);
* a drawn shade/venetian passes ~20 % of the light; ~12 % of rooms switch on/off over minutes (time-varying —
  out of scope for a baked mask);
* storefront glass: 82 % of bays lit (`litS = step(0.18, hash)`), plus internally-lit sign boxes (`materials.js:1778`,
  `fasciaAtlas.js`).

`ENV.night` per preset (`sim/world/sky.js` PRESETS): **day 0, golden 0.05, dusk 0.55, night 1**.

UE does the same thing through one scalar: `MPC_r1c.Night` (`ValdradaClient.cpp:421-429`), written only when
`|night - NightValue| > 1e-4`. The city materials (`M_client_*`) read it for lit windows, lamp heads and headlamps
(`docs-vitepress/explanation/conversion/environment-and-labels.md:42-44,80-84`), and the vehicle materials
(`M_client_lamp`) additionally take the ATRK lamp byte as an **instance float** so one material selects per-vertex lamp
roles (head/tail/brake/blinker/siren; `ValdradaActors.cpp:88,237-248`, `UEClient.cpp:102`). That instance-float path is
the one thing USD cannot copy cheaply: the exported prototypes split lamps into per-role *meshes* instead (§5.1).

---

## 2. (a) Lit windows — design

### 2.1 The map

A fourth atlas per set, `fac_<fam>_<bay>_<floor>_em.jpg` / `sft_<fam>_<bay>_<store>_em.jpg`:

* **512 px** wide (the albedo is 1024; window colour has no high-frequency content), JPEG q85, 4:4:4;
* **linear→sRGB** and **`flipud`** on save, exactly like `usd_tex._write_map` (row 0 = v 0 goes to the image bottom —
  UsdUVTexture's st origin is the lower left). *This flip is not cosmetic: without it the glow lands on the brick
  between the window rows. Measured: 24.6 % of glow pixels inside the glass without the flip, **96.5–98.0 %** with it.*
* content: only the opening rectangles of the atlas (same `facade_layout`, the same ±2 cm sill/lintel jitter, the same
  hash keys as `_facade_maps`), minus a 4.5 cm stile and the 53 % meeting rail; per-room occupancy at the night
  fractions above; shade/venetian rooms at 42 %; per-window warm/cool colour; a ceiling-to-sill gradient.
  Storefront: glazing + doors per bay at 82 %, dark for a grille or closed bay, plus the light-box fascia plate.
* size: **46 files / 676 KB for tile `2_-6`**, **107 files / 1.53 MB for the block**, average **15 KB** — because the
  mask is black everywhere except the ~10 % of the atlas that is a lit window.

The mask is baked at the **night** occupancy. Driving one scalar then brightens or dims *the windows that are on*; the
count of lit windows does not change between dusk and night (the browser's does, 0.31→0.44). This is the one visual
simplification of the approach and it is invisible without an A/B against the browser frame.

### 2.2 The wiring (what makes it ONE attribute per material)

Into each facade material, through an overlay/session layer, never into the tile layer:

```
<TILE>/Looks/W_<...>/Emissive            def Shader, id = UsdUVTexture
    inputs:file            = <mask>.jpg
    inputs:sourceColorSpace= sRGB
    inputs:scale           = (0,0,0,0)      <-- the day/night switch
    inputs:wrapS/T         = repeat / clamp
    inputs:st              -> <TILE>/Looks/W_<...>/St.outputs:result
    outputs:rgb
<TILE>/Looks/W_<...>/PreviewSurface
    inputs:emissiveColor   -> <TILE>/Looks/W_<...>/Emissive.outputs:rgb
```

`inputs:scale` is a `float4` applied *after* the sRGB decode, so `(N,N,N,1)` is a clean linear multiplier on the baked
radiance and keeps each window's warm/cool hue. (The exporter ships the day default `(0,0,0,0)`; the prototype's
`--preset` only chooses which default it authors, for building a night still.) **The preset switch is exactly one `Sdf` attribute write per material**
(`night_windows.set_night`), no prim is touched, no material is rebound, no primvar is written.

### 2.3 Composition proof (host, `usd-core`)

`night_windows.py verify` diffs every attribute/relationship value of the tile alone against tile + overlay:

```
compose    : 26922 attribute values -> 34193
added      : 2090 emissive-node, 209 emissiveColor connections, 4972 light, 0 other
changed    : 0 emissive, 0 other; removed 0
emissive   : 209 materials connected, 0 missing mask files
night      : scale 1 on 209 materials in 12.2 ms
switch     : 209 scale writes, 209 values changed, 0 outside inputs:scale
```

(`tile 2_-6` of the committed export; the 4,972 "light" values are the default `UsdLux`/`UsdGeom` metadata that
arrives with the 138 new light prims — the facade overlay alone changes nothing but the two emissive inputs, and the
preset switch changes nothing but the `float4`.)

Lamp lights were verified separately in the same run: 138 SphereLights (`/Lights/L_2_n6_LampCobra_0001…`, the tile
key in the prim name so several tiles can share one layer), positions 12.59 m (pole base 3.52 + lens 9.07 m) and
2.40 m along the arm, fixture split 90 / 32 / 16.

Read back on the **committed** `scene.usda` after session authoring, three sample materials:

```
W_stone_36_30_v0_y6m2p2   | Emissive defined/def | scale (1,1,1,1) | mask file found
                          | st -> /World/Tiles/T0_n7/Looks/W_stone_36_30_v0_y6m2p2/St
                          | emissiveColor <- …/Emissive | surface still resolves
S_redbrick_30_42_v1_y6m2p2 | … same shape, own St reader, own mask
```

so the node composes as a `def` prim (RTX only compiles defined shaders), keeps each material's own `st` reader, and
does not disturb `outputs:surface`.

### 2.4 Exporter change (not yet applied — the plan)

`tools/usd/usd_tex.py`:

1. `_facade_emissive(family, bayw, floorh)` and `_store_emissive(family, bayw, storeh)` — the mask generator that
   `night_windows.facade_mask` / `store_mask` already implement (move them, ~110 lines);
2. `_ensure_set(..., maker, key)` grows a fourth file `_em.jpg` (role `"emissive"`, sRGB, manifest entry), and
   `facade_texture()` / `storefront_texture()` return `{"em": ...}`;
3. `facade_material(..., em=None, night_scale=(0,0,0,0))` adds the `/Emissive` node + the `emissiveColor` connection.
   A material with `em=None` is byte-identical to today.

`tools/usd/tile_to_usd.py`: pass `tex["em"]` in `wall_material()` / `store_material()` — two lines, no change to the
material identity (so the material count does not move).

Costs: +4,498 `UsdUVTexture` nodes and texture bindings in the full stage (+33 % of the existing 13.5 k nodes), +107
files / 1.53 MB, and a full tile rebuild (24 tiles in **81 s** measured on this host, 3.4 s/tile, masks in 8 s).
`--no-furniture`-style escape: not needed; a material without `em` just stays dark.

---

## 3. Which layer strategy is least invasive

Three placements, all measured on the **committed** `out/usd/scene.usda` (4,498 materials):

| # | placement | one-time cost at open | preset switch | artifact cost | needs committed layers edited? |
|---|---|---|---|---|---|
| A | **session-root authoring** (`stage.GetSessionLayer()`), masks on disk | **2.20 s** | **48.8 ms** | 1.53 MB masks | no |
| B | **session sublayer**: append one block-wide overlay to `sessionLayer.subLayerPaths` | **0.62 s** | 147.9 ms | 1.53 MB + 4.36 MB | no |
| C | per-tile overlay sublayered **under** each tile layer (exporter emits `subLayers`) | 0 | 48.8 ms | 163 KB/tile | yes — `tile_to_usd` |
| D | exporter bakes the `/Emissive` node into every material | 0 | 48.8 ms | 1.53 MB (+4,498 nodes) | yes — rebuild |

Findings:

* The session layer is the **strongest** layer of the live stack, so both A and B override the tile layers without
  touching them; B works because a session sublayer sits above the root layer and its sublayers. Verified: appending
  `/tmp/m3_night/block/block_night.usda` (authored against `/World/Tiles/T<tx>_n<tz>/Looks/...`) to the session
  sublayers of `scene.usda` composed **4,498** emissive materials.
* C is not reachable today: the live host opens `scene.usda`, and the overlay would have to be sublayered inside
  `city/2_-6.usda` — a committed-layer edit.
* Recommendation for M3 now: **A** (no new stage artifacts, ~2.2 s once at boot, 49 ms per weather change, masks are
  the only new data). For a permanently shipped night look: **D** (any consumer gets it; the live host then only
  writes the `float4`). B is the middle: use it if several hosts must share one prebuilt wiring layer, or if the
  2.2 s boot cost matters more than the extra 4.36 MB.
* One refinement worth a Kit probe (not built): the `/Emissive` node and its `st` reader can be **shared** by all
  materials of one atlas set (a shader may be connected across materials, and the `st` reader reads the geometry being
  shaded). That would cut 4,498 nodes to 107 and the switch to 107 writes (~1–3 ms) — but cross-material shader
  sharing is unverified in RTX, so it is not the baseline.

---

## 4. (b) Street lamps

### 4.1 The data

Furniture is **not** in the tile layer of the committed stage: `city_to_usd.py`/`compose_scene.py` add
`out/usd/furn/<tile>.usda`, which carries one `PointInstancer` per kind with the detailed prototypes
(`models/lampCobra.usda`). Kind ids: **2 = LampCobra, 3 = LampCrook** (`tile_to_usd.FURN_NAMES`).

| | count |
|---|---|
| `LampCobra` instances, 24 tiles | **2,728** |
| `LampCrook` instances | **0** (no tile in the block uses kind 3) |
| per tile | min 48 (`0_-6`), mean 114, max 164 (`0_-4`) |
| tile `2_-6` | 138 |
| lamps within 200 m of a mid-block street camera | 48–88 |
| lamps within 520 m (the browser's `TAKE_R2` candidate radius) | 359–439 |
| radius of the **nearest 64** | 171–222 m |

The detailed lamp model has its luminaire at **pole + (0, 9.07, 2.40) m** in model space (measured: bbox centre of
`models/lampCobra.usda`'s `lamp` mesh); the instancers carry a pure yaw quaternion, so the world head
= `translate + Ry(yaw)·(0, 9.07, 2.40)` — the prototype computes it exactly that way.

The lamp **lens** is one shared `Material` per lamp model: `/Furniture/Prototypes/LampCobra_V0/Looks/lamp`, whose
`emissiveColor` is a constant `(0.8, 0.555, 0.281)` (`models/lampCobra.usda`). One attribute changes every cobra lens
in the block.

### 4.2 What the browser does (the budget and the look)

`sim/world/cityLamps.js` evaluates **CL_N = 64** lamps per frame in *every* lit shader (no shadow-casting light
in the scene): candidates are every lamp inside 520 m whose light sphere touches the frustum, nearest first; a slot
holds a lamp while it stays in the best 1.25 × 64 and fades over ~0.4 s (LS26). Candela per fixture
(`night11.js` FIXTURES): LED 3000 K 245 cd / 56 m, LED 4000 K 275 cd / 60 m, HPS 185 cd / 46 m; per lamp
`h2(x, z, 5.13)` picks 62 / 26 / 12 %. Lamps switch on at `night >= 0.06`.

### 4.3 Prim design and the cap

* **Prim:** `SphereLight`, `radius = 0.35 m`, `intensity = cd × N` (245 / 275 / 185 × N), `color` = the fixture hex in
  linear (e.g. `0xFFDCB6 → (1.00, 0.72, 0.47)`), `treatAsPoint = false`, one `xformOp:translate` at the luminaire.
  A sphere light gives the soft pool; the browser's Type-II throw shape is not expressible in UsdLux. A `SpotLight`
  (cone ≈ 82°, softness 0.35, apex at the lens, aimed straight down) is the alternative if the pool needs a cut-off —
  it costs the same in RTX and loses the side spill. **Choose sphere** for M3, keep the spot as a tuning option.
* **Cap: 64** — browser parity. It is also what the density supports: 64 lamps reach 171–222 m, i.e. 1–2 tiles, which
  is all a street-level camera can resolve. 2,728 authored lights would be a 40× budget increase for pixels nobody
  sees; do not ship them.
* **Live pool (recommended):** create **64 light prims once** under `/Lights/Lamp_<slot>` in the live layer (or the
  session layer), and per update write only the nearest-64 assignment:
  1. selection re-run at ≤ 4 Hz and only when the camera moved > 20 m (LS26 hysteresis: hold a lamp while it is in the
     best 80, free slots go to the nearest unlit lamp);
  2. per changed slot: `xformOp:translate` (1 write) + `inputs:intensity` (1 write) + `inputs:color` (1 write, only on
     a fixture change) — worst case 3 × 64 = 192 writes on a re-pick, 0 writes on a steady frame;
  3. on a preset change: `inputs:intensity` on all 64 (64 writes).
* **Prototype (what is on disk):** `lights.usda` authors all 138 lamps of `2_-6` at the night intensity so the
  *composition* can be verified without a pool. That is a measurement artifact, not the shipping design.
* **Emissive-only heads are the parity floor, not a fallback to skip.** Unreal's street lamps *cast no light*
  (`docs/ue-client.md:156`, "at night windows and lamp heads glow, but street lamps cast no light"), so the minimum
  Omniverse night already matches Unreal by switching the lens material (23 writes, §6). Real lights are strictly
  better than parity; that is the owner decision, and it is what the 64-light budget buys. Ship the lens write in
  both cases — the light prims must not be the only thing that makes a lamp look on.

### 4.4 Interaction with the exposure path

The night look is a ratio: window emissive ≈ 1.0, lamp heads ~245–275 cd at 9 m, sun 0 at night with a dome-only
ambient. The per-camera metering (M3's other half) must converge on the lamp-lit street, not on the dome; the exposure
target for `night` in the browser is `expo 0.95 / night 1` (sky.js) and UE uses `film Expo 1.5523`. Kit numbers for the
sphere-light candela are **[INFERENCE]** — the candela value is physically right, but Kit's own light units under
`/rtx` exposure must be checked in the first Kit run (see §7).

---

## 5. (c) Vehicle headlamps / tail lamps

### 5.1 How lamp state is authored today

Every kind's prototype has `/Vehicle/Lamps/<Role>` meshes (two to nine roles; 226 meshes across 33 kinds) bound to
**one shared `Lamp` material per kind** (33 materials):

```
/Vehicle/Materials/Lamp/PreviewSurface.inputs:emissiveColor <- /Vehicle/Materials/Lamp/displayColor.outputs:result
/Vehicle/Materials/Lamp/displayColor  = UsdPrimvarReader_float3, varname "displayColor"
```

`writers.UsdWriter.set_lamps(path, mask)` writes `primvars:displayColor` on each role mesh of one vehicle, scaling the
role colour by the ATRK lamp byte (head 7/6, brake 1.0, tail 1.6/6, blinkers 1.0, sirens 9/6, off 0.04). So a vehicle's
lamp state is a **primvar write**, two to nine of them, only when the lamp byte changes (M1 measured the whole lamp
phase at 0.30 ms/state).

### 5.2 What refreshes after first draw — the evidence

S3 §9.4 (`tools/usd/omniverse/spikes/s3_report.md:376-393`) re-painted an already-drawn Body and measured that the
primvar change did **not** appear — not in the same frame, not one frame later, not after a raw attribute retry — and
M1's "What stays to do" records the same for lamp `displayColor`: *"after a prim's first draw a primvar re-tint did not
refresh … the first-draw lamp state is correct, a later change has no measured refresh path."*

So the honest table of what is known:

| input | refresh after first draw | evidence |
|---|---|---|
| `primvars:displayColor` (paint, lamp lens) | **no** | S3 §9.4 measured |
| instance-proxy primvar / xform writes | no (also read-only) | S3 §9.3 |
| **light prim `inputs:intensity` / transform** | **not tested** | the standard Kit light path; **[INFERENCE]** it refreshes |
| **shader input (`Emissive.inputs:scale`)** | **not tested** | Hydra material re-sync is the documented path for shader inputs; **[INFERENCE]** it refreshes |
| material binding (`material:binding`) | not tested | would be a prim-level reinstate |

The night design therefore puts every *global* switch on a shader or light input, never on a primvar, and leaves the
per-vehicle lens state on the primvar (correct at first draw, which is what a spawning actor gets).

### 5.3 The headlamp design

**Lens (emissive):** keep today's mechanism. Do not write lens primvars for the night factor — they would not show.
The ATRK lamp byte already arrives from the core with the night state, so every newly drawn vehicle is correct; a
vehicle that was drawn before the preset switch keeps its old lens until its slot is recycled. If that is judged
visible, the safe fix is a **slot recycle** on a preset change (set the exports inactive, let the next `render.state`
re-add them — the pool's normal first-draw path), not a primvar retry.

**Beams (the refreshable night cue):** the browser's HL24/HL26 pool — **12 SpotLights**, a car held while it is among
the nearest 24 and within 180 m, each at the car's lamp midpoint, aimed 1.2° below the horizon, low-beam intensity
`3600 × night`, cone angle 0.72 rad half-angle ≈ **82° full**, penumbra **0.35**, colour `0xfff2e0`.

USD equivalent, one prim per beam:

```
/Lights/Beam_<k>            SpotLight
  inputs:intensity          = 3600 * N        (0 below N = 0.06)
  inputs:color              = (1.0, 0.95, 0.88)
  inputs:shaping:cone:angle = 82
  inputs:shaping:cone:softness = 0.35
  inputs:radius             = 0.05
  xformOp:translate         = lamp midpoint  (per tick, only when the car moved)
  xformOp:rotateY/X         = vehicle yaw + 1.2° down
```

Per tick: 12 translates + 12 rotates (gated on movement) and 0–12 intensities; per preset: 12 intensities. 12 beams
is the browser's number and the low-risk cap; RTX area/spot lights without shadows are cheap, so a 16–24 cap is
**[INFERENCE]** safe if a night frame needs more.

**Why not one material per lamp role?** Re-binding `/Vehicle/Lamps/*` to constant-emissive "night" materials would
switch reliably (binding changes are prim-level) but destroys per-vehicle brake/blinker state — the lens would glow
constant. Rejected.

---

## 6. Exact attributes the live host writes, per preset

`N` is **the `night` value the core sent** in `render.state.env` — never a value derived from the preset name: the
message carries `night` independently (`docs-vitepress/specs/omniverse-m3-env-spec.md` §1; the page can set it from an HDRI's
luminance while the name stays), and it is rounded to 1e-4, so a change below that is invisible by design. The four
presets send day 0, golden 0.05, dusk 0.55, night 1.0 (`world/sky.js`; UE applies the same four through
`MPC_r1c.Night`). The table below is therefore the *typical* row per preset, not a lookup the host performs.

| signal | attribute(s) | day | golden | dusk | night |
|---|---|---|---|---|---|
| window emissive (`× 4,498` materials) | `/World/Tiles/T<tx>_n<tz>/Looks/<mat>/Emissive.inputs:scale` (float4) | (0,0,0,1) | (0.05,0.05,0.05,1) | (0.55,0.55,0.55,1) | (1,1,1,1) |
| lamp lights (× 64 pool) | `/Lights/Lamp_<slot>.inputs:intensity` | 0 | 0 | cd × 0.55 | cd × 1.0 |
| lamp light placement | `…/Lamp_<slot>.xformOp:translate` | — | — | on re-pick | on re-pick |
| lamp lens material (× 23, one per tile's lamp prototype) | `/World/Tiles/T<tx>_n<tz>/Furniture/Prototypes/LampCobra_V0/Looks/lamp/PreviewSurface.inputs:emissiveColor` | (0,0,0) | (0,0,0) | 0.55 × (0.8,0.555,0.281) | (0.8,0.555,0.281) |
| vehicle beams (× 12) | `/Lights/Beam_<k>.inputs:intensity` | 0 | 0 | 3600 × 0.55 | 3600 |
| vehicle beam placement | `…/Beam_<k>.xformOp:translate`, `xformOp:orient` | — | — | per tick | per tick |

The switch rule for everything that has a threshold is the browser's: **on at `N ≥ 0.06`** — golden (0.05) is off,
dusk (0.55) is on at 55 %. The lens row is one write *per tile's lamp prototype material*: each tile's furniture
layer carries its own `/Furniture/Prototypes/LampCobra_V0`, so the composed block has **23** such lens materials
(measured on `scene.usda`; tile `0_-7` has no lamps), each shared by every lamp instance of that tile (138 in `2_-6`).
A tile with Bishop's Crooks adds a second material. Verified: one session write to
`/Furniture/Prototypes/LampCobra_V0/Looks/lamp/PreviewSurface.inputs:emissiveColor` changed the value read back through
the same material for all 138 instances (0.8,0.555,0.281 → 0,0,0).

The lamp-lens write is *not* per instance — unlike the vehicle lens, it is a material input, which is exactly why it is
worth doing.

Adjacent rows owned by the rest of M3 (recorded because the night frame needs them; the sun rotation was solved
numerically against `xformOpOrder = [rotateX, rotateY]` and verified to 1e-8):

| item | attribute | day | golden | dusk | night |
|---|---|---|---|---|---|
| sun elevation / azimuth (deg) | — | 42 / 128 | 15 / 205 | −3 / 262 | −14 / 280 |
| `/Sun` orientation | `xformOp:rotateX`, `rotateY` | −55.64 / 35.85 | −16.47 / −24.09 | 20.63 / −81.46 | −55.14 / 252.85 |
| `/Sun` intensity | `inputs:intensity` | 3.4·√sin42·2.5 = **6.95** | 3.4·√sin15·4.0 = **6.92** | 0 (below horizon) | 0 |
| `/Env` dome | `inputs:intensity`, `inputs:color` | 1500 | dusk sky EXR | dusk sky EXR | night sky EXR |

(day/golden sun intensity from `UEClient.cpp:410`, `3.4·sqrt(sin el)·SunK`; Kit's existing `setup_look` uses 3.0 for
the composed stage's own sun — the two are not the same unit path and must be reconciled in the preset work.)

---

## 7. Open unknowns — the Kit probes that must run before this is called done

1. **Does a shader input refresh after first draw?** `Emissive.inputs:scale` written once per preset. If not, the
   fallback is to author the scale before the material's first draw (build the night layer at open, then only flip
   between two pre-authored values in a variant set — expensive) or to deactivate/reactivate the tile payload.
   Highest-risk item in the whole design.
2. **Does a light prim's `inputs:intensity` / transform refresh?** The lamp pool and the headlamp beams depend on it.
   S3 proved primvars do not; lights were never probed.
3. **RTX light count.** 64 sphere lights + 12 spots + sun + dome: confirm in Kit (`/rtx` many-lights path) and measure
   the frame cost; the 64 cap is the browser's, not a measured Kit limit.
4. **Lamp candela under Kit exposure.** 245–275 cd at 9 m with the ACES op and the per-camera EV: the first Kit night
   frame sets the real scale factor; start at cd × N and tune (the browser's `PEAK_K = 3.0` suggests RTX may want
   less).
5. **Window level at night.** The mask bakes 0.55–1.0 radiance; `scale = 1` may bloom too hard on the lit panes
   (RTX bloom + exposure). The knob is the same `float4`, so this is a one-number tune.
6. **Equal treatment of the four presets.** golden = 0.05 means windows are *barely* on in the browser; verify the
   ACES frame does not read "day" (the browser relies on grade and sky for the golden look).
7. **Vehicle lens after a preset switch** (§5.3): measure whether it looks stale; if it does, implement the slot
   recycle, not a primvar write.

---

## 8. Prototype files and how to reproduce

All outputs are under `/tmp/m3_night/`; nothing in the repo's `out/` was modified.

```
tools/usd/night_windows.py            the prototype (masks, overlay, lights, verify, session)

# one tile (committed layer), writing the prototype under /tmp
cd /tmp && ~/.local/bin/uv run --no-config --no-project \
  --with usd-core --with numpy --with pillow python -u \
  /media/ubuntu_data/self-project/valdrada/tools/usd/night_windows.py build --tile 2_-6 \
  --preset night [--cap 64] \
  --src  /media/ubuntu_data/self-project/valdrada/out/usd/city/2_-6.usda \
  --furn /media/ubuntu_data/self-project/valdrada/out/usd/furn/2_-6.usda \
  --out  /tmp/m3_night/2_-6
# -> tex/ (46 masks, 676 KB), night.usda (166 KB, 209 materials), lights.usda (70 KB, 138 lights), stage.usda
# --cap 64 keeps the 64 nearest lamps (33 KB) — the live pool's shape; --preset day writes scale (0,0,0,1)
# and intensity 0 (a live pool authors no lights at all by day)

… verify --out /tmp/m3_night/2_-6 --src …/out/usd/city/2_-6.usda     # composition + preset-switch proof
… masks  --out DIR /tmp/m3_night/all/*.usda                          # the block's 107 masks
… block  --tiles /tmp/m3_night/all --out /tmp/m3_night/block          # master + block overlay + switch timing
… session --stage …/out/usd/scene.usda --tex /tmp/m3_night/block/tex --night 1.0
… session --stage …/out/usd/scene.usda --overlay /tmp/m3_night/block/block_night.usda --night 1.0
```

(`/tmp/m3_night/all` is the 24 tiles rebuilt with the current exporter; `/tmp/m3_night/build/2_-6.usda` is the same
for one tile. The committed `out/usd/city` layers give identical material counts.)

Measured, in one table:

| run | wall |
|---|---|
| rebuild 24 tiles (current exporter) | 81 s |
| 107 masks | 7.8 s |
| per-tile overlay (209 materials) | 0.4 s |
| block overlay (4,498 materials) | ~5 s |
| session authoring on the real stage | 2.2 s |
| preset switch (4,498 writes) | 48.8 ms |

---

The mask generators and the authoring helper in `tools/usd/night_windows.py` (`facade_mask`, `store_mask`,
`author_emissive_over`, `emissive_attrs`, `set_night`) are the code the exporter change and the host module should
adopt; only the `os.path` conventions differ.

## 9. Recommended implementation plan

1. **Exporter (mechanical, low risk):** move the mask generators into `usd_tex`, add the fourth map + the `/Emissive`
   node (`scale` default 0), rebuild the 24 tiles and `city/` (81 s + masks). Verify with the `verify` diff that no
   other attribute moved (the same check this prototype uses).
2. **Host night module** (`valdrada_omni/night.py`): cache the 4,498 `Emissive.inputs:scale` attributes at open (105 ms
   traversal), expose `apply_night(N)` with one `Sdf.ChangeBlock` (49 ms), and a lamp pool of 64 `SphereLight` prims +
   12 `SpotLight` beams with the browser's selection rule (nearest, hold-in-1.25×, fade). Wire it to
   `render.state.env.time_of_day` / `env.night` next to the sun/dome/exposure code.
3. **Kit probe before any tuning:** items 1–3 of §7 on one tile at night, one-frame A/B on the `float4`, the light
   intensity and a beam transform. If item 1 fails, stop and pick the variant-set or payload-reactivation fallback.
4. **Tuning pass** (§7 items 4–6) against the browser's night stills and the UE night capture, then the write-up into
   `docs-vitepress/explanation/conversion/environment-and-labels.md` and parity rows 42–44.
