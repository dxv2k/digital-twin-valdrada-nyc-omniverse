---
title: Citation
kind: data
---

# Citation

Valdrada is developed and maintained by Mehmet Kerem Turkcan. If you use Valdrada, the compiled city or imagery rendered
with it, please cite Valdrada itself, not only the datasets. The BibTeX entry and the repository's `CITATION.cff` (below)
give the same title, author, version (0.7.1, the version in `package.json`) and repository. The Python client in
`PythonAPI/` keeps its own package number (0.3.0 in `PythonAPI/pyproject.toml`); cite the repository version.

```bibtex
@misc{turkcan2026valdrada,
  author       = {Turkcan, Mehmet Kerem},
  title        = {{Valdrada}: a real-data, real-time digital twin of New York City},
  year         = {2026},
  howpublished = {Software, version 0.7.1},
  url          = {https://github.com/mkturkcan/valdrada}
}
```

`CITATION.cff` at the repository root:

```yaml
cff-version: 1.2.0
title: "Valdrada: a real-data, real-time digital twin of New York City"
message: >-
  If you use this software, the compiled city or imagery rendered with it, please
  cite it as below. Valdrada is developed and maintained by Mehmet Kerem Turkcan.
type: software
version: "0.7.1"
abstract: >-
  A city-scale digital twin of the five boroughs of New York City compiled from
  public municipal records. 1,085,937 buildings, joined to tax-lot records and
  facade-inspection filings, are extruded, classified into 16 facade typologies
  and dressed with procedural architectural detail. Street centrelines with their
  recorded widths, lane counts, directions and speed limits become the roadbed,
  sidewalks, markings and the lane graph on which traffic is simulated. The city
  is compiled offline into 3,532 binary 512 m tiles and 261 far-field 2,048 m
  tiles, which a headless simulation core streams within a 1 km detail radius and
  a 13 km far-field radius. A CARLA-style Python API provides synchronous
  stepping, vehicle and pedestrian control, and RGB, semantic, instance and depth
  sensors with per-object visible and amodal boxes. An OpenUSD export and an
  Isaac Sim / Omniverse renderer draw the same state, served by the core.
authors:
  - family-names: Turkcan
    given-names: Mehmet Kerem
    affiliation: Columbia University
repository-code: "https://github.com/mkturkcan/valdrada"
license: MIT
keywords:
  - digital twin
  - New York City
  - urban simulation
  - synthetic data
  - procedural generation
  - semantic segmentation
  - OpenUSD
  - Omniverse Kit
  - open data
references:
  - type: data
    title: "NYC Open Data (Building Footprints, PLUTO, CSCL, Street Tree Census and others)"
    institution:
      name: City of New York
    url: "https://opendata.cityofnewyork.us/"
  - type: data
    title: "OpenStreetMap"
    notes: "© OpenStreetMap contributors, ODbL 1.0"
    url: "https://www.openstreetmap.org/copyright"
  - type: software
    title: "CARLA Simulator"
    notes: "Vehicle, pedestrian and prop assets, CC BY 4.0"
    url: "https://carla.org"
```

The Hugging Face dataset [`visionq-anon-2026/valdrada-nyc`](https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc) is derived
from Valdrada: its `core-data/` folder is a byte-for-byte mirror of the tiles, models and textures of the upstream dataset
[`mehmetkeremturkcan/valdrada`](https://huggingface.co/datasets/mehmetkeremturkcan/valdrada) at v0.7.1, and the USD scenes and
building records are compiled from them. If you use any folder of it, cite Valdrada as above, and add the dataset:

```bibtex
@misc{valdradanyc2026dataset,
  title        = {Valdrada NYC: OpenUSD scenes, building records and core data (dataset derived from Valdrada)},
  year         = {2026},
  howpublished = {Hugging Face dataset, visionq-anon-2026/valdrada-nyc},
  url          = {https://huggingface.co/datasets/visionq-anon-2026/valdrada-nyc},
  note         = {Derived from Turkcan, M. K., Valdrada, https://github.com/mkturkcan/valdrada}
}
```

The dataset card repeats the attribution of every other source (NYC Open Data and the dataset ids, OpenStreetMap, CARLA, Microsoft
Rocketbox, 100STYLE, the CC BY model authors, Poly Haven and ambientCG, the rooftop inventories) and carries the MetaHuman notice for
`core-data/models/peds24`.

Imagery rendered from the compiled city must carry the attributions listed under
[Acknowledgements](/data/acknowledgements), in particular “© OpenStreetMap contributors, ODbL 1.0”
(linked to <https://www.openstreetmap.org/copyright>) and, where CARLA assets appear,
“CARLA Simulator (carla.org), CC BY 4.0”. The MetaHuman notice also applies if the photoreal pedestrian bank appears; see
[Licensing](/data/licensing).

Releases up to 0.3.0 were published under the name BoundlessNYC; citations of those releases refer to this project. The
reason for the change of name is given at the end of [Acknowledgements](/data/acknowledgements#earlier-work-and-the-name).

## Related

- [Licensing](/data/licensing) — the terms behind the code, documentation, city and assets.
- [Acknowledgements](/data/acknowledgements) — every source and the full attribution text.
- [Data sources and provenance](/data/sources) — the dataset-by-dataset record.
