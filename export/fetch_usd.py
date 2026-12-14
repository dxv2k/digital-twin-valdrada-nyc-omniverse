#!/usr/bin/env python3
"""Download a prebuilt USD export from the public Hugging Face dataset `visionq-anon-2026/valdrada-nyc` and verify it.

    ./fetch scene                                    # the Harlem block into out/usd/, 1.49 GB (this script, --set block)
    ./fetch city --district manhattan_010 [--night]  # one district of the whole city into out/usd_full/
    ./fetch city                                     # the whole city, 10.1 GB
    uv run --with huggingface_hub python export/fetch_usd.py --check [--deep]    # verify an existing folder, no download

Two named sets, two folders of the dataset: `block` (`usd-block/` to `out/usd/`, entry stage `scene.usda`) and `full`
(`usd-city/` to `out/usd_full/`, the whole city, entry `scene_full.usda`). Anonymous download works. A token is optional (it
only raises rate limits): it is read from `HF_TOKEN` or the cached `hf auth login` only; there is deliberately no token
argument. The download is resumable (re-run the same command after an interruption). Verification compares the folder with
the folder's `MANIFEST.json`: the entry stage present, every listed file present with its size (`--deep` also checks
sha256), and the file count and total bytes. `--only city,far,vehicles` fetches and checks the top-level files and the
named folders. `--check` also verifies the zip from the Google Drive folder after
`unzip valdrada-nyc-usd-public.zip -d out/`: same files, same manifest.

`--district NAME[,NAME]` (full set) fetches only what those district stages need: the stage, its tile stages, the tile and
far layers they reference, the shared texture/model folders, the licences and the district index. `--night` takes the
night stage instead. `--check --district NAME` verifies that subset offline. `--list-districts` prints the 149 districts.

Uses `huggingface_hub`; falls back to the `hf` command if the module is not importable.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import usd_manifest as um  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL_HINT = ("install the client: run `./fetch ...` (it uses `uv run --with huggingface_hub`) "
                "or `pip install huggingface_hub` (which also provides the `hf` command)")
AUTH_HINT = "check the repo id, --revision and your network; the repo is public and needs no login (a token is optional)"
HF_BATCH = 200          # files per `hf download` call in the fallback path
HF_THREADS = 8


def _fail(e: Exception) -> None:
    """Re-raise `e` as a one-line error when it is a hub lookup/HTTP failure; anything else is shown as is."""
    name = type(e).__name__
    if name in ("RepositoryNotFoundError", "GatedRepoError", "RevisionNotFoundError", "EntryNotFoundError",
                "HfHubHTTPError", "HTTPError"):
        raise SystemExit(f"error: {name}: {e}\n{AUTH_HINT}")
    raise e


def _hf_cli() -> str:
    hf = shutil.which("hf")
    if not hf:
        raise SystemExit(f"error: neither the huggingface_hub module nor the `hf` command is available; {INSTALL_HINT}")
    return hf


def hub_download_files(repo: str, revision: str | None, dest: Path, paths: list[str], sizes: dict[str, int],
                       prefix: str = "") -> None:
    """Fetch the files `paths` of the repo folder `prefix` into `dest`, at the same relative paths; files already there with
    the manifest size are skipped.

    The Hub client keeps the repo path under its local dir (`<local>/<prefix>/<path>`) and its resume state in
    `<local>/.cache`. `<local>` is `dest/.cache/hub-dl`, so a part-downloaded file resumes on the next run, and a finished
    one is moved (same file system, atomic) to `dest/<path>`."""
    todo = [p for p in paths if not ((dest / p).is_file() and (dest / p).stat().st_size == sizes.get(p, -1))]
    if not todo:
        return
    local = dest / ".cache" / "hub-dl"
    local.mkdir(parents=True, exist_ok=True)
    remote = lambda p: f"{prefix}/{p}" if prefix else p           # noqa: E731

    def place(p: str) -> None:
        target = dest / p
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(local / remote(p), target)

    try:
        from huggingface_hub import hf_hub_download
    except ImportError:
        hf = _hf_cli()
        for i in range(0, len(todo), HF_BATCH):
            batch = todo[i:i + HF_BATCH]
            cmd = [hf, "download", repo, *map(remote, batch), "--repo-type", "dataset", "--local-dir", str(local)]
            if revision:
                cmd += ["--revision", revision]
            if subprocess.run(cmd).returncode != 0:
                raise SystemExit(f"error: `hf download` failed; {AUTH_HINT}")
            for p in batch:
                place(p)
        return

    def one(p: str) -> None:
        hf_hub_download(repo_id=repo, filename=remote(p), repo_type="dataset", revision=revision, local_dir=str(local))
        place(p)

    try:
        with ThreadPoolExecutor(HF_THREADS) as pool:
            for n, _ in enumerate(pool.map(one, todo), 1):
                if n % 500 == 0:
                    print(f"  {n}/{len(todo)} files", flush=True)
    except Exception as e:
        _fail(e)


def report(result: dict, label: str, deep: bool) -> bool:
    ok = um.passed(result)
    for key, what in (("missing", "missing"), ("bad_size", "wrong size"), ("bad_hash", "wrong sha256")):
        for p in result[key][:10]:
            print(f"  {what}: {p}")
        if len(result[key]) > 10:
            print(f"  ... and {len(result[key]) - 10} more {what}")
    if result["extra"]:
        print(f"  note: {len(result['extra'])} file(s) on disk are not in the manifest (e.g. {result['extra'][0]}); ignored")
    print(f"{label}: {result['ok_count']}/{result['want_count']} files, "
          f"{result['ok_bytes']:,}/{result['want_bytes']:,} bytes"
          f"{' (sha256 checked)' if deep else ' (sizes checked)'}: {'OK' if ok else 'FAILED'}")
    return ok


def verify_entries(dest: Path, entries: list[dict], deep: bool, spec: um.ExportSet, entry: str | None,
                   subset: bool = False) -> int:
    """Check `entries` under `dest`; `entry` (the stage a complete export must have) is checked too when given. A `subset`
    (one district) does not report the rest of the folder as extra files."""
    result = um.verify(dest, entries, deep=deep, exclude=spec.exclude)
    if subset:
        result["extra"] = []
    present = entry is None or (dest / entry).is_file()
    if not present:
        print(f"  missing: {entry} (the entry stage)")
    ok = report(result, str(dest), deep) and present
    return 0 if ok else 1


def load_manifest_or_report(dest: Path, kind: str | None = None) -> dict | None:
    try:
        return um.load_manifest(dest, kind)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return None


def load_districts(dest: Path) -> dict:
    path = dest / "districts.json"
    if not path.is_file():
        raise FileNotFoundError(f"{path} does not exist (districts exist in the full set only: --set full)")
    return json.loads(path.read_text(encoding="utf-8"))


def list_districts(doc: dict) -> None:
    print(f"{'district':<18}{'tiles':>6}{'buildings':>10}  area")
    for d in doc["districts"]:
        print(f"{d['name']:<18}{d['tileCount']:>6}{d['buildings']:>10}  {d.get('area') or d['borough']}")


def verify_folder(dest: Path, only: list[str], deep: bool, spec: um.ExportSet) -> int:
    manifest = load_manifest_or_report(dest, spec.prefix)
    if manifest is None:
        return 2
    unknown = sorted(set(only) - set(um.folders(manifest)))
    if unknown:
        print(f"error: unknown folder(s) {', '.join(unknown)}; the manifest has: {', '.join(um.folders(manifest))}",
              file=sys.stderr)
        return 2
    return verify_entries(dest, um.select(manifest, only), deep, spec, spec.entry)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", dest="set_name", choices=sorted(um.SETS), default=um.DEFAULT_SET,
                    help="export set: block (usd-block/ to out/usd, default) or full (usd-city/ to out/usd_full, the whole city)")
    ap.add_argument("--repo", default=um.REPO, help=f"dataset repo id (default {um.REPO})")
    ap.add_argument("--revision", help="branch, tag or commit to fetch (default main)")
    ap.add_argument("--dest", type=Path, help="target folder (default: the set's folder under the repository)")
    ap.add_argument("--only", help="comma-separated top-level folders to fetch, e.g. city,far,vehicles "
                                   "(top-level files such as the entry stage are always fetched)")
    ap.add_argument("--district", help="full set: comma-separated district names (see --list-districts); fetch only the "
                                       "files their stages need")
    ap.add_argument("--night", action="store_true", help="with --district: the night stage and its night layers")
    ap.add_argument("--list-districts", action="store_true", help="full set: print the districts and exit")
    ap.add_argument("--check", action="store_true", help="verify an existing folder against its MANIFEST.json; no download")
    ap.add_argument("--deep", action="store_true", help="also verify sha256 of every file (reads all bytes)")
    args = ap.parse_args(argv)
    spec = um.SETS[args.set_name]
    repo = args.repo
    dest = (args.dest or REPO_ROOT / spec.folder).resolve()
    only = [s.strip().rstrip("/") for s in (args.only or "").split(",") if s.strip()]
    names = [s.strip() for s in (args.district or "").split(",") if s.strip()]
    if (names or args.list_districts) and spec.name != "full":
        print("error: --district and --list-districts need --set full", file=sys.stderr)
        return 2
    if names and only:
        print("error: use --district or --only, not both", file=sys.stderr)
        return 2
    if args.night and not names:
        print("error: --night goes with --district", file=sys.stderr)
        return 2

    if args.check:
        if args.list_districts:
            print("error: --list-districts does not combine with --check", file=sys.stderr)
            return 2
        if not names:
            return verify_folder(dest, only, args.deep, spec)
        manifest = load_manifest_or_report(dest, spec.prefix)
        if manifest is None:
            return 2
        try:
            entries = um.district_entries(manifest, load_districts(dest), names, night=args.night, root=dest)
        except (OSError, ValueError, KeyError) as e:
            print(f"error: {e.args[0] if isinstance(e, KeyError) else e}", file=sys.stderr)
            return 2
        return verify_entries(dest, entries, args.deep, spec, None, subset=True)

    sizes: dict[str, int] = {}

    def fetch(paths: list[str]) -> None:
        hub_download_files(repo, args.revision, dest, paths, sizes, spec.prefix)

    print(f"fetching {spec.prefix}/MANIFEST.json from {repo}" + (f"@{args.revision}" if args.revision else ""), flush=True)
    fetch([um.MANIFEST_NAME])
    manifest = load_manifest_or_report(dest, spec.prefix)
    if manifest is None:
        return 2
    sizes.update({e["path"]: e["size"] for e in manifest["files"]})

    if names or args.list_districts:
        if "districts.json" not in sizes:
            print(f"error: {repo}/{spec.prefix} has no districts.json; it is not the whole-city set", file=sys.stderr)
            return 2
        fetch(["districts.json"])
        doc = load_districts(dest)
        if args.list_districts:
            list_districts(doc)
            return 0
        try:
            entries = um.district_entries(manifest, doc, names, night=args.night, root=dest, fetch=fetch)
        except KeyError as e:
            print(f"error: {e.args[0]}", file=sys.stderr)
            return 2
        print(f"downloading {len(entries)} files, {um.human(sum(e['size'] for e in entries))} for "
              f"{', '.join(names)}{' (night)' if args.night else ''} into {dest} (resumable) ...", flush=True)
        fetch([e["path"] for e in entries])
        return verify_entries(dest, entries, args.deep, spec, None, subset=True)

    unknown = sorted(set(only) - set(um.folders(manifest)))
    if unknown:
        print(f"error: unknown folder(s) {', '.join(unknown)}; the repo has: {', '.join(um.folders(manifest))}",
              file=sys.stderr)
        return 2
    entries = um.select(manifest, only)
    total = sum(e["size"] for e in entries)
    print(f"downloading {len(entries)} files, {um.human(total)} into {dest} (resumable) ...", flush=True)
    fetch([e["path"] for e in entries])
    return verify_entries(dest, entries, args.deep, spec, spec.entry)


if __name__ == "__main__":
    sys.exit(main())
