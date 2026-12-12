#!/usr/bin/env python3
"""MANIFEST.json for the USD export: build it (push_usd.py) and verify a folder against it (fetch_usd.py).

Standard library only, so both tools and the host test run without huggingface_hub or usd-core.

The manifest lists every file of the published export: everything under the export folder except the top-level `.cache/`
(the Hugging Face client keeps its resume state there), `MANIFEST.json` itself and the CARLA pedestrian bank
(`NOT_REDISTRIBUTED`), which carries Epic Games' MetaHuman terms and is never published. Each entry is a relative POSIX
path, a size in bytes and a sha256. It also records the commit of the code repository that produced the export, the date
and the tool versions.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

MANIFEST_NAME = "MANIFEST.json"
FORMAT = 1
EXCLUDED_TOP = (".cache",)        # top-level folders that are never part of the export
# Present in a locally built out/usd, never published (Hugging Face, the zip): the CARLA walkers and their clips/textures.
NOT_REDISTRIBUTED = ("models/peds/BP_*", "models/peds/anim/BP_*", "models/peds/textures/peds24/*")
CHUNK = 1 << 20


def is_excluded(rel: str) -> bool:
    return (rel == MANIFEST_NAME or rel.split("/", 1)[0] in EXCLUDED_TOP
            or any(fnmatch.fnmatchcase(rel, pat) for pat in NOT_REDISTRIBUTED))


def list_files(root: Path) -> list[tuple[str, int]]:
    """(relative path, size) of every regular file under `root`, sorted, minus the excluded ones."""
    out: list[tuple[str, int]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath).relative_to(root).as_posix()
        if here == ".":
            dirnames[:] = [d for d in dirnames if d not in EXCLUDED_TOP]
        for name in filenames:
            p = Path(dirpath) / name
            rel = p.relative_to(root).as_posix()
            if is_excluded(rel) or not p.is_file():
                continue
            out.append((rel, p.stat().st_size))
    out.sort()
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
    return h.hexdigest()


def _git(repo: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def tool_versions() -> dict[str, str]:
    v = {"python": platform.python_version()}
    for mod, dist in (("huggingface_hub", "huggingface_hub"), ("pxr", "usd-core")):
        try:
            from importlib import metadata
            v[dist] = metadata.version(dist)
        except Exception:
            pass
    return v


def build_manifest(root: Path, repo: Path | None = None, *, progress=None) -> dict:
    """Hash every file of the export under `root` and return the manifest dict."""
    files = []
    for i, (rel, size) in enumerate(list_files(root), 1):
        files.append({"path": rel, "size": size, "sha256": sha256_file(root / rel)})
        if progress:
            progress(i, rel)
    manifest: dict = {
        "format": FORMAT,
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "file_count": len(files),
        "total_bytes": sum(f["size"] for f in files),
        "tools": tool_versions(),
    }
    if repo is not None:
        commit = _git(repo, "rev-parse", "HEAD")
        status = _git(repo, "status", "--porcelain", "--", "tools/usd")
        manifest["code_repo"] = {"commit": commit, "tools_usd_dirty": bool(status) if status is not None else None}
    manifest["files"] = files
    return manifest


def write_manifest(root: Path, manifest: dict) -> Path:
    path = root / MANIFEST_NAME
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_manifest(root: Path) -> dict:
    path = root / MANIFEST_NAME
    if not path.is_file():
        raise FileNotFoundError(f"{path} does not exist")
    m = json.loads(path.read_text(encoding="utf-8"))
    if m.get("format") != FORMAT or not isinstance(m.get("files"), list):
        raise ValueError(f"{path} is not a format-{FORMAT} manifest")
    return m


def folders(manifest: dict) -> list[str]:
    """Top-level folder names in the manifest (files at the top level do not count)."""
    return sorted({f["path"].split("/", 1)[0] for f in manifest["files"] if "/" in f["path"]})


def select(manifest: dict, only: Iterable[str] | None) -> list[dict]:
    """Manifest entries for the top-level files plus the folders in `only` (all entries when `only` is empty)."""
    entries = manifest["files"]
    if not only:
        return entries
    keep = set(only)
    return [f for f in entries if "/" not in f["path"] or f["path"].split("/", 1)[0] in keep]


def verify(root: Path, entries: list[dict], *, deep: bool = False) -> dict:
    """Compare `root` with manifest `entries`. Returns missing, bad_size, bad_hash (paths), extra (paths found on disk
    under the checked folders but not listed) and the count and bytes of the entries that match."""
    missing, bad_size, bad_hash = [], [], []
    ok_count = ok_bytes = 0
    for e in entries:
        p = root / e["path"]
        if not p.is_file():
            missing.append(e["path"])
        elif p.stat().st_size != e["size"]:
            bad_size.append(e["path"])
        elif deep and sha256_file(p) != e["sha256"]:
            bad_hash.append(e["path"])
        else:
            ok_count += 1
            ok_bytes += e["size"]
    listed = {e["path"] for e in entries}
    tops = {e["path"].split("/", 1)[0] for e in entries if "/" in e["path"]}
    extra = [rel for rel, _ in list_files(root)
             if rel not in listed and ("/" not in rel or rel.split("/", 1)[0] in tops)]
    return {"missing": missing, "bad_size": bad_size, "bad_hash": bad_hash, "extra": extra,
            "ok_count": ok_count, "ok_bytes": ok_bytes,
            "want_count": len(entries), "want_bytes": sum(e["size"] for e in entries)}


def passed(result: dict) -> bool:
    return not (result["missing"] or result["bad_size"] or result["bad_hash"])


def human(n: int) -> str:
    x = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if x < 1000 or unit == "GB":
            return f"{x:.0f} {unit}" if unit == "B" else f"{x:.1f} {unit}"
        x /= 1000
    return f"{n} B"


if __name__ == "__main__":
    sys.exit("library module: run push_usd.py or fetch_usd.py")
