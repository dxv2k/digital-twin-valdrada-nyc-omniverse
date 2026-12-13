---
title: The world model
kind: explanation
---

# The world model

Before there is a simulation there is a city. Valdrada's world model is not a hand-built level: it is a compiled
representation of New York City made from public records, stored in one metric frame, and split into representations
that suit simulation, near rendering and the distant skyline. This page explains what those representations are for
and why the system does not settle on one of them.

## Why compile records at all

The raw material is heterogeneous. Building footprints come from NYC Open Data, tax lots and facade filings from
separate city datasets, street centerlines from the transportation file, trees from a census, hydrants and subway
entrances from their own layers, elevation from USGS, imagery from NAIP, and missing colours and footprints from
OpenStreetMap. The files are large, their schemas change, and their geometry is not in a form a real-time simulation
can query.

Compiling once turns that into a stable input. The compiler pages through the records, caches the downloads, resolves
the joins between footprints, lots and facade filings, and writes binary tiles whose records the runtime can read
without a network call. That makes a run reproducible: the same compiled tiles plus a seed plus a step count are the
whole input to the simulation's state. It also makes a compile inspectable. A tile can be probed, a building can be
traced to its record, and a changed record changes the city at the next compile rather than in an artist's scene file.

The alternative — generating the city at run time from live services — would put network latency, service changes and
rate limits inside the simulation loop. It would also make a dataset impossible to reproduce after the source data
changed. The compiler is the boundary between the messy public record and the deterministic runtime.

![From public records to ground truth in four stages](/img/exA/pipeline.jpg)

*One block of Harlem at W 125th St and Lenox Ave at each stage: public records joined to tax lots and street
centrelines, compiled buildings and lane paint packed into binary tiles, the real-time client streaming and dressing
the block, and the rendered ground truth. Notice that stage 3 is a renderer's interpretation of stage 2, while stage 4
returns to the state rather than to stage 3's pixels. Composed by `tools/figures/compose.mjs`; source `docs-vitepress/assets/figures/pipeline.jpg`.*

## One metric frame

Everything in the compiled city uses one frame: metres from an anchor at 40.7831 N, 73.9712 W, with x east, y up and
z south. North is negative z. The anchor is mid-Manhattan, chosen so the local projection's distortion stays small
across the five boroughs.

The renderers and the core share that frame. The Python API does not: it exposes ENU metres, with x east, y north and
z up, because that is the convention its CARLA-modelled users expect. Geolocation is converted at the API boundary;
after compilation the core and the tiles never use latitude and longitude. This sounds like a small convention, but it
is the reason a take can move between renderers without a reprojection step and the reason an API pose and a track
record need an explicit conversion.

glTF packages use glTF's own right-handed convention, which maps one-to-one onto the tile frame (+X east, +Y up, +Z
south). Unreal exports use centimetres and Unreal's axes. Those conversions belong to the exporters, not to the city
model.

## What the compiler emits

The compiler does not emit one city. It emits several representations at different levels of detail, because the
simulation, a near camera and a distant skyline need different things.

```mermaid
flowchart LR
  RAW["Cached public records"] --> TILES["Near tiles<br/>512 m, records"]
  RAW --> FAR["Far tiles<br/>2,048 m, shells"]
  TILES --> CORE["Core<br/>simulation view"]
  TILES --> CELLS["Cell bake<br/>128 m packages"]
  TILES --> LOD["LOD build<br/>L4-L6 chunks"]
  CELLS --> RENDER["Renderers"]
  LOD --> RENDER
  FAR --> RENDER
```

**Near tiles** are the base unit. There are 3,532 of them at 512 m, holding 1,085,937 buildings across the five
boroughs. A tile is a single binary file with a `CTL1` header and typed-array sections: building footprint rings,
44-byte building records, road records, a road-graph node list, furniture records, a terrain grid and ground polygons
by surface type. It does not contain a mesh. A building record carries a footprint index, heights, floors, style,
palette, roof kind and window parameters; the renderer's facade generator turns those into walls and windows. A road
record carries the centreline, width, lane count, direction, speed, class and level; the core turns those into the lane
graph the traffic model follows.

**Far tiles** are 261 files at 2,048 m. They hold quantised building shells and a coarse terrain grid. They are not a
second simulation. They exist so a renderer can draw the skyline and the ground beyond the streamed near city without
loading full-detail geometry.

