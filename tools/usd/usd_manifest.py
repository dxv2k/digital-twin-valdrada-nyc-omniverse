#!/usr/bin/env python3
"""MANIFEST.json for the USD export: build it (push_usd.py) and verify a folder against it (fetch_usd.py).

Standard library only, so both tools and the host test run without huggingface_hub or usd-core.

There are two named export sets (`SETS`): `block` (`out/usd`, the 24-tile Harlem block) and `full` (`out/usd_full`, the
whole city). The manifest of a set lists every file of the published export: everything under the export folder except
the top-level `.cache/` (the Hugging Face client keeps its resume state there), `MANIFEST.json` itself, the set's own
junk patterns (`ExportSet.exclude`: logs, progress files, lock files) and the CARLA pedestrian bank
(`NOT_REDISTRIBUTED`), which carries Epic Games' MetaHuman terms and is never published. Each entry is a relative POSIX
path, a size in bytes and a sha256. It also records the commit of the code repository that produced the export, the date
and the tool versions.

For the `full` set, `district_entries` resolves the files ONE district stage needs: it follows the `@path@` references of
the text layers (`.usda`) from the stage through the tile stages down to the binary leaves, and adds the shared
texture/model folders the binary layers use (their paths cannot be read without usd-core), the licences and the
district index.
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
import posixpath
import re
from dataclasses import dataclass
from typing import Callable, Iterable

MANIFEST_NAME = "MANIFEST.json"
FORMAT = 1
EXCLUDED_TOP = (".cache",)        # top-level folders that are never part of the export
# Present in a locally built export, never published (Hugging Face, the zip): the CARLA walkers and their clips/textures.
NOT_REDISTRIBUTED = ("models/peds/BP_*", "models/peds/anim/BP_*", "models/peds/textures/peds24/*")
CHUNK = 1 << 20


@dataclass(frozen=True)
class ExportSet:
    name: str
    folder: str                    # default source/destination, relative to the code repository
    repo: str                      # Hugging Face dataset repo
    entry: str                     # the stage that must exist in a complete export
    exclude: tuple[str, ...] = ()  # fnmatch patterns on the relative path, never published


SETS: dict[str, ExportSet] = {
    "block": ExportSet("block", "out/usd", "visionq-anon-2026/valdrada-nyc-usd", "scene.usda"),
    "full": ExportSet("full", "out/usd_full", "visionq-anon-2026/valdrada-nyc-usd-full", "scene_full.usda",
                      ("*.log", "*.tmp", "*.lock", "progress*.jsonl", "export.pid")),
}
DEFAULT_SET = "block"
# What a district stage needs besides the layers it references (binary layers cannot be parsed for their texture paths).
DISTRICT_FILES = ("districts.json", "far_cells.json", "README.md")
DISTRICT_SUPPORT = ("textures", "far/textures", "trees/models", "trees/textures", "furn/models", "furn/textures", "LICENSES")
DISTRICT_NIGHT_SUPPORT = ("night/tex",)
_REF = re.compile(r"@([^@\n]+)@")


def is_excluded(rel: str, exclude: Iterable[str] = ()) -> bool:
    return (rel == MANIFEST_NAME or rel.split("/", 1)[0] in EXCLUDED_TOP
            or any(fnmatch.fnmatchcase(rel, pat) for pat in (*NOT_REDISTRIBUTED, *exclude)))


def list_files(root: Path, exclude: Iterable[str] = ()) -> list[tuple[str, int]]:
    """(relative path, size) of every regular file under `root`, sorted, minus the excluded ones."""
    out: list[tuple[str, int]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath).relative_to(root).as_posix()
        if here == ".":
            dirnames[:] = [d for d in dirnames if d not in EXCLUDED_TOP]
        for name in filenames:
            p = Path(dirpath) / name
            rel = p.relative_to(root).as_posix()
            if is_excluded(rel, exclude) or not p.is_file():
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


def build_manifest(root: Path, repo: Path | None = None, *, progress=None, exclude: Iterable[str] = ()) -> dict:
    """Hash every file of the export under `root` and return the manifest dict."""
    files = []
    for i, (rel, size) in enumerate(list_files(root, exclude), 1):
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


def verify(root: Path, entries: list[dict], *, deep: bool = False, exclude: Iterable[str] = ()) -> dict:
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
    extra = [rel for rel, _ in list_files(root, exclude)
             if rel not in listed and ("/" not in rel or rel.split("/", 1)[0] in tops)]
    return {"missing": missing, "bad_size": bad_size, "bad_hash": bad_hash, "extra": extra,
            "ok_count": ok_count, "ok_bytes": ok_bytes,
            "want_count": len(entries), "want_bytes": sum(e["size"] for e in entries)}


def passed(result: dict) -> bool:
    return not (result["missing"] or result["bad_size"] or result["bad_hash"])


def resolve_districts(doc: dict, names: Iterable[str]) -> list[dict]:
    """The `districts.json` records for `names` (`manhattan_010`, also written `districts/manhattan_010[.usda]`)."""
    by_name = {d["name"]: d for d in doc["districts"]}
    out, unknown = [], []
    for raw in names:
        n = raw.strip().removeprefix("districts/").removesuffix(".usda")
        if n in by_name:
            out.append(by_name[n])
        else:
            unknown.append(raw)
    if unknown:
        raise KeyError(f"unknown district(s) {', '.join(unknown)}; there are {len(by_name)}, e.g. {', '.join(list(by_name)[:4])} "
                       f"(list them with --list-districts)")
    return out


def district_entries(manifest: dict, doc: dict, names: Iterable[str], *, night: bool = False, root: Path,
                     fetch: Callable[[list[str]], None] | None = None) -> list[dict]:
    """Manifest entries that the stage(s) of the named districts need, in manifest order.

    Starting from the stage (`stageNight` with `night`), every `.usda` layer found in `manifest` is read from `root` (after
    `fetch(paths)` has brought it there, when `fetch` is given) and its `@path@` references are followed, relative to
    the referencing layer; references outside the manifest (the unpublished CARLA walkers, URLs) are ignored. Binary
    layers are leaves. On top come `DISTRICT_FILES`, the shared folders in `DISTRICT_SUPPORT` and, for night, the ones in
    `DISTRICT_NIGHT_SUPPORT`."""
    known = {f["path"] for f in manifest["files"]}
    seeds = [d["stageNight" if night else "stage"] for d in resolve_districts(doc, names)]
    seen: set[str] = set()
    queue = list(seeds)
    while queue:
        batch = [p for p in dict.fromkeys(queue) if p in known and p not in seen]
        seen.update(batch)
        queue = []
        layers = [p for p in batch if p.endswith(".usda")]
        if fetch and layers:
            fetch(layers)
        for p in layers:
            f = root / p
            if not f.is_file():
                continue                                  # reported missing by the caller's verification
            base = posixpath.dirname(p)
            for ref in _REF.findall(f.read_text(encoding="utf-8", errors="replace")):
                queue.append(posixpath.normpath(posixpath.join(base, ref)))
    support = DISTRICT_SUPPORT + (DISTRICT_NIGHT_SUPPORT if night else ())
    return [f for f in manifest["files"]
            if f["path"] in seen or f["path"] in DISTRICT_FILES
            or any(f["path"].startswith(s + "/") for s in support)]


def human(n: int) -> str:
    x = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if x < 1000 or unit == "GB":
            return f"{x:.0f} {unit}" if unit == "B" else f"{x:.1f} {unit}"
        x /= 1000
    return f"{n} B"


if __name__ == "__main__":
    sys.exit("library module: run push_usd.py or fetch_usd.py")
