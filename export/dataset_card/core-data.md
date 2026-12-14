# core-data: the simulation core's tiles, models and textures

The compiled city and its asset banks as the core (`core/serve.mjs`) reads them: `tiles/` (3,532 near tiles of 512 m, 261 far
tiles of 2,048 m, bridges), `models/` (vehicles, props, pedestrians, trees, landmarks) and `textures/`. It is a byte-for-byte
mirror of `Content/tiles`, `Content/models` and `Content/textures` of the upstream dataset
[`mehmetkeremturkcan/valdrada`](https://huggingface.co/datasets/mehmetkeremturkcan/valdrada) at revision v0.7.1 (Valdrada by
Mehmet Kerem Turkcan, MIT): the same paths, sizes and bytes. The notices of the models are beside them (`models/peds24/NOTICE.md`,
`models/landmarks/NOTICE_liberty.md`, `models/trees25/NOTICE.md`, ...).

Download it into `data/` of the code repository (<https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse>); the manifest
lands beside the folders as `data/MANIFEST.json`:

```bash
./fetch core                      # then: ./fetch core --check [--deep]
./fetch core --only textures      # one of tiles, models, textures
```

**`models/peds24/` carries Epic Games' MetaHuman terms:** do not use the CARLA pedestrians to build a dataset or to train or test a
model (`models/peds24/NOTICE.md`); the core's `--pedestrians procedural` replaces them. This folder is part of the dataset
`visionq-anon-2026/valdrada-nyc`. Sources, licences (ODbL 1.0 for the compiled tiles, CC BY 4.0 for the CARLA and author models, MIT
for Rocketbox, CC0 for textures) and how to cite Valdrada: see the dataset card, `../README.md`.