![The five boroughs shaded by building height, with the near and far rings](/img/exA/coverage.jpg)

*The original project's coverage figure: every building of the five boroughs shaded by height on its street network,
with the full-detail area around W 125th St and Lenox Ave in yellow and the far-field skyline in blue. Notice the scale
of the near city — 3,532 tiles of 512 m and 1,085,937 buildings — and that the yellow block is a small neighbourhood,
not the whole map. Composed by `tools/figures/compose.mjs`; source `docs-vitepress/assets/figures/coverage.jpg`.*

**Cells** are 128 m packages of static city, baked from the running page's generated detail. A 512 m tile contains
exactly 4 x 4 cells, so the fine grid nests cleanly inside the simulation's grid. A cell package is glTF with merged
meshes and instanced prototypes, plus a sidecar describing buildings, ground, roads, nodes, signals and materials. The
cell is the shared unit for the renderers that consume packages, because it is geometry rather than a tile record. The
Omniverse client is the exception: it uses 512 m tiles of a USD export instead, because that export path uses tiles and
the cell cache is not on its machine. By default it opens a static 24-tile block; its opt-in `--stream` mode loads the
tiles of the whole-city export around the cameras ([How the whole city loads in Omniverse](/explanation/omniverse-streaming)).

**LOD chunks** are the persistent skyline: chunks at levels 4 to 6, with level 6 always resident and every landmark
always resident. A chunk is replaced by its four children only when the children are resident and the chunk's
screen-space error exceeds the tier's threshold. This is what lets a cinematic camera see kilometres of city while the
near grid supplies the street it is actually on.

**Landmarks** are separate packages, because their geometry is authored rather than generated from records. The
registry is the authority on which landmarks are packaged and which are already drawn in full by a module.

![The 5 by 5 ring of 512 m tiles around W 120th St and Amsterdam Ave](/diagrams/exA-tile-block.svg)

*The static 24-tile block, the default Omniverse scene. The 5 × 5 radius-2 ring has 25 positions, but tile `0_-8` is not in
the compiled city, leaving 24. The red dot is W 120th St and Amsterdam Ave at (1024.2, −2939.6) m, 0.2 m inside tile
`2_-6`'s west edge. Notice the nesting: 128 m cells, 4 × 4 inside each 512 m tile, and the far skyline as 2,048 m
tiles within 8 km rather than a second simulation.*

![Omniverse aerial frame over the junction at the centre of the block](/img/exA/omni-aerial-rgb-6.jpg)

*Our Omniverse client, showcase run 2026-12-05, view 6: 55 m above a corner, looking down on the junction and four
blocks of roofs; frame 106 at 5.3 s. Notice the four-way crossing, the painted turn lanes and the traffic between the
blocks. The run loads the static 24-tile USD block described above; this frame is one camera inside that block, not a
map of all 24 tiles.*

## Why tiles and cells both exist

It is tempting to ask why the compiler does not emit one representation and be done. The answer is that the consumers
need different things.

The simulation needs *records*: a road graph, surface kinds, heights, building footprints as colliders. It does not need
a mesh, and giving it one would make the core heavier without making the simulation better. A tile is already the
right size for the streamer: 512 m is large enough that a ring of tiles covers a neighbourhood, and small enough that
loading one is a bounded operation.

A renderer needs *drawable content*: merged geometry, material keys, instance prototypes, labels. The simulation
generates that content at run time from the tile records, with facade shaders, window kits and dressed buildings. A USD
renderer cannot run those JavaScript generators, so the OpenUSD export writes the content it can represent into
portable layers. The earlier cell bake for the removed Unreal client was the same idea in another format; the cell
package spec stays in the repository as reference. The cell is therefore not a second source of truth; it is a
snapshot of the generated static detail, with a sidecar for the simulation-facing facts.

The 128 m size follows from that packaging role and from the 4 x 4 relationship with a tile. The repository states the
size; it does not record a separate derivation. What matters is the nesting: a renderer's loaded grid, the cell index
and the LOD tree all speak in 128 m units, while the compiler, the streamer and the map queries speak in 512 m tiles.

The cell cache is content-addressed. The key is a hash of the schema, the cell key, the source tree, the baker's
options and the tile files the cell reads. A cell whose inputs are unchanged is not baked again; a changed cell is
written beside the old one rather than overwriting it. That makes a bake repeatable and makes a stale package
detectable. The cache is also region-scoped: cells are baked for a region or a shot's load-set grid, not for every
square of the five boroughs. A grid cell that has not been baked is covered by the LOD chunks and appears as
`cells_missing` in a load set.

