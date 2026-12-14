# usd-block: OpenUSD scene of the Harlem block

The USD export the Omniverse / Isaac Sim 4.5 renderer opens by default: 24 near tiles of 512 m around W 120th St and
Amsterdam Ave (Morningside Heights and Harlem, 5,845 buildings), the far skyline ring, the vehicle fleet, Rocketbox
pedestrians with clips, street furniture, trees, sky domes and the night layer. Building prims carry `valdrada:name`,
`valdrada:bldgclass`, `valdrada:use`, `valdrada:bin` and `valdrada:bbl`. It is one block, not the whole city (`usd-city/`).

Entry stage: `scene.usda`. Get it into `out/usd/` of the code repository
(<https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse>), verified against `MANIFEST.json`:

```bash
./fetch scene                 # then: ./fetch scene --check [--deep]
```

The same files are one zip on Google Drive (<https://drive.google.com/drive/folders/1F6NvMw2Fwd-acIyqBv4nPoAvSmLCvcSf>):
`unzip valdrada-nyc-usd-public.zip -d out/`.

The CARLA pedestrian bank (`models/peds/BP_Walker_*`, its clips and its textures) carries Epic Games' MetaHuman terms and is not
in this folder; `sim/sim.usda` still names some of those walkers and those prims load empty. `scene.usda` and the renderer use
the Rocketbox pedestrians (MIT). Keep `LICENSES/` with the files.

This folder is part of the dataset `visionq-anon-2026/valdrada-nyc`, derived from Valdrada by Mehmet Kerem Turkcan. Sources,
licences (ODbL 1.0 for the OpenStreetMap-derived geometry, CC BY 4.0 for the vehicle models, MIT for Rocketbox, CC0 for
textures) and how to cite: see the dataset card, `../README.md`.
