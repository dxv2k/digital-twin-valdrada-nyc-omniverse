#!/usr/bin/env python3
"""Download the prebuilt USD export from the public Hugging Face dataset repo into `out/usd/` and verify it.

    uv run --with huggingface_hub python tools/usd/fetch_usd.py     # no account or token needed
    python3 tools/usd/fetch_usd.py --only city,far,vehicles --revision v1
    python3 tools/usd/fetch_usd.py --check [--deep]     # verify an existing folder, no download

Anonymous download works. A token is optional (it only raises rate limits): it is read from `HF_TOKEN` or the cached
`hf auth login` only; there is deliberately no token argument. The download is
resumable (re-run the same command after an interruption). Verification compares the folder with the repo's
`MANIFEST.json`: `scene.usda` present, every listed file present with its size (`--deep` also checks sha256), and the file
count and total bytes. With `--only`, the top-level files and the named folders are fetched and checked. `--check` also
verifies the zip from the Google Drive folder after `unzip valdrada-nyc-usd-public.zip -d out/`: same files, same manifest.

Uses `huggingface_hub.snapshot_download`; falls back to the `hf` command if the module is not importable.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import usd_manifest as um  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPO = "visionq-anon-2026/valdrada-nyc-usd"
DEFAULT_DEST = REPO_ROOT / "out" / "usd"
INSTALL_HINT = ("install the client: `uv run --with huggingface_hub python tools/usd/fetch_usd.py ...` "
                "or `pip install huggingface_hub` (which also provides the `hf` command)")
AUTH_HINT = "check the repo id, --revision and your network; the repo is public and needs no login (a token is optional)"


def hub_download(repo: str, revision: str | None, dest: Path, include: list[str] | None) -> None:
    """Fetch `include` patterns (everything when None) into `dest`, resuming a partial download."""
    dest.mkdir(parents=True, exist_ok=True)
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        hf = shutil.which("hf")
        if not hf:
            raise SystemExit(f"error: neither the huggingface_hub module nor the `hf` command is available; {INSTALL_HINT}")
        cmd = [hf, "download", repo, "--repo-type", "dataset", "--local-dir", str(dest)]
        if revision:
            cmd += ["--revision", revision]
        for pat in include or []:
            cmd += ["--include", pat]
        if subprocess.run(cmd).returncode != 0:
            raise SystemExit(f"error: `hf download` failed; {AUTH_HINT}")
        return
    try:
        snapshot_download(repo_id=repo, repo_type="dataset", revision=revision, local_dir=str(dest),
                          allow_patterns=include)
    except Exception as e:      # not-found and HTTP errors are shown with the hint; anything else is shown as is
        name = type(e).__name__
        if name in ("RepositoryNotFoundError", "GatedRepoError", "RevisionNotFoundError", "HfHubHTTPError"):
            raise SystemExit(f"error: {name}: {e}\n{AUTH_HINT}")
        raise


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


def verify_folder(dest: Path, only: list[str], deep: bool) -> int:
    try:
        manifest = um.load_manifest(dest)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    unknown = sorted(set(only) - set(um.folders(manifest)))
    if unknown:
        print(f"error: unknown folder(s) {', '.join(unknown)}; the manifest has: {', '.join(um.folders(manifest))}",
              file=sys.stderr)
        return 2
    result = um.verify(dest, um.select(manifest, only), deep=deep)
    scene = (dest / "scene.usda").is_file()
    if not scene:
        print("  missing: scene.usda (the entry stage)")
    ok = report(result, str(dest), deep) and scene
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=DEFAULT_REPO, help=f"dataset repo id (default {DEFAULT_REPO})")
    ap.add_argument("--revision", help="branch, tag or commit to fetch (default main)")
    ap.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="target folder (default out/usd)")
    ap.add_argument("--only", help="comma-separated top-level folders to fetch, e.g. city,far,vehicles "
                                   "(top-level files such as scene.usda are always fetched)")
    ap.add_argument("--check", action="store_true", help="verify an existing folder against its MANIFEST.json; no download")
    ap.add_argument("--deep", action="store_true", help="also verify sha256 of every file (reads all bytes)")
    args = ap.parse_args(argv)
    dest = args.dest.resolve()
    only = [s.strip().rstrip("/") for s in (args.only or "").split(",") if s.strip()]

    if args.check:
        return verify_folder(dest, only, args.deep)

    print(f"fetching MANIFEST.json from {args.repo}" + (f"@{args.revision}" if args.revision else ""), flush=True)
    hub_download(args.repo, args.revision, dest, [um.MANIFEST_NAME])
    try:
        manifest = um.load_manifest(dest)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    unknown = sorted(set(only) - set(um.folders(manifest)))
    if unknown:
        print(f"error: unknown folder(s) {', '.join(unknown)}; the repo has: {', '.join(um.folders(manifest))}",
              file=sys.stderr)
        return 2
    entries = um.select(manifest, only)
    include = None
    if only:
        include = [e["path"] for e in entries if "/" not in e["path"]] + [f"{d}/*" for d in only]
    total = sum(e["size"] for e in entries)
    print(f"downloading {len(entries)} files, {um.human(total)} into {dest} (resumable) ...", flush=True)
    hub_download(args.repo, args.revision, dest, include)
    return verify_folder(dest, only, args.deep)


if __name__ == "__main__":
    sys.exit(main())
