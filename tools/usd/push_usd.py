#!/usr/bin/env python3
"""Publish a USD export to its public Hugging Face dataset repo (and, for the block, as the zip for Google Drive).

    python3 tools/usd/push_usd.py --dry-run                     # write MANIFEST.json, list what would go, no network
    python3 tools/usd/push_usd.py --zip valdrada-nyc-usd.zip    # the same files as one zip (top folder usd/), no network
    HF_TOKEN=... uv run --with "huggingface_hub>=1,<2" python tools/usd/push_usd.py [--tag v2]
    python3 tools/usd/push_usd.py --set full --dry-run          # the whole-city export (out/usd_full), Hugging Face only

Two named sets (`usd_manifest.SETS`): `block` (default: `out/usd`, repo `visionq-anon-2026/valdrada-nyc-usd`, entry stage
`scene.usda`) and `full` (`out/usd_full`, repo `visionq-anon-2026/valdrada-nyc-usd-full`, entry `scene_full.usda`; logs,
progress files, lock files and `export.pid` are not part of it). Each destination carries exactly the files of
`<src>/MANIFEST.json` (path, size, sha256 of every published file, the commit of this code repository, the date and the
tool versions), so `fetch_usd.py --check` passes on either. The CARLA pedestrian bank (`usd_manifest.NOT_REDISTRIBUTED`,
Epic Games' MetaHuman terms) and `.cache/` are never published. The zip exists for the block only (the full set is
10.1 GB and lives on Hugging Face).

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
    ap.add_argument("--set", dest="set_name", choices=sorted(um.SETS), default=um.DEFAULT_SET,
                    help="export set: block (out/usd, default) or full (out/usd_full, the whole city)")
    ap.add_argument("--repo", help="dataset repo id (default: the set's repo)")
    ap.add_argument("--src", type=Path, help="export folder (default: the set's folder under the repository)")
    ap.add_argument("--tag", help="tag the uploaded revision with this name (consumers pin it with --revision)")
    ap.add_argument("--dry-run", action="store_true", help="write MANIFEST.json and print the plan; no network")
    ap.add_argument("--zip", type=Path, metavar="PATH",
                    help="write MANIFEST.json and the zip of the same files; no network (block set only)")
    args = ap.parse_args(argv)

    spec = um.SETS[args.set_name]
    repo_id = args.repo or spec.repo
    if args.zip and spec.name != "block":
        print("error: --zip is for the block set; the full set is published on Hugging Face only", file=sys.stderr)
        return 2
    src: Path = (args.src or REPO_ROOT / spec.folder).resolve()
    if not (src / spec.entry).is_file():
        print(f"error: {src}/{spec.entry} does not exist; build the export first (docs: how-to/export-usd)", file=sys.stderr)
        return 2

    t0 = time.time()
    print(f"hashing {src} ...", flush=True)
    manifest = um.build_manifest(src, REPO_ROOT, exclude=spec.exclude)
    path = um.write_manifest(src, manifest)
    print(f"wrote {path} in {time.time() - t0:.0f} s: {manifest['file_count']} files, "
          f"{manifest['total_bytes']:,} bytes, code commit {manifest.get('code_repo', {}).get('commit')}")
    print(summarize(manifest))

    if args.zip:
        write_zip(src, manifest, args.zip)
        print(f"wrote {args.zip} ({um.human(args.zip.stat().st_size)}): upload it to the Drive folder")
        return 0
    if args.dry_run:
        print(f"dry run: would create (if missing) the dataset repo {repo_id}, upload_large_folder({src}) without "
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
    api.create_repo(repo_id, repo_type="dataset", exist_ok=True)
    print(f"uploading to dataset {repo_id} (resumable; re-run after an interruption) ...", flush=True)
    api.upload_large_folder(repo_id=repo_id, repo_type="dataset", folder_path=str(src),
                            ignore_patterns=[".cache/*", *um.NOT_REDISTRIBUTED, *spec.exclude])
    keep = {f["path"] for f in manifest["files"]} | {um.MANIFEST_NAME, ".gitattributes"}
    stale = sorted(set(api.list_repo_files(repo_id, repo_type="dataset")) - keep)
    for i in range(0, len(stale), 100):
        api.delete_files(repo_id, stale[i:i + 100], repo_type="dataset",
                         commit_message="Remove files the manifest does not list")
    if stale:
        print(f"deleted {len(stale)} repo files that are not in the manifest")
    if args.tag:
        api.create_tag(repo_id, tag=args.tag, repo_type="dataset")
        print(f"tagged {args.tag}")
    print(f"done: https://huggingface.co/datasets/{repo_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
