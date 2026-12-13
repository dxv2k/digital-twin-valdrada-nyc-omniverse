---
title: Data
kind: data
---

# Data

Valdrada is compiled from public records. Every dataset is fetched once into `data/raw`, compiled into binary tiles, a
cell package or a runtime data module, and read by the renderers; nothing about the city is drawn from an unrecorded
source. These pages state what each dataset contributes, which field it becomes, what licence it carries and what a
consumer can still recover at the end.

![Public records, the compiled city, the real-time render and its ground truth for one block of Harlem](/img/data/pipeline.jpg)

*The original project's pipeline figure (`docs-vitepress/assets/figures/pipeline.jpg`): public records, the compiled city, the
real-time render and its ground truth, for one block of Harlem. Look at the middle step: the compiler is where a
footprint becomes a building record, and where most of the record's context is dropped.*

<div class="vd-stats">
<div class="vd-stat"><b>1,085,937</b><span>building records in 3,532 near tiles</span></div>
<div class="vd-stat"><b>19</b><span>NYC and NYS dataset rows in Data sources (one row bundles 7 planimetric layers)</span></div>
<div class="vd-stat"><b>5,845</b><span>buildings in the 24-tile research block</span></div>
<div class="vd-stat"><b>13</b><span>of them carry a landmark name</span></div>
<div class="vd-stat"><b>84</b><span>raw footprint NAME fields in the block (1.4 %)</span></div>
</div>

## The pages

<div class="vd-cards">
<a class="vd-card" href="/data/sources"><span class="vd-card__kicker">Provenance</span><span class="vd-card__title">Data sources</span><span class="vd-card__text">Every dataset and ID, the cache file, what we take and the tile, API or USD field it becomes.</span></a>
<a class="vd-card" href="/data/building-metadata"><span class="vd-card__kicker">Buildings</span><span class="vd-card__title">Names and uses</span><span class="vd-card__text">The name, use, BIN, BBL and address of 5,845 buildings: where they come from, how complete they are, and why the tile record has none.</span></a>
<a class="vd-card" href="/data/licensing"><span class="vd-card__kicker">Terms</span><span class="vd-card__title">Licensing</span><span class="vd-card__text">MIT code, CC BY documentation, ODbL city, per-asset terms and the MetaHuman restriction.</span></a>
<a class="vd-card" href="/data/acknowledgements"><span class="vd-card__kicker">Attribution</span><span class="vd-card__title">Acknowledgements</span><span class="vd-card__text">Every external source and the notice its licence requires in a release or a rendered image.</span></a>
<a class="vd-card" href="/data/citation"><span class="vd-card__kicker">Credit</span><span class="vd-card__title">Citation</span><span class="vd-card__text">The BibTeX entry, the CFF record, and what imagery rendered from the city must carry.</span></a>
</div>

The five pages answer, in order: where a dataset lands, whether a building has a name or a use, which licence
covers it, whom to credit, and how to cite the project.

## The trail in one picture

![The data trail: public records, the raw cache, the compiled banks, and the consumers](/diagrams/data-overview.svg)

*Four stages and two worked records. The keys change at every stage: a public record is addressed by BIN or BBL, a tile
record by `(tile, index)`, a USD prim by `buildingId` inside a tile layer. Look at the red line in the last column:
names, addresses and use classes stop at the raw cache.*

## What the compiler writes

The compiled city is not a copy of the raw data. A building becomes a fixed 44-byte record and a ring of `float32`
vertices; a road becomes a 24-byte record and a ribbon; furniture becomes a 20-byte record (kind, three parameters and a
pose). The tile header keeps a string table for road names and the road graph for the simulation. There is no
building-name table, no address table and no tax-lot table in a tile.

![A building record's fields and what each consumer receives](/diagrams/data-building-record.svg)

*The 44 bytes of a building record and the four consumers. Look at the field list against the outputs: the tile, the
USD prim and the Python API all carry `floors`, `style`, height and `landmarkId`; none carries a name, an address, a
BIN, a BBL or a PLUTO building class.*

## Related

- [Explanation: the world model](/explanation/world-model) — why records are compiled into tiles and cells.
- [Explanation: conversion, tile translation](/explanation/conversion/tiles) — the CTL1 container and the converter.
- [Reference: licensing and data](/reference/licensing-and-data) — the per-asset reference view.
- [How-to: build the city from source](/how-to/build-from-source) — the fetch and compile commands behind these tables.
