#!/usr/bin/env python3
"""Download the core's data (compiled tiles, models and textures) from the public Hugging Face dataset and verify it.

    ./fetch core                                     # 4,980 files, 4.84 GB into data/tiles, data/models, data/textures
    uv run --with huggingface_hub python core/fetch_data.py --only models     # one of the three folders
    uv run --with huggingface_hub python core/fetch_data.py --check [--deep]  # verify the installed files, no download

The dataset folder `core-data/` of `visionq-anon-2026/valdrada-nyc` is a mirror of what the core reads under `data/`: the
files of the upstream Valdrada dataset `mehmetkeremturkcan/valdrada` at revision v0.7.1 (`Content/tiles`, `Content/models`,
`Content/textures`), byte for byte. They land in `--dest` (default `data/`) as `tiles/`, `models/` and `textures/`, and
the folder's manifest beside them as `data/MANIFEST.json`. Verification compares every listed file with its size
(`--deep`: sha256) and the file count and total bytes. The other runtime banks (`data/fonts`, `data/luts`, `data/basis`,
`data/data/`) are in git, not here, and `data/data/buildings_meta/` is the building records (`./fetch buildings`).

Anonymous download works; a token (HF_TOKEN or `hf auth login`) only raises rate limits, and there is no token argument.
The download is resumable: run the same command again after an interruption. Reuses export/fetch_usd.py's download and
report code.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "export"))
import fetch_usd as fu  # noqa: E402
import usd_manifest as um  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=um.REPO, help=f"dataset repo id (default {um.REPO})")
    ap.add_argument("--revision", help="branch, tag or commit to fetch (default main)")
    ap.add_argument("--dest", type=Path, default=REPO_ROOT / "data", help="target folder (default data/)")
    ap.add_argument("--only", help=f"comma-separated subset of {', '.join(um.CORE_FOLDERS)} (default all three)")
    ap.add_argument("--check", action="store_true", help="verify the installed files against data/MANIFEST.json; no download")
    ap.add_argument("--deep", action="store_true", help="also verify sha256 of every file (reads all bytes)")
    args = ap.parse_args(argv)
    dest = args.dest.resolve()
    only = [s.strip().rstrip("/") for s in (args.only or "").split(",") if s.strip()]
    unknown = sorted(set(only) - set(um.CORE_FOLDERS))
    if unknown:
        print(f"error: unknown folder(s) {', '.join(unknown)}; choose from {', '.join(um.CORE_FOLDERS)}", file=sys.stderr)
        return 2

    def check(manifest: dict) -> int:
        result = um.verify(dest, um.select(manifest, only), deep=args.deep)
        result["extra"] = []          # data/ also holds the files of git: only the listed folders matter, extras are not an error
        return 0 if fu.report(result, str(dest), args.deep) else 1

    if args.check:
        manifest = fu.load_manifest_or_report(dest, um.CORE_PREFIX)
        return 2 if manifest is None else check(manifest)

    sizes: dict[str, int] = {}

    def fetch(paths: list[str]) -> None:
        fu.hub_download_files(args.repo, args.revision, dest, paths, sizes, um.CORE_PREFIX)

    print(f"fetching {um.CORE_PREFIX}/MANIFEST.json from {args.repo}" + (f"@{args.revision}" if args.revision else ""), flush=True)
    fetch([um.MANIFEST_NAME])
    manifest = fu.load_manifest_or_report(dest, um.CORE_PREFIX)
    if manifest is None:
        return 2
    sizes.update({e["path"]: e["size"] for e in manifest["files"]})
    entries = um.select(manifest, only)
    print(f"downloading {len(entries)} files, {um.human(sum(e['size'] for e in entries))} into {dest} (resumable) ...", flush=True)
    fetch([e["path"] for e in entries])
    return check(manifest)


if __name__ == "__main__":
    sys.exit(main())
