---
title: Citation
kind: data
---

# Citation

Valdrada is developed and maintained by Mehmet Kerem Turkcan. If you use Valdrada, the compiled city or imagery rendered
with it, please cite Valdrada itself:

```bibtex
@misc{turkcan2026valdrada,
  author       = {Turkcan, Mehmet Kerem},
  title        = {{Valdrada}: a real-data, real-time digital twin of New York City},
  year         = {2026},
  howpublished = {Software, version 0.7.1},
  url          = {https://github.com/mkturkcan/valdrada}
}
```

The repository carries a machine-readable [CITATION.cff](https://github.com/mkturkcan/valdrada/blob/main/CITATION.cff).
Its record:

```yaml
cff-version: 1.2.0
title: "Valdrada: a real-data, real-time digital twin of New York City"
message: >-
  If you use this software, the compiled city or imagery rendered with it, please
  cite it as below. Valdrada is developed and maintained by Mehmet Kerem Turkcan.
type: software
version: "0.6.1"
abstract: >-
  A city-scale digital twin of the five boroughs of New York City compiled from
  public municipal records. 1,085,937 buildings, joined to tax-lot records and
  facade-inspection filings, are extruded, classified into 16 facade typologies
  and dressed with procedural architectural detail. Street centrelines with their
  recorded widths, lane counts, directions and speed limits become the roadbed,
  sidewalks, markings and the lane graph on which traffic is simulated. The city
  is compiled offline into 3,532 binary 512 m tiles and 261 far-field 2,048 m
  tiles, which a WebGL2 client streams within a 1 km detail radius and a 13 km
  far-field radius. A CARLA-style server and Python API provide synchronous
  stepping, vehicle and pedestrian control, and RGB, semantic, instance and depth
  sensors with per-object visible and amodal boxes. A packaged Unreal Engine 5
  client renders the same simulation, run by a headless core, through the same API.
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
  - WebGL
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

::: warning Version in the CFF
The checked-in `CITATION.cff` still declares `version: "0.6.1"`, while the release, `package.json` and the BibTeX above
are `0.7.1`. Use the BibTeX or the release's own metadata until the CFF is updated; the CFF block above is reproduced
as it is in the repository, not as it should be.
:::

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
