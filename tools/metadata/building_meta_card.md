---
license: other
pretty_name: Valdrada NYC digital twin, building records (whole city)
---
# Valdrada NYC, building records of the whole city

One record for each of the 1,085,937 buildings of the Valdrada NYC digital twin (all five boroughs): name, BIN, BBL,
address, NYC building class and land use, construction year, floors, height, base elevation, footprint polygon with its
courtyards, and how the record was matched. The core answers `World.get_buildings`, `get_building` and `get_building_at`
of the Python client (`spatialtwin`) from these files, and the USD exporter writes them onto the building prims
(`valdrada:name`, `valdrada:bldgclass`, `valdrada:use`, `valdrada:bin`, `valdrada:bbl`). Without them, a tile's building
queries fail with `no_building_metadata`. The 24 tiles of the Harlem block are already in the code repository; this
dataset holds the rest of the city.

Code repository: https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse

## Get it

No account or token is needed (the dataset is public). From the root of the code repository:

```bash
uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py          # all 3,532 tiles: about 85 MB download, 295 MB installed
uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py --tiles block     # only the 24 Harlem tiles
uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py --check          # verify the installed shards
```

The script downloads `MANIFEST.json` and the archives that hold the tiles you ask for, verifies them against the manifest
and installs `data/data/buildings_meta/` (`index.json` and one `<tile>.json` per tile, 3,532 shards).

## Layout

| Path | Contents |
|---|---|
| `cells/<cx>_<cz>.tar.gz` | the `<tile>.json` shards of one 2,048 m cell group (4 x 4 tiles of 512 m); 273 archives |
| `index.json` | version, coordinate frame, sources with their dates, the field names of a row, the class and land-use tables, totals (city, per borough, per tile) and each tile's bounding box |
| `MANIFEST.json` | every file with its size and sha256, the producing commit and the date |

A shard is `{"tile": "1_-5", "rows": [[...]]}`; a row follows the `fields` list of `index.json`. A building's id is
`<tile>:<row index>`. Coordinates are the API's ENU metres (x east, y north) from 40.7831 N, 73.9712 W.

Match quality over the 1,085,937 buildings: 1,081,184 match an NYC building footprint (BIN, BBL, name, year) and take the
MapPLUTO facts of their lot; 4,657 are buildings the compiler gap-filled from OpenStreetMap, which take the MapPLUTO lot
that holds them (BBL and lot facts, no BIN); 96 match neither (geometry only).

## Sources and licences
Building footprints (BIN, BBL, name, construction year): NYC Office of Technology and Innovation (OTI) building footprints
layer, NYC Open Data, 1,082,865 features pulled 2026-12-10 (last edited 2026-12-06). Use, class, address, year built, lots:
MapPLUTO release 26v3, NYC Department of City Planning, 856,677 features pulled 2026-12-10. Landmark names: the registry of
the code repository. NYC Open Data has no use restrictions under its terms of use; attribution to the City of New York.
MapPLUTO is provided by the NYC Department of City Planning for informational purposes only; DCP does not warrant its
completeness, accuracy, content or fitness for any purpose. Buildings gap-filled from OpenStreetMap carry geometry only
(© OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright). The licence terms of the code
repository's data are in its `LICENSING.md`. Rebuild from source with `tools/metadata/build_building_meta.py`
(about 25 minutes).
