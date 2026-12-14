# usd-city: OpenUSD export of the whole city

3,532 near tiles of 512 m (1,085,937 buildings), 261 far skyline tiles of 2,048 m, trees, street furniture, the night layers,
the shared textures, vehicles and Rocketbox pedestrians, as 149 district stages and the master stages `scene_full.usda` and
`scene_full_night.usda` (too large to open whole; open a district, or start the streaming renderer). Building prims carry
`valdrada:name`, `valdrada:bldgclass`, `valdrada:use`, `valdrada:bin` and `valdrada:bbl`; semantic labels are class-only.

| Path | Contents |
|---|---|
| `scene_full.usda`, `scene_full_night.usda` | the master stages: all tiles as payloads at their world positions, the far tiles and the recorded traffic |
| `districts/<name>.usda`, `districts/<name>_night.usda` | 149 district stages of 10 to 36 tiles each, small enough for Kit's 65,533 semantic labels |
| `districts.json`, `far_cells.json` | per district: borough, area, tile keys, bounds, building count, stage paths; how a far tile is split into cells |
| `tiles/`, `city/`, `trees/`, `furn/`, `far/`, `night/`, `meta/` | one payload per near tile and the binary `.usdc` layers per tile |
| `textures/`, `sky/`, `models/`, `vehicles/`, `walkers/`, `sim/` | assets shared by all tiles |
| `LICENSES/`, `MANIFEST.json` | licence texts (keep them with the files); every file with its size and sha256 |

Get it into `out/usd_full/` of the code repository (<https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse>):

```bash
./fetch city --list-districts           # the 149 districts
./fetch city --district manhattan_010   # one district (Midtown / Times Square), 0.2 to 0.6 GB; add --night for the night stage
./fetch city                            # everything; then ./fetch city --check
```

Like `usd-block/`, the CARLA pedestrian bank (Epic Games' MetaHuman terms) is not in this folder; the pedestrians are Rocketbox (MIT).
This folder is part of the dataset `visionq-anon-2026/valdrada-nyc`, derived from Valdrada by Mehmet Kerem Turkcan. Sources,
licences and how to cite: see the dataset card, `../README.md`.