## Compiled versus generated

The most important distinction in the world model is between what the compiler knows and what a renderer invents.

The compiler knows the footprint, the base height, the roof height, the floor count, the style, the palette, the roof
kind and the window width. It does not know the final facade geometry, the punched walls, the sills, the cornices, the
storefront glazing, the doors or the parapets. The simulation generates those from the records. The OpenUSD export
captures as much of them as its materials represent. The same split applies to roads, furniture, trees and ground: positions and
types are compiled; geometry, materials and shading are generated.

This is why a change to a generated look is not automatically visible in the OpenUSD export or in Omniverse. The change
must reach the export, or be ported to that renderer's material family. A change to a compiled record reaches every renderer at the
next bake or render. The boundary is not arbitrary: it follows what can be traced to a public record and what is a
rendering decision.

The cell bake is also easy to confuse with the take harvest. The bake is part of the city: it produces static packages
that the package-based renderers read. The harvest captures one recorded camera path's geometry, materials, lights and
actors for OpenUSD and offline rendering. A harvest is one recording, not a new city.

## Why the build graph exists

A five-borough compile and a cell bake are expensive. The build graph in `tools/valdrada.mjs` wraps each lane's own tool,
hashes the step's inputs and records the outputs. A step is skipped when the manifest holds the same input hash, the
previous run succeeded and every recorded output still matches its hash. The result is that an unchanged step costs a
hash check, while a changed tile or a changed baker option invalidates exactly the work that depends on it.

This is a maintainability decision as much as a performance one. The city has many derived representations; without a
content-addressed build graph, every change would force a full rebuild or, worse, leave a renderer drawing a mix of old
and new content. The graph makes the dependency explicit and lets a developer trust that a skipped step really is
unchanged.

## Licences are part of the design

The compiled city is a derived database, and its licences constrain what can be shipped and what can be rendered.

The code is MIT, but the compiled city contains OpenStreetMap-derived data and is released under ODbL 1.0. A
redistribution or derived database must carry the OpenStreetMap attribution and remain under the ODbL. Rendered images
and labels are Produced Works: they can be licensed as the producer chooses, with the attribution, and where vehicles
or pedestrians appear they also credit CARLA Simulator under CC BY 4.0.

The walker bank adds a harder constraint. The photoreal pedestrian bodies are converted from CARLA and contain
MetaHuman-derived components. Epic's terms do not allow those assets to build or enhance a database or to train or test
AI, which covers the simulator's main dataset use. The Omniverse client therefore draws the Rocketbox set, which is
MIT, and the core can run with procedural walkers. The CARLA-derived bodies are never used for datasets. That is a
licensing constraint expressed as an engineering rule, not a rendering preference.

The exact terms and the attribution requirements are in [Licensing and data](/reference/licensing-and-data). The
licence table is the authority; this page only explains why the walker substitution exists at all.

## Limits of the model

The cell format is v0, and the specification is explicit about what is declared but not filled. The walker and lane
graphs, colliders and spawns in the sidecar are placeholders; the core still derives its simulation view from the
tiles. The cell cache path is a development-machine convention, not a repository path. A fresh checkout may have no
baked cells, in which case a cell-based renderer sees `cells_missing` and the LOD chunks have to cover the difference.

::: warning
The sidecar is not yet the core's input. Fields such as `nav.lanes`, `nav.sidewalks`, `nav.crossings`, `colliders` and
`spawns` are declared in the v0 contract but not populated, and `core/world/simTile.mjs` reads the tiles. The sidecar is
not yet a complete simulation description; that migration has not happened.
:::

The compiled city is also deliberately uneven. Records are incomplete, some footprints are gap-filled, some heights
are inferred, and the detailed areas are authored rather than compiled. The model is a useful approximation of New
York, not a survey. Its value is that the approximation is explicit, versioned and shared by every renderer.

## Where this leaves the simulation

The world model answers "what exists and where". The next question is "what moves, and who decides". That is the
simulation core: a headless process that owns the clock and the actor table and never draws.

The next page, [The simulation core](/explanation/simulation-core), is that headless process;
[The USD scene layout](/reference/usd-scene-layout) gives the exported package layout rather than the reasoning.
