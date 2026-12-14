#!/usr/bin/env python3
"""Publish the whole dataset `visionq-anon-2026/valdrada-nyc`: build its staging tree and upload it.

    python3 export/push_dataset.py --dry-run             # build out/hf_staging/valdrada-nyc/, print files and bytes per folder, no network
    python3 export/push_dataset.py --zip valdrada-nyc-usd-public.zip   # the Harlem block as the zip for Google Drive, no network
    HF_TOKEN=... uv run --with "huggingface_hub>=1,<2" python export/push_dataset.py [--only usd-block,core-data] [--tag v1]

Four folders, four local sources, each with its own `MANIFEST.json` (path, size, sha256 of every file, the commit of this code
repository, the date, the tool versions; paths relative to the folder):

    usd-block/      out/usd/                    the Harlem block scene           (set `block` of usd_manifest.SETS)
    usd-city/       out/usd_full/               the whole-city scene             (set `full`; logs, progress and lock files left out)
    building-meta/  data/data/buildings_meta/   the building records, packed     (metadata/building_meta_pack.py)
    core-data/      data/tiles, models, textures  what the core reads            (the files of upstream Valdrada v0.7.1, see below)

and at the root `README.md` (the dataset card, export/dataset_card/README.md with the sizes filled in from the manifests),
`CITATION.cff` and `LICENSES/` (from `out/usd/LICENSES/`). Each folder also has a short `README.md` pointing to the root card.

The staging tree `out/hf_staging/valdrada-nyc/` is made of hard links (same file system as the sources, no copy, no extra
disk), so what is uploaded is exactly what the manifests list: `.cache/`, the CARLA pedestrian bank
(`usd_manifest.NOT_REDISTRIBUTED`, Epic Games' MetaHuman terms) and the set's junk patterns never enter it. The USD folders
and `building-meta/` carry their folder `README.md` in the manifest (they are downloaded whole into a folder of their own);
`core-data/README.md` is not listed, because core-data is downloaded into `data/`, where it would be a stray file. Running
the tool again updates the links in place and keeps the Hub client's resume state in `.cache/`.

core-data is every regular file under `data/tiles`, `data/models` and `data/textures`. That is exactly the 4,980 files and
4,841,953,973 bytes of the upstream download (`hf download mehmetkeremturkcan/valdrada --revision v0.7.1 --include
"Content/tiles/*" --include "Content/models/*" --include "Content/textures/*"`): the listing of that revision was compared
with these folders, same paths and sizes, nothing extra. What is not there on purpose: `data/data/buildings_meta/` is
generated here (metadata/build_building_meta.py) and published as `building-meta/`; `data/tiles_*` are local experiments;
`data/fonts`, `data/luts`, `data/basis` and the rest of `data/data/` are in git.

Upload: create the dataset repo if it does not exist (public), upload with `upload_large_folder` (resumable: run it again after
an interruption and only the missing files go up), then delete every file in the repo that the manifests do not list.
`--only` stages and uploads the named folders (and the root files), and checks only their paths for stale files.
Optionally tag the result so a consumer can pin it with `--revision TAG`.

The token comes from `HF_TOKEN` or the cached `hf auth login` only. There is no token argument.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO_ROOT / "metadata"))
import building_meta_pack as bp  # noqa: E402
import usd_manifest as um  # noqa: E402

CARD_DIR = HERE / "dataset_card"
DEFAULT_STAGE = REPO_ROOT / "out" / "hf_staging" / "valdrada-nyc"
ROOT_FILES = ("README.md", "CITATION.cff", "LICENSES")
_MARK = re.compile(r"@@([a-z-]+)\.(files|size|bytes)@@")


@dataclass(frozen=True)
class Part:
    folder: str                      # the folder in the dataset
    src: str                         # default local source, relative to the code repository
    option: str                      # the command-line option that overrides it
    listed_readme: bool = True       # is the folder README.md one of the manifest's files


PARTS = (
    Part("usd-block", um.SETS["block"].folder, "--block"),
    Part("usd-city", um.SETS["full"].folder, "--city"),
    Part("building-meta", "data/data/buildings_meta", "--meta"),
    Part("core-data", "data", "--data", listed_readme=False),
)
USD_SETS = {s.prefix: s for s in um.SETS.values()}


def link_tree(src_root: Path, dst: Path, rels: list[str]) -> None:
    """Make `dst` hold exactly the files `rels` of `src_root`, as hard links; links that are already right stay."""
    want = set(rels)
    dst.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(dst, topdown=False):
        here = Path(dirpath)
        for name in filenames:
            if (here / name).relative_to(dst).as_posix() not in want:
                (here / name).unlink()
        if here != dst and not any(here.iterdir()):
            here.rmdir()
    for rel in rels:
        s, d = src_root / rel, dst / rel
        if d.exists():
            if os.path.samestat(s.stat(), d.stat()):
                continue
            d.unlink()
        d.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(s, d)
        except OSError as e:
            raise SystemExit(f"error: cannot hard-link {s} to {d}: {e}. The staging tree must be on the file system "
                             f"of the sources: use --stage with a folder there") from e


def card(name: str, stats: dict[str, tuple[int, int]] | None = None) -> bytes:
    """`export/dataset_card/<name>.md`, its `@@<folder>.files|size|bytes@@` markers replaced from `stats`."""
    text = (CARD_DIR / name).read_text(encoding="utf-8")

    def fill(m: re.Match) -> str:
        files, size = stats[m.group(1)]
        return {"files": f"{files:,}", "size": um.human(size), "bytes": f"{size:,}"}[m.group(2)]

    if stats is None:
        if _MARK.search(text):
            raise SystemExit(f"error: {name} has size markers but no manifest numbers to fill them from")
        return text.encode("utf-8")
    return _MARK.sub(fill, text).encode("utf-8")


def core_files(data: Path) -> list[str]:
    """`tiles/...`, `models/...`, `textures/...`: every regular file of the three folders, relative to `data/`."""
    out: list[str] = []
    for folder in um.CORE_FOLDERS:
        if not (data / folder).is_dir():
            raise SystemExit(f"error: {data / folder} does not exist; fetch the core's data first (./fetch core)")
        out += [f"{folder}/{rel}" for rel, _ in um.list_files(data / folder)]
    return out


def stage_part(part: Part, src: Path, stage: Path) -> dict:
    """Build `stage/<folder>/` from `src`, with its README and MANIFEST.json; returns the manifest."""
    dst = stage / part.folder
    readme = (CARD_DIR / f"{part.folder}.md").read_bytes()
    t0 = time.time()
    if part.folder in USD_SETS:
        spec = USD_SETS[part.folder]
        if not (src / spec.entry).is_file():
            raise SystemExit(f"error: {src}/{spec.entry} does not exist; build the export first (docs: how-to/export-usd)")
        link_tree(src, dst, [rel for rel, _ in um.list_files(src, spec.exclude) if rel != "README.md"])
        (dst / "README.md").unlink(missing_ok=True)       # the source's own README is an older card; never write through a link
        (dst / "README.md").write_bytes(readme)
        manifest = um.build_manifest(dst, REPO_ROOT, exclude=spec.exclude, kind=part.folder)
    elif part.folder == um.META_PREFIX:
        if not (src / bp.INDEX).is_file():
            raise SystemExit(f"error: {src / bp.INDEX} does not exist; fetch or build the building records first "
                             f"(./fetch buildings)")
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "README.md").write_bytes(readme)
        manifest = bp.pack(src, dst)                      # archives, index.json and MANIFEST.json; README.md is listed
    else:
        link_tree(src, dst, core_files(src))
        (dst / "README.md").write_bytes(readme)
        manifest = um.build_manifest(dst, REPO_ROOT, exclude=("README.md",), kind=part.folder)
    if part.folder != um.META_PREFIX:
        um.write_manifest(dst, manifest)
    print(f"  {part.folder:<14}{manifest['file_count']:>7,} files {um.human(manifest['total_bytes']):>9}  "
          f"{manifest['total_bytes']:>15,} bytes  <- {src}  ({time.time() - t0:.0f} s)", flush=True)
    return manifest


def stage_root(stage: Path, stats: dict[str, tuple[int, int]], licenses: Path) -> None:
    (stage / "README.md").write_bytes(card("README.md", stats))
    shutil.copyfile(REPO_ROOT / "CITATION.cff", stage / "CITATION.cff")
    if not licenses.is_dir():
        raise SystemExit(f"error: {licenses} does not exist (the LICENSES folder of the block export)")
    lic = stage / "LICENSES"
    shutil.rmtree(lic, ignore_errors=True)
    lic.mkdir()
    for p in sorted(licenses.iterdir()):
        if p.is_file():
            shutil.copyfile(p, lic / p.name)


def write_zip(stage: Path, manifest: dict, dest: Path) -> None:
    """The published files of `usd-block/` plus its MANIFEST.json under a top folder `usd/`, so `unzip -d out/` gives `out/usd/`."""
    tmp = dest.with_name(dest.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for rel in [f["path"] for f in manifest["files"]] + [um.MANIFEST_NAME]:
            z.write(stage / "usd-block" / rel, "usd/" + rel)
    tmp.replace(dest)


def published(stage: Path, folders: list[str], manifests: dict[str, dict]) -> set[str]:
    """Every repo path the staging tree is made of, for the stale-file sweep."""
    keep = {".gitattributes", "README.md", "CITATION.cff"} | {f"LICENSES/{p.name}" for p in (stage / "LICENSES").iterdir()}
    for folder in folders:
        keep |= {f"{folder}/{f['path']}" for f in manifests[folder]["files"]}
        keep |= {f"{folder}/{um.MANIFEST_NAME}", f"{folder}/README.md"}
    return keep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=um.REPO, help=f"dataset repo id (default {um.REPO})")
    ap.add_argument("--stage", type=Path, default=DEFAULT_STAGE, help="staging tree (default out/hf_staging/valdrada-nyc)")
    ap.add_argument("--only", help=f"comma-separated folders to stage and upload ({', '.join(p.folder for p in PARTS)}); default all")
    for part in PARTS:
        ap.add_argument(part.option, type=Path, metavar="DIR", help=f"source of {part.folder}/ (default {part.src})")
    ap.add_argument("--licenses", type=Path, metavar="DIR", help="source of LICENSES/ (default out/usd/LICENSES)")
    ap.add_argument("--tag", help="tag the uploaded revision with this name (consumers pin it with --revision)")
    ap.add_argument("--dry-run", action="store_true", help="build the staging tree and print the plan; no network")
    ap.add_argument("--zip", type=Path, metavar="PATH", help="stage usd-block/ and write the zip of the same files; no network")
    args = ap.parse_args(argv)

    chosen = ["usd-block"] if args.zip else [s.strip().rstrip("/") for s in (args.only or "").split(",") if s.strip()]
    unknown = sorted(set(chosen) - {p.folder for p in PARTS})
    if unknown:
        print(f"error: unknown folder(s) {', '.join(unknown)}; choose from {', '.join(p.folder for p in PARTS)}", file=sys.stderr)
        return 2
    parts = [p for p in PARTS if not chosen or p.folder in chosen]
    stage = args.stage.resolve()
    licenses = (args.licenses or REPO_ROOT / "out/usd/LICENSES").resolve()

    print(f"staging {stage} (hard links; hashing every file, this takes a few minutes):", flush=True)
    manifests: dict[str, dict] = {}
    for part in parts:
        src = (getattr(args, part.option.lstrip("-")) or REPO_ROOT / part.src).resolve()
        manifests[part.folder] = stage_part(part, src, stage)
    stats = {f: (m["file_count"], m["total_bytes"]) for f, m in manifests.items()}
    if len(parts) == len(PARTS):
        stage_root(stage, stats, licenses)
    elif not args.zip and not (stage / "README.md").is_file():   # the card's table needs all four folders' numbers
        print("error: --only needs a complete staging tree first (run without --only once)", file=sys.stderr)
        return 2
    n, size = sum(s[0] for s in stats.values()), sum(s[1] for s in stats.values())
    print(f"  {'total':<14}{n:>7,} files {um.human(size):>9}  {size:>15,} bytes")

    if args.zip:
        write_zip(stage, manifests["usd-block"], args.zip)
        print(f"wrote {args.zip} ({um.human(args.zip.stat().st_size)}): upload it to the Drive folder")
        return 0
    folders = [p.folder for p in parts]
    if args.dry_run:
        print(f"dry run: would create (if missing) the public dataset repo {args.repo}, upload_large_folder({stage}) "
              f"for {', '.join(folders)} and the root files, then delete repo files the manifests do not list"
              + (f" and tag it {args.tag!r}" if args.tag else ""))
        return 0

    try:
        from huggingface_hub import HfApi
    except ImportError:
        HfApi = None
    if HfApi is None or not hasattr(HfApi, "upload_large_folder"):      # huggingface_hub 2.x dropped it
        print("error: needs huggingface_hub 1.x (HfApi.upload_large_folder). Run:\n"
              '  uv run --with "huggingface_hub>=1,<2" python export/push_dataset.py\n'
              'or: pip install "huggingface_hub>=1,<2"', file=sys.stderr)
        return 2

    api = HfApi()      # token: HF_TOKEN or the cached login, never an argument
    api.create_repo(args.repo, repo_type="dataset", private=False, exist_ok=True)
    print(f"uploading to dataset {args.repo} (resumable; re-run after an interruption) ...", flush=True)
    allow = [f"{f}/*" for f in folders] + list(ROOT_FILES) + ["LICENSES/*"] if chosen else None
    api.upload_large_folder(repo_id=args.repo, repo_type="dataset", folder_path=str(stage),
                            allow_patterns=allow, ignore_patterns=[".cache/*"])
    keep = published(stage, folders, manifests)
    scope = tuple(f"{f}/" for f in folders) if chosen else None
    stale = sorted(p for p in set(api.list_repo_files(args.repo, repo_type="dataset")) - keep
                   if scope is None or p.startswith(scope))
    for i in range(0, len(stale), 100):
        api.delete_files(args.repo, stale[i:i + 100], repo_type="dataset",
                         commit_message="Remove files the manifests do not list")
    if stale:
        print(f"deleted {len(stale)} repo files that are not in the manifests")
    if args.tag:
        api.create_tag(args.repo, tag=args.tag, repo_type="dataset")
        print(f"tagged {args.tag}")
    print(f"done: https://huggingface.co/datasets/{args.repo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
