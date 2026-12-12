#!/usr/bin/env python3
"""Publish the USD export (`out/usd/`): to the public Hugging Face dataset repo, and as the zip for Google Drive.

    python3 tools/usd/push_usd.py --dry-run                     # write MANIFEST.json, list what would go, no network
    python3 tools/usd/push_usd.py --zip valdrada-nyc-usd.zip    # the same files as one zip (top folder usd/), no network
    HF_TOKEN=... uv run --with "huggingface_hub>=1,<2" python tools/usd/push_usd.py [--tag v2]

Both destinations carry exactly the files of `out/usd/MANIFEST.json` (path, size, sha256 of every published file, the
commit of this code repository, the date and the tool versions), so `fetch_usd.py --check` passes on either. The CARLA
pedestrian bank (`usd_manifest.NOT_REDISTRIBUTED`, Epic Games' MetaHuman terms) and `.cache/` are never published.

Upload: create the dataset repo if it does not exist, upload with `upload_large_folder` (resumable: run it again after an
interruption and only the missing files go up), then delete every file in the repo that the manifest does not list.
Optionally tag the result so a consumer can pin it with `fetch_usd.py --revision TAG`.

The token comes from `HF_TOKEN` or the cached `hf auth login` only. There is no token argument.
"""
from __future__ import annotations

import argparse
import sys
import zipfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import usd_manifest as um  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPO = "visionq-anon-2026/valdrada-nyc-usd"
DEFAULT_SRC = REPO_ROOT / "out" / "usd"


def summarize(manifest: dict) -> str:
    per: dict[str, list[int]] = {}
    for f in manifest["files"]:
        top = f["path"].split("/", 1)[0] + "/" if "/" in f["path"] else "(top level)"
        row = per.setdefault(top, [0, 0])
        row[0] += 1
        row[1] += f["size"]
    lines = [f"  {name:<14}{n:>6} files {um.human(b):>10}" for name, (n, b) in sorted(per.items())]
    lines.append(f"  {'total':<14}{manifest['file_count']:>6} files {um.human(manifest['total_bytes']):>10}"
                 f"  ({manifest['total_bytes']:,} bytes)")
    return "\n".join(lines)


def write_zip(src: Path, manifest: dict, dest: Path) -> None:
    """The published files plus MANIFEST.json under a top folder `usd/`, so `unzip -d out/` gives `out/usd/`."""
    tmp = dest.with_name(dest.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for rel in [f["path"] for f in manifest["files"]] + [um.MANIFEST_NAME]:
            z.write(src / rel, "usd/" + rel)
    tmp.replace(dest)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=DEFAULT_REPO, help=f"dataset repo id (default {DEFAULT_REPO})")
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC, help="export folder (default out/usd)")
    ap.add_argument("--tag", help="tag the uploaded revision with this name (consumers pin it with --revision)")
    ap.add_argument("--dry-run", action="store_true", help="write MANIFEST.json and print the plan; no network")
    ap.add_argument("--zip", type=Path, metavar="PATH", help="write MANIFEST.json and the zip of the same files; no network")
    args = ap.parse_args(argv)

    src: Path = args.src.resolve()
    if not (src / "scene.usda").is_file():
        print(f"error: {src}/scene.usda does not exist; build the export first (docs: how-to/export-usd)", file=sys.stderr)
        return 2

    t0 = time.time()
    print(f"hashing {src} ...", flush=True)
    manifest = um.build_manifest(src, REPO_ROOT)
    path = um.write_manifest(src, manifest)
    print(f"wrote {path} in {time.time() - t0:.0f} s: {manifest['file_count']} files, "
          f"{manifest['total_bytes']:,} bytes, code commit {manifest.get('code_repo', {}).get('commit')}")
    print(summarize(manifest))

    if args.zip:
        write_zip(src, manifest, args.zip)
        print(f"wrote {args.zip} ({um.human(args.zip.stat().st_size)}): upload it to the Drive folder")
        return 0
    if args.dry_run:
        print(f"dry run: would create (if missing) the dataset repo {args.repo}, upload_large_folder({src}) without "
              f".cache/ and the files that are not redistributed, then delete repo files the manifest does not list"
              + (f" and tag it {args.tag!r}" if args.tag else ""))
        return 0

    try:
        from huggingface_hub import HfApi
    except ImportError:
        HfApi = None
    if HfApi is None or not hasattr(HfApi, "upload_large_folder"):      # huggingface_hub 2.x dropped it
        print("error: needs huggingface_hub 1.x (HfApi.upload_large_folder). Run:\n"
              '  uv run --with "huggingface_hub>=1,<2" python tools/usd/push_usd.py\n'
              'or: pip install "huggingface_hub>=1,<2"', file=sys.stderr)
        return 2

    api = HfApi()      # token: HF_TOKEN or the cached login, never an argument
    api.create_repo(args.repo, repo_type="dataset", exist_ok=True)
    print(f"uploading to dataset {args.repo} (resumable; re-run after an interruption) ...", flush=True)
    api.upload_large_folder(repo_id=args.repo, repo_type="dataset", folder_path=str(src),
                            ignore_patterns=[".cache/*", *um.NOT_REDISTRIBUTED])
    keep = {f["path"] for f in manifest["files"]} | {um.MANIFEST_NAME, ".gitattributes"}
    stale = sorted(set(api.list_repo_files(args.repo, repo_type="dataset")) - keep)
    for i in range(0, len(stale), 100):
        api.delete_files(args.repo, stale[i:i + 100], repo_type="dataset",
                         commit_message="Remove files the manifest does not list")
    if stale:
        print(f"deleted {len(stale)} repo files that are not in the manifest")
    if args.tag:
        api.create_tag(args.repo, tag=args.tag, repo_type="dataset")
        print(f"tagged {args.tag}")
    print(f"done: https://huggingface.co/datasets/{args.repo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
