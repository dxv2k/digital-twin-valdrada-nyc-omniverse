#!/usr/bin/env python3
"""The building-metadata distribution format shared by push_building_meta.py and fetch_building_meta.py.

The sidecar (client/public/data/buildings_meta/: index.json and one `<tile>.json` shard per tile) is 3,532 small files,
about 300 MB, so it is published as one `cells/<cx>_<cz>.tar.gz` per 2,048 m cell group (4 x 4 tiles: the join unit of
tools/metadata/build_building_meta.py; about 270 archives) plus `index.json` and a `MANIFEST.json`. Archives are
deterministic (sorted members, no timestamps or owners), so packing the same shards twice gives the same bytes and hashes.

The manifest is tools/usd/usd_manifest.py's (format, created, tools, code commit, `files` with path/size/sha256 of what is
published: index.json and the archives), imported, not copied, and verified with its `verify`. It adds `shards`: the same
triple for every extracted file (`<tile>.json`, `index.json`), which is what `fetch_building_meta.py --check` verifies an
installed folder against.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import re
import sys
import tarfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools" / "usd"))
import usd_manifest as um  # noqa: E402

DEFAULT_REPO = "visionq-anon-2026/valdrada-nyc-building-meta"
DEFAULT_DIR = REPO_ROOT / "client" / "public" / "data" / "buildings_meta"
CELL_TILES = 4
INDEX = "index.json"
SHARD = re.compile(r"^(-?\d+)_(-?\d+)\.json$")
# the 24-tile Harlem block, the shards kept in git (tools/metadata/build_building_meta.py BLOCK)
BLOCK = [f"{ix}_{iz}" for ix in range(0, 5) for iz in range(-8, -3) if f"{ix}_{iz}" != "0_-8"]


def cell_of(tile: str) -> str:
    ix, iz = tile.split("_")
    return f"{int(ix) // CELL_TILES}_{int(iz) // CELL_TILES}"


def archive_path(cell: str) -> str:
    return f"cells/{cell}.tar.gz"


def shard_tiles(folder: Path) -> list[str]:
    """Tile keys of the shards in `folder`, sorted."""
    keys = [m.group(0)[:-5] for p in folder.iterdir() if (m := SHARD.match(p.name))]
    return sorted(keys, key=lambda k: tuple(int(v) for v in k.split("_")))


def _add(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    ti = tarfile.TarInfo(name)
    ti.size, ti.mtime, ti.mode, ti.uid, ti.gid, ti.uname, ti.gname = len(data), 0, 0o644, 0, 0, "", ""
    tar.addfile(ti, io.BytesIO(data))


def pack(src: Path, stage: Path) -> dict:
    """Write index.json, cells/*.tar.gz and MANIFEST.json for the shards of `src` into `stage`; returns the manifest."""
    if not (src / INDEX).is_file():
        raise SystemExit(f"error: {src / INDEX} does not exist; build the sidecar first (tools/metadata/build_building_meta.py)")
    tiles = shard_tiles(src)
    if not tiles:
        raise SystemExit(f"error: no shards in {src}")
    (stage / "cells").mkdir(parents=True, exist_ok=True)
    for old in (stage / "cells").glob("*.tar.gz"):
        old.unlink()
    shards = []
    groups: dict[str, list[str]] = {}
    for t in tiles:
        groups.setdefault(cell_of(t), []).append(t)
    for cell, ts in sorted(groups.items()):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for t in ts:
                data = (src / f"{t}.json").read_bytes()
                _add(tar, f"{t}.json", data)
                shards.append({"path": f"{t}.json", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        with open(stage / archive_path(cell), "wb") as f:
            with gzip.GzipFile(fileobj=f, mode="wb", compresslevel=9, mtime=0) as gz:
                gz.write(raw.getvalue())
    index = (src / INDEX).read_bytes()
    (stage / INDEX).write_bytes(index)
    shards.append({"path": INDEX, "size": len(index), "sha256": hashlib.sha256(index).hexdigest()})
    manifest = um.build_manifest(stage, REPO_ROOT)
    manifest["kind"] = "building-meta"
    manifest["shards"] = shards
    um.write_manifest(stage, manifest)
    return manifest


def cells_for(manifest: dict, tiles: list[str] | None) -> list[str]:
    """Archive paths that hold `tiles` (all archives when None), checked against the manifest."""
    have = {f["path"] for f in manifest["files"]}
    if tiles is None:
        return sorted(p for p in have if p.startswith("cells/"))
    want = sorted({archive_path(cell_of(t)) for t in tiles})
    absent = [t for t in tiles if archive_path(cell_of(t)) not in have]
    if absent:
        raise SystemExit(f"error: no archive for tile(s) {', '.join(absent[:5])}: not in the published set")
    return want


def unpack(stage: Path, archives: list[str], dest: Path) -> int:
    """Extract the archives into `dest`; returns the number of shards written."""
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    for a in archives:
        with tarfile.open(stage / a, "r:gz") as tar:
            for m in tar.getmembers():
                if not m.isfile() or "/" in m.name or not SHARD.match(m.name):
                    raise SystemExit(f"error: unexpected member {m.name!r} in {a}")
                tmp = dest / (m.name + ".part")
                tmp.write_bytes(tar.extractfile(m).read())
                tmp.replace(dest / m.name)
                n += 1
    return n


if __name__ == "__main__":
    sys.exit("library module: run push_building_meta.py or fetch_building_meta.py")
