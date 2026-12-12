#!/usr/bin/env python3
"""Download the building-metadata shards of the whole city from the public Hugging Face dataset repo and install them.

    uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py      # no account or token needed
    python3 tools/metadata/fetch_building_meta.py --tiles block --revision v1
    python3 tools/metadata/fetch_building_meta.py --check [--deep]                  # verify the installed shards, no install

Counterpart of tools/usd/fetch_usd.py (its download and report code, its manifest verification). Installs into
`client/public/data/buildings_meta/` (`--dest`): `index.json` and one `<tile>.json` per tile, 3,532 shards, about 300 MB.
The repo holds one `cells/<cx>_<cz>.tar.gz` per 2,048 m cell group; they are downloaded into the stage folder
`out/cache/building_meta_hf/` (resumable), verified against `MANIFEST.json`, and extracted. `--tiles` names tile keys
(comma-separated) or `block`: only the archives that hold them are downloaded, and every shard in those archives is
installed. The 24 Harlem block shards are in git already; this is for the rest of the city. `--check` compares the
installed shards of `--tiles` (default all) with the manifest's per-shard sizes (`--deep`: sha256).

Anonymous download works; a token (HF_TOKEN or `hf auth login`) only raises rate limits, and there is no token argument.
Without these shards a tile's building queries fail with `no_building_metadata`; the other build route is
tools/metadata/build_building_meta.py, which pulls the city's own layers and takes about 25 minutes.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "usd"))
import building_meta_pack as bp  # noqa: E402
import fetch_usd as fu  # noqa: E402  (hub_download, report: the USD fetcher's)

um = bp.um
DEFAULT_STAGE = bp.REPO_ROOT / "out" / "cache" / "building_meta_hf"


def wanted_tiles(spec: str | None) -> list[str] | None:
    if not spec or spec == "all":
        return None
    return list(bp.BLOCK) if spec == "block" else [t.strip() for t in spec.split(",") if t.strip()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=bp.DEFAULT_REPO, help=f"dataset repo id (default {bp.DEFAULT_REPO})")
    ap.add_argument("--revision", help="branch, tag or commit to fetch (default main)")
    ap.add_argument("--dest", type=Path, default=bp.DEFAULT_DIR, help="shard folder to install into (default client/public/data/buildings_meta)")
    ap.add_argument("--stage", type=Path, default=DEFAULT_STAGE, help="download folder for the archives (default out/cache/building_meta_hf)")
    ap.add_argument("--tiles", help="`all` (default), `block`, or comma-separated tile keys")
    ap.add_argument("--check", action="store_true", help="verify the installed shards against the manifest; no install")
    ap.add_argument("--deep", action="store_true", help="also verify sha256 (reads every byte)")
    args = ap.parse_args(argv)
    dest, stage, tiles = args.dest.resolve(), args.stage.resolve(), wanted_tiles(args.tiles)

    print(f"fetching MANIFEST.json from {args.repo}" + (f"@{args.revision}" if args.revision else ""), flush=True)
    fu.hub_download(args.repo, args.revision, stage, [um.MANIFEST_NAME])
    try:
        manifest = um.load_manifest(stage)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if manifest.get("kind") != "building-meta" or "shards" not in manifest:
        print(f"error: {args.repo} is not a building-metadata dataset (no kind/shards in its manifest)", file=sys.stderr)
        return 2
    shards = {s["path"]: s for s in manifest["shards"]}
    if tiles is not None:
        unknown = [t for t in tiles if f"{t}.json" not in shards]
        if unknown:
            print(f"error: not in the published set: {', '.join(unknown[:8])}", file=sys.stderr)
            return 2
    want = [shards[bp.INDEX]] + [s for p, s in shards.items() if p != bp.INDEX and (tiles is None or p[:-5] in set(tiles))]

    if args.check:
        res = um.verify(dest, want, deep=args.deep)
        res["extra"] = []      # shards outside --tiles are not an error
        return 0 if fu.report(res, str(dest), args.deep) else 1

    archives = bp.cells_for(manifest, tiles)
    entries = [f for f in manifest["files"] if f["path"] in set(archives) | {bp.INDEX}]
    print(f"downloading {len(entries)} files, {um.human(sum(e['size'] for e in entries))} into {stage} (resumable) ...", flush=True)
    fu.hub_download(args.repo, args.revision, stage, [bp.INDEX, *archives])
    res = um.verify(stage, entries, deep=args.deep)
    res["extra"] = []
    if not fu.report(res, "download", args.deep):
        return 1
    n = bp.unpack(stage, archives, dest)
    (dest / bp.INDEX).write_bytes((stage / bp.INDEX).read_bytes())
    present = [s for s in want if (dest / s["path"]).is_file()]
    res = um.verify(dest, present, deep=args.deep)
    res["extra"] = []
    print(f"installed {n} shards into {dest}")
    return 0 if fu.report(res, str(dest), args.deep) else 1


if __name__ == "__main__":
    sys.exit(main())
