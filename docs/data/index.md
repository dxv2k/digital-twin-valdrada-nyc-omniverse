---
title: Data
kind: data
---

# Data

Public records go in on the left; the tiles, the sidecar, the overlays and a USD scene come out on the right.

```mermaid
flowchart LR
  P["public records<br/>NYC Open Data, NYS, OSM, USGS"]
  F["build/pipeline/fetch.mjs"]
  R["raw/"]
  C["build/pipeline/compile.mjs"]
  T["data/tiles/ binary tiles"]
  B["metadata/build_building_meta.py"]
  M["data/data/buildings_meta/"]
  W["gf38_bake.py, extract_docks.py,<br/>tree_forestry.mjs"]
  D["data/data/ other overlays"]
  K["core: core/serve.mjs"]
  U["out/usd/ OpenUSD"]
  O["Omniverse renderer"]
  P --> F
  F --> R
  R --> C
  C --> T
  C -- "columbia_campus.json" --> D
  P --> W
  W --> D
  T --> B
  P --> B
  B --> M
  T --> K
  M --> K
  D --> K
  T --> U
  M --> U
  U --> O
  K --> O
```

The city is compiled from public records into three products: binary tiles in `data/tiles/`, the per-building sidecar in
`data/data/buildings_meta/`, and runtime overlays in `data/data/`. `build/pipeline/fetch.mjs` caches the source files in
`raw/`; `build/pipeline/compile.mjs` writes the tiles (and `data/data/columbia_campus.json`); the other overlays come
from their own tools: `build/ar34/ground/gf38_bake.py` (ground fill), `build/pipeline/marinas/extract_docks.py`
(marinas) and `build/pipeline/tree_forestry.mjs` (forestry trees). `export/tile_to_usd.py` exports OpenUSD for the
Omniverse renderer. The core (`core/serve.mjs`) serves the tiles and the sidecar without drawing anything; the
Python API and the renderer read the world from it.

<div class="vd-stats">
<div class="vd-stat"><b>1,085,937</b><span>building records in 3,532 near tiles</span></div>
<div class="vd-stat"><b>1,081,184</b><span>of them matched to a city footprint (99.56 %)</span></div>
<div class="vd-stat"><b>5,845</b><span>buildings in the 24-tile research block</span></div>
<div class="vd-stat"><b>92</b><span>of those 5,845 carry a name</span></div>
<div class="vd-stat"><b>2,274</b><span>named buildings citywide (0.21 %)</span></div>
</div>

## Where to download it

```mermaid
flowchart LR
  HF[("Hugging Face dataset<br/>visionq-anon-2026/valdrada-nyc")]
  HF -->|"./fetch core"| C["data/tiles, data/models, data/textures<br/>4,980 files, 4.84 GB"]
  HF -->|"./fetch buildings"| B["data/data/buildings_meta/<br/>3,532 shards, 86 MB download"]
  HF -->|"./fetch scene"| S["out/usd/<br/>1,732 files, 1.49 GB"]
  HF -->|"./fetch city"| F["out/usd_full/<br/>31,068 files, 10.1 GB"]
  U["upstream Valdrada dataset<br/>mehmetkeremturkcan/valdrada v0.7.1"] -.->|"core-data/ is a byte-for-byte mirror"| HF
```

One public dataset, four folders (`core-data/`, `building-meta/`, `usd-block/`, `usd-city/`), each with its own `MANIFEST.json`
that `./fetch` verifies. Its card lists the sources, the licences and how to cite; it is derived from
[Valdrada](https://github.com/mkturkcan/valdrada) by Mehmet Kerem Turkcan, who is credited first in [Citation](/data/citation).

## The pages

<div class="vd-cards">
<a class="vd-card" href="/data/sources"><span class="vd-card__kicker">Provenance</span><span class="vd-card__title">Data sources</span><span class="vd-card__text">Every dataset and ID, the cache file, what we take and the tile, API or USD field it becomes.</span></a>
<a class="vd-card" href="/data/building-metadata"><span class="vd-card__kicker">Buildings</span><span class="vd-card__title">Names and uses</span><span class="vd-card__text">The name, use, BIN, BBL and address of 5,845 buildings: where they come from, how complete they are, and why the tile record has none.</span></a>
<a class="vd-card" href="/data/licensing"><span class="vd-card__kicker">Terms</span><span class="vd-card__title">Licensing</span><span class="vd-card__text">MIT code, CC BY documentation, ODbL city, per-asset terms and the MetaHuman restriction.</span></a>
<a class="vd-card" href="/data/acknowledgements"><span class="vd-card__kicker">Attribution</span><span class="vd-card__title">Acknowledgements</span><span class="vd-card__text">Every external source and the notice its licence requires in a release or a rendered image.</span></a>
<a class="vd-card" href="/data/citation"><span class="vd-card__kicker">Credit</span><span class="vd-card__title">Citation</span><span class="vd-card__text">The BibTeX entry, the CFF record, and what imagery rendered from the city must carry.</span></a>
</div>

## What the compiler writes

The compiled city is not a copy of the raw data. A building becomes a fixed 44-byte record plus a ring of `float32`
pairs in `bldgXZ`; a road becomes a 24-byte record plus a ribbon; furniture becomes a 20-byte record and a pose. The
tile header keeps a string table for road names and the lane graph the simulation runs on. There is no building-name
table, no address table and no tax-lot table in a tile.

| Record | Bytes | Fields |
|---|---:|---|
| Building (`bldg`) | 44 | `start`, `len`, `landmarkId`, `baseY`, `height`, `floors`, `style`, `r`/`g`/`b`, `roofKind`, `flags`, `lit`, `floorH`, `winW`, `storeH`, `blind`, `area`, `colorVar`, `frontIdx` |
| Road (`roads`) | 24 | `start`, `len`, `rclass`, `oneway`, `width`, `lanes`, `park`, `level`, `speed`, `nameIdx`, `mouthA`, `mouthB`, `segId` |
| Furniture (`furn`) | 20 | kind `k`, parameters `p0`–`p2`, position `x`/`y`/`z`, rotation |

The building's name, address, BIN, BBL, PLUTO class and year are kept beside the tile, in the sidecar, keyed by
`(tile, index)`; [What we know about each building](/data/building-metadata) gives the fields, the join and the coverage.
The tile is the key the sidecar and the USD export share: the sidecar row `(tile, index)` and the USD prim describe the
same building. For example, building id `1_-5:39` is record 39 of tile `1_-5` and the prim `/Tile/Buildings/B0039`.

![The compiled city drawn by the Omniverse renderer](/img/conv/overview-omni-aerial.jpg)

*The compiled blocks and park, drawn by the Omniverse renderer (Isaac Sim) from the tiles and the USD export.*

## Related

- [Explanation: the world model](/explanation/world-model) — how records are compiled into tiles and cells.
- [Explanation: conversion, tile translation](/explanation/conversion/tiles) — the CTL1 container and the converter.
- [Reference: licensing and data](/reference/licensing-and-data) — the per-asset reference view.
- [How-to: build the city from source](/how-to/build-from-source) — the fetch and compile commands behind these tables.
