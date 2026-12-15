# The core's laid-tile cache for a release (core/world/sim_tile.py TILE CACHE): every compiled tile holding a cell
# in config/far/lift_cells.json laid on the measured ground with highways, written to <out>/<key>.v8z in parallel.
#
#   TERRAIN_P1=1 HHP_P2=1 TERRAIN_P1_CELLS=config/far/lift_cells.json python core/tile_cache.py <out> [--jobs 24] [--tiles a,b]

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
import math
import os
from pathlib import Path
import sys
import time

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


def _arg(argv: list[str], k: str, default: str | None = None) -> str | None:
    flag = "--" + k
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


def _worker(args: tuple[str, str, str, str]) -> tuple[str, bool, str | None]:
    key, td_str, rel_file, out_dir = args
    try:
        from core.world.sim_tile import sim_tile
        raw = (Path(td_str) / rel_file).read_bytes()
        sim_tile(key, raw)
        ok = (Path(out_dir) / f"{key}.v8z").exists()
        return (key, ok, None)
    except Exception as e:
        return (key, False, str(e))


def main(argv: list[str]) -> int:
    if len(argv) < 1:
        print("usage: tile_cache.py <out> [--jobs N] [--tiles a,b]", file=sys.stderr)
        return 2

    out = Path(argv[0]).resolve()
    td = Path(os.environ.get("VALDRADA_TILES") or (_REPO / "data" / "tiles"))
    man = json.loads((td / "manifest.json").read_text(encoding="utf-8"))

    if not os.environ.get("TERRAIN_P1") or not os.environ.get("TERRAIN_P1_CELLS"):
        print("tile_cache: set TERRAIN_P1=1, HHP_P2=1 and TERRAIN_P1_CELLS", file=sys.stderr)
        return 2

    tiles_arg = _arg(argv, "tiles")
    if tiles_arg:
        raw_tiles = tiles_arg.split(",")
    else:
        cells = json.loads(Path(os.environ["TERRAIN_P1_CELLS"]).read_text(encoding="utf-8"))
        seen: set[str] = set()
        for k in cells:
            cx, cz = (int(v) for v in k.split("_"))
            seen.add(f"{math.floor(cx / 4)}_{math.floor(cz / 4)}")
        raw_tiles = list(seen)

    tiles = sorted(k for k in raw_tiles if k in man["tiles"])
    out.mkdir(parents=True, exist_ok=True)
    os.environ["VALDRADA_TILE_CACHE"] = str(out)
    os.environ["VALDRADA_TILE_CACHE_WRITE"] = "1"

    default_jobs = max(1, (os.cpu_count() or 4) // 4)
    jobs = max(1, min(int(_arg(argv, "jobs", str(default_jobs)) or default_jobs), max(1, len(tiles))))
    t0 = time.monotonic()
    done = 0
    failed: list[str] = []

    work = [(k, str(td), man["tiles"][k]["f"], str(out)) for k in tiles]
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for key, ok, err in pool.map(_worker, work):
            done += 1
            if err or not ok:
                failed.append(key)
            if done % 25 == 0 or done == len(tiles):
                print(f"[tile cache] {done}/{len(tiles)} in {round(time.monotonic() - t0)} s")

    v8z_bytes = sum(p.stat().st_size for p in out.iterdir() if p.name.endswith(".v8z"))
    summary = {
        "tiles": len(tiles),
        "failed": failed,
        "bytes": v8z_bytes,
        "seconds": round(time.monotonic() - t0),
        "flags": {
            "TERRAIN_P1": os.environ.get("TERRAIN_P1", ""),
            "HHP_P2": os.environ.get("HHP_P2", ""),
        },
    }
    (out / "cache.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(
        f"[tile cache] {len(tiles) - len(failed)} of {len(tiles)} tiles, "
        f"{v8z_bytes / 1e6:.0f} MB, {round(time.monotonic() - t0)} s; "
        f"failed: {','.join(failed) if failed else 'none'}"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
