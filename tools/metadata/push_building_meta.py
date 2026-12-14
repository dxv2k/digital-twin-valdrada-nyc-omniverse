#!/usr/bin/env python3
"""Publish the building-metadata shards (`data/data/buildings_meta/`) to the public Hugging Face dataset repo.

    python3 tools/metadata/push_building_meta.py --dry-run     # pack into the stage folder, write MANIFEST.json, no network
    HF_TOKEN=... uv run --with "huggingface_hub>=1,<2" python tools/metadata/push_building_meta.py [--tag v1]

Counterpart of tools/usd/push_usd.py (same manifest, same upload). The shards are packed into one `cells/<cx>_<cz>.tar.gz`
per 2,048 m cell group beside `index.json`, `MANIFEST.json` and the dataset card `README.md` (tools/metadata/building_meta_card.md) (tools/metadata/building_meta_pack.py), in the stage folder
`out/cache/building_meta_pack/`; the upload is that folder, `upload_large_folder` (resumable: run it again after an
interruption), then every repo file the manifest does not list is deleted. `fetch_building_meta.py` is the consumer.

The token comes from `HF_TOKEN` or the cached `hf auth login` only. There is no token argument.
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import building_meta_pack as bp  # noqa: E402

um = bp.um
DEFAULT_STAGE = bp.REPO_ROOT / "out" / "cache" / "building_meta_pack"
CARD = Path(__file__).resolve().parent / "building_meta_card.md"      # the dataset card: staged as README.md, listed in the manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=bp.DEFAULT_REPO, help=f"dataset repo id (default {bp.DEFAULT_REPO})")
    ap.add_argument("--src", type=Path, default=bp.DEFAULT_DIR, help="shard folder (default data/data/buildings_meta)")
    ap.add_argument("--stage", type=Path, default=DEFAULT_STAGE, help="where the archives are written (default out/cache/building_meta_pack)")
    ap.add_argument("--tag", help="tag the uploaded revision (consumers pin it with fetch_building_meta.py --revision)")
    ap.add_argument("--dry-run", action="store_true", help="pack and write MANIFEST.json; no network")
    args = ap.parse_args(argv)

    t0 = time.time()
    args.stage.resolve().mkdir(parents=True, exist_ok=True)
    shutil.copyfile(CARD, args.stage.resolve() / "README.md")
    manifest = bp.pack(args.src.resolve(), args.stage.resolve())
    tiles = sum(1 for s in manifest["shards"] if s["path"] != bp.INDEX)
    raw = sum(s["size"] for s in manifest["shards"])
    print(f"packed {tiles} shards ({um.human(raw)}) into {sum(1 for f in manifest['files'] if f['path'].startswith('cells/'))} archives, {um.human(manifest['total_bytes'])} "
          f"published, in {time.time() - t0:.0f} s; code commit {manifest.get('code_repo', {}).get('commit')}")
    if args.dry_run:
        print(f"dry run: would create (if missing) the dataset repo {args.repo}, upload_large_folder({args.stage}), then delete repo "
              f"files the manifest does not list" + (f" and tag it {args.tag!r}" if args.tag else ""))
        return 0

    try:
        from huggingface_hub import HfApi
    except ImportError:
        HfApi = None
    if HfApi is None or not hasattr(HfApi, "upload_large_folder"):      # huggingface_hub 2.x dropped it
        print("error: needs huggingface_hub 1.x (HfApi.upload_large_folder). Run:\n"
              '  uv run --with "huggingface_hub>=1,<2" python tools/metadata/push_building_meta.py\n'
              'or: pip install "huggingface_hub>=1,<2"', file=sys.stderr)
        return 2
    api = HfApi()      # token: HF_TOKEN or the cached login, never an argument
    api.create_repo(args.repo, repo_type="dataset", exist_ok=True)
    print(f"uploading to dataset {args.repo} (resumable; re-run after an interruption) ...", flush=True)
    api.upload_large_folder(repo_id=args.repo, repo_type="dataset", folder_path=str(args.stage.resolve()), ignore_patterns=[".cache/*"])
    keep = {f["path"] for f in manifest["files"]} | {um.MANIFEST_NAME, ".gitattributes"}
    stale = sorted(set(api.list_repo_files(args.repo, repo_type="dataset")) - keep)
    for i in range(0, len(stale), 100):
        api.delete_files(args.repo, stale[i:i + 100], repo_type="dataset", commit_message="Remove files the manifest does not list")
    if stale:
        print(f"deleted {len(stale)} repo files that are not in the manifest")
    if args.tag:
        api.create_tag(args.repo, tag=args.tag, repo_type="dataset")
        print(f"tagged {args.tag}")
    print(f"done: https://huggingface.co/datasets/{args.repo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
