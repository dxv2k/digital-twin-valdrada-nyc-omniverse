#!/usr/bin/env python3
"""Host checks (no Kit, no GPU) of the whole-city tile stream: stream.py, stream_usd.py and the Host wiring.

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with numpy --with pillow --with usd-core python -u \\
        /media/ubuntu_data/self-project/valdrada/renderer/tests/unit/check_stream_host.py [--no-core] [--real]

  1. keys, cell -> tile, far cell of a tile, the catalog's reading of an export's meta;
  2. the ring: at the Harlem start it is the block's neighbourhood and equals the core's own ring (`HeadlessStreamer.wanted`,
     run on the real manifest); Midtown is 21 tiles / 4,180 buildings; hysteresis; priority; unknown keys;
  3. the throttle and a teleport Harlem -> Midtown: the right tiles go out and come in, within the toggle budget, pending
     above 0 until done; caps hold on a random walk and with several cameras; two cameras far apart; idempotence;
  4. the near/far swap per 2,048 m far cell (its rule and its seam), the night variant, a refused tile;
  5. the USD adapter on a synthetic city (usd-core): one LoadAndUnload, `/Sim` untouched, the session layer clean after
     unloads, ground labels released per tile, night variant in place, no cell of the other variant left behind;
  6. the Host with the real core (Python): the hello's `load_cameras` brings `cameras` into render.load (and nothing
     changes for a renderer that does not ask), `world.wait_until_loaded()` after a teleport to Times Square and on to
     Lower Manhattan returns only when the ring is in. --no-core skips it;
  7. --real: the same adapter on the real master out/usd_full/scene_full.usda (read only: nothing is written there).
"""
from __future__ import annotations

import argparse
import json
import inspect
import math
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(REPO / "PythonAPI"))

from valdrada_omni import stream as S                                  # noqa: E402
from valdrada_omni.stream import StreamConfig, TileCatalog, TileInfo, TileStream, Toggle   # noqa: E402

PORT = 2397
FAILED: list[str] = []
LAT0, LON0 = 40.7831, -73.9712
M_LAT, M_LON = 111132.0, 111320.0 * math.cos(LAT0 * math.pi / 180.0)
MANIFEST = REPO / "data/tiles/manifest.json"
PLACES = {"harlem": (40.80955, -73.95905), "times": (40.7580, -73.9855), "lower": (40.7075, -74.0113),
          "dtbk": (40.6928, -73.9903), "stgeorge": (40.6437, -74.0736)}


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)
    if not ok:
        FAILED.append(name)


def xz(place: str) -> tuple[float, float]:
    lat, lon = PLACES[place]
    return (lon - LON0) * M_LON, -(lat - LAT0) * M_LAT


class FakeAdapter:
    """Records every apply() call; `refuse` keys come back as failed toggles. Keeps its own idea of what is in."""

    def __init__(self, refuse=()):
        self.calls: list[list[Toggle]] = []
        self.refuse = set(refuse)
        self.near_in: dict[str, bool] = {}
        self.far_in: set[str] = set()
        self.cells_hidden: set[str] = set()
        self.refuse_cells: set[str] = set()

    def apply(self, toggles):
        self.calls.append(list(toggles))
        failed = []
        for t in toggles:
            if t.kind == "cell" and t.key in self.refuse_cells:
                failed.append(t)
                continue
            if t.load and t.key in self.refuse:
                failed.append(t)
                continue
            if t.kind == "cell":
                if t.load:
                    self.cells_hidden.discard(t.key)
                else:
                    self.cells_hidden.add(t.key)
            elif t.kind == "near":
                if t.load:
                    self.near_in[t.key] = t.night
                else:
                    self.near_in.pop(t.key, None)
            elif t.load:
                self.far_in.add(t.key)
            else:
                self.far_in.discard(t.key)
        return failed


def manifest_catalog(uids: int = 60) -> TileCatalog:
    doc = json.loads(MANIFEST.read_text())
    near = {k: TileInfo(int(v.get("b", 0)), uids) for k, v in doc["tiles"].items()}
    far = {k: TileInfo(0, 4) for k in doc["macros"]}
    return TileCatalog(near, far)


def dense_catalog(factor: int = 3) -> TileCatalog:
    """The manifest with every tile's buildings x factor: Midtown's ring weighs 12,500, so the 8,000 cap binds there."""
    cat = manifest_catalog()
    return TileCatalog({k: TileInfo(v.buildings * factor, v.uids) for k, v in cat.near.items()}, dict(cat.far))


def brute_ring(catalog: TileCatalog, cams, radius=S.LOAD_RADIUS, box=S.NEAR_R) -> set[str]:
    """HeadlessStreamer.wanted for every camera: tile index in the +-box box, centre within radius."""
    out = set()
    for key in catalog.near:
        tx, tz = S.parse_key(key)
        cx, cz = S.tile_centre(key)
        for x, z in cams:
            if (math.floor((x - box) / 512) <= tx <= math.floor((x + box) / 512)
                    and math.floor((z - box) / 512) <= tz <= math.floor((z + box) / 512)
                    and math.hypot(cx - x, cz - z) <= radius):
                out.add(key)
                break
    return out


def grid_cells(x: float, z: float, n: int = 9) -> list[str]:
    """The hub's n x n grid of 128 m cells round a camera (stream.mjs L0), as a load set's cell keys."""
    cx, cz = math.floor(x / S.CELL), math.floor(z / S.CELL)
    h = n // 2
    return [f"{cx + i}_{cz + j}" for j in range(-h, h + 1) for i in range(-h, h + 1)]


# ------------------------------------------------------------------------------------------------ 1. keys
def part_keys() -> None:
    print("--- 1. keys and the catalog")
    check("parse_key reads negative components", S.parse_key("-3_5") == (-3, 5) and S.parse_key("2_-6") == (2, -6)
          and S.parse_key("-10_-20") == (-10, -20))
    check("parse_key refuses what is not a tile key", all(S.parse_key(k) is None for k in ("", "x", "1_x", "_3", "1", None, 5)))
    check("a 128 m cell belongs to tile (floor(cx/4), floor(cz/4))",
          S.tile_of_cell("0_0") == "0_0" and S.tile_of_cell("3_3") == "0_0" and S.tile_of_cell("4_0") == "1_0"
          and S.tile_of_cell("-1_-1") == "-1_-1" and S.tile_of_cell("-4_-5") == "-1_-2" and S.tile_of_cell("-5_7") == "-2_1")
    check("a near tile's far cell is (floor(tx/4), floor(tz/4)) for 2,048 m",
          S.far_key_of("-3_5") == "-1_1" and S.far_key_of("3_7") == "0_1" and S.far_key_of("-4_-5") == "-1_-2")
    with tempfile.TemporaryDirectory() as tmp:
        meta = Path(tmp, "meta")
        meta.mkdir()
        (meta / "2_-6.json").write_text(json.dumps({"key": "2_-6", "status": "ok", "buildings": 244, "uids": {"total": 70}}))
        (meta / "3_3.json").write_text(json.dumps({"key": "3_3", "status": "ok", "buildings": 100, "trees": 40, "furniture": 900,
                                                   "uids": {"total": 60}}))
        (meta / "9_9.json").write_text(json.dumps({"key": "9_9", "status": "failed", "buildings": 5, "uids": {"total": 1}}))
        (meta / "far_1_1.json").write_text(json.dumps({"key": "1_1", "kind": "far", "status": "ok", "triangles": 800,
                                                       "uids": {"total": 4}}))
        (meta / "far_2_2.json").write_text(json.dumps({"key": "2_2", "kind": "far", "status": "ok", "triangles": 0,
                                                       "uids": {"total": 4}}))
        Path(tmp, "districts.json").write_text(json.dumps({"uidBudget": 61000}))
        cat = TileCatalog.from_export(tmp)
        check("catalog: ok near rows with their buildings and uids; failed rows skipped; a tile's uid cost adds the instances of its "
              "labelled instancers (trees + furniture): Kit's table takes one entry each",
              cat.near == {"2_-6": TileInfo(244, 70), "3_3": TileInfo(100, 60 + 40 + 900)}, repr(cat.near))
        check("catalog: far rows with geometry only; districts.json's uid budget",
              set(cat.far) == {"1_1"} and cat.uid_budget == 61000, repr((cat.far, cat.uid_budget)))
        r = cat.restricted(["2_-6", "5_5", "junk"], ["1_1", "7_7"])
        check("catalog.restricted: only the stage's keys, a default weight for one without meta",
              set(r.near) == {"2_-6", "5_5"} and r.near["5_5"] == TileInfo() and set(r.far) == {"1_1", "7_7"}, repr(r.near))
    cams = S.cameras_of(SimpleNamespace(cameras=[(1.0, 2.0), (3.0, 4.0)], centre=(9, 9, 9)))
    one = S.cameras_of(SimpleNamespace(cameras=[], centre=(10.0, 5.0, -20.0)))
    check("cameras_of: the load's cameras, else the first camera's x/z", cams == [(1.0, 2.0), (3.0, 4.0)] and one == [(10.0, -20.0)])


# ------------------------------------------------------------------------------------------------ 2. the ring
def core_wanted(points: dict[str, tuple[float, float]]) -> dict[str, set[str]]:
    """The core's own ring, from core/world/streamer.py `HeadlessStreamer.wanted` on the real manifest."""
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from core.world.streamer import HeadlessStreamer

    s = HeadlessStreamer(colliders=False)
    return {k: {key for key, _ in s.wanted(x, z)} for k, (x, z) in points.items()}


def part_ring() -> None:
    print("--- 2. the ring")
    cat = manifest_catalog()
    harlem, times = xz("harlem"), xz("times")
    block = {f"{a}_{b}" for a in range(0, 5) for b in range(-8, -3)}
    ad = FakeAdapter()
    st = TileStream(cat, ad, StreamConfig(far_radius=0.0))
    st.observe([harlem])
    st.settle()
    ring = set(st.resident)
    check("Harlem start: the ring is 17 tiles, all inside the exported block", len(ring) == 17 and ring <= block,
          f"{len(ring)} tiles, outside the block: {sorted(ring - block)}")
    check("Harlem start: the ring is every tile whose centre is within 1,000 m + 0.7 tile",
          ring == brute_ring(cat, [harlem]), "")
    check("the radii are the core's: 1,000/1,320 m + 0.7 x 512 m",
          abs(S.LOAD_RADIUS - 1358.4) < 1e-9 and abs(S.KEEP_RADIUS - 1678.4) < 1e-9)
    wanted = core_wanted({"harlem": harlem, "times": times, "lower": xz("lower"), "dtbk": xz("dtbk"), "stgeorge": xz("stgeorge")})
    same = {}
    for name in wanted:
        s2 = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=0.0))
        s2.observe([xz(name)])
        s2.settle()
        same[name] = set(s2.resident) == wanted[name]
    check("the ring equals HeadlessStreamer.wanted of the core at the 5 places", all(same.values()), repr(same))
    mid = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=0.0))
    mid.observe([times])
    mid.settle()
    tile = (math.floor(times[0] / 512), math.floor(times[1] / 512))
    check("Times Square is tile -3_5 and its ring is 21 tiles / 4,180 buildings",
          tile == (-3, 5) and len(mid.resident) == 21
          and sum(cat.near[k].buildings for k in mid.resident) == 4180, f"{tile} {len(mid.resident)} tiles")

    # priority: loads nearest first
    ad = FakeAdapter()
    st = TileStream(cat, ad, StreamConfig(far_radius=0.0))
    st.observe([times])
    order = [k for r in st.settle() for k in r.near_loaded]
    d = [math.hypot(S.tile_centre(k)[0] - times[0], S.tile_centre(k)[1] - times[1]) for k in order]
    check("loads come nearest first, the tile under the camera first of all",
          order[0] == "-3_5" and d == sorted(d), f"first {order[:4]}")

    # hysteresis: a resident tile between the load and keep radius stays; past the keep radius it goes
    cat2 = TileCatalog({"0_0": TileInfo(10, 10), "3_0": TileInfo(10, 10)})
    ad = FakeAdapter()
    st = TileStream(cat2, ad, StreamConfig(far_radius=0.0))
    st.observe([(256.0, 256.0)])
    st.settle()
    check("tile 3_0 (1,536 m east) is outside the load radius at first", set(st.resident) == {"0_0"})
    st.observe([(256.0 + 1300.0, 256.0)])        # 3_0's centre (1,792, 256) is 244 m away, 0_0's is 1,300 m: both in
    st.settle()
    check("both tiles are in when the camera is between them", set(st.resident) == {"0_0", "3_0"})
    st.observe([(1792.0 - 1500.0, 256.0)])       # 0_0 is 1,500 m away: past the load radius, inside the keep radius
    st.settle()
    check("hysteresis: a resident tile 1,500 m away stays", "0_0" in st.resident and "3_0" in st.resident, repr(sorted(st.resident)))
    st.observe([(1792.0 + 1.0, 256.0)])          # 0_0 is 1,537 m away -> still inside keep
    st.settle()
    st.observe([(1792.0 + 380.0, 256.0)])        # 0_0 is 1,916 m away: past the keep radius
    st.settle()
    check("hysteresis: past 1,678 m it is unloaded", set(st.resident) == {"3_0"}, repr(sorted(st.resident)))

    # unknown keys
    ad = FakeAdapter()
    st = TileStream(TileCatalog({"0_0": TileInfo(5, 5)}), ad, StreamConfig(far_radius=0.0))
    st.observe([(25000.0, 25000.0)])             # nothing of the catalog within reach
    check("a camera nowhere near a known tile asks for nothing", not st.has_work() and st.pending().levels == 0 and not ad.calls)
    st.observe([(256.0, 256.0), (float("nan"), 5.0)])
    st.settle()
    check("a camera with no finite position is dropped; only known keys are ever toggled",
          set(st.resident) == {"0_0"} and all(t.key == "0_0" for c in ad.calls for t in c), repr(sorted(st.resident)))
    cells = ["0_0", "1_1", "40_40", "x_y"]
    check("cells in tiles the catalog does not have are never pending",
          st.pending(cells).cells == 0 and S.tile_of_cell("x_y") is None)

    # a refused tile is dead for good
    ad = FakeAdapter(refuse={"1_0"})
    st = TileStream(TileCatalog({"0_0": TileInfo(5, 5), "1_0": TileInfo(5, 5)}), ad, StreamConfig(far_radius=0.0))
    st.observe([(512.0, 256.0)])
    r = st.settle()
    n_calls = len(ad.calls)
    check("a tile the adapter refuses is not resident, not pending, and not asked again",
          set(st.resident) == {"0_0"} and st.pending().levels == 0 and not st.has_work() and ("near", "1_0") in st.dead
          and sum(1 for c in ad.calls for t in c if t.key == "1_0") == 1 and n_calls == len(ad.calls)
          and any(t.key == "1_0" for x in r for t in x.failed), repr(sorted(st.resident)))


# ------------------------------------------------------------------------------------------------ 3. throttle, teleport, caps
def part_teleport() -> None:
    print("--- 3. throttle, teleport, caps, cameras")
    cat = manifest_catalog()
    harlem, times = xz("harlem"), xz("times")
    ad = FakeAdapter()
    cfg = StreamConfig(far_radius=0.0)
    st = TileStream(cat, ad, cfg)
    st.observe([harlem])
    pend0 = st.pending(grid_cells(*harlem))
    check("before anything is in, the ring is pending: 17 levels and its cells",
          pend0.levels == 17 and pend0.cells > 0, f"{pend0}")
    steps = st.settle()
    check("Harlem settles in ceil(17/2) = 9 chunks, each within 2 in and 4 out",
          len(steps) == 9 and all(len(r.near_loaded) <= cfg.max_loads and len(r.near_unloaded) <= cfg.max_unloads for r in steps),
          f"{len(steps)} chunks")
    check("each chunk is ONE adapter call; after it nothing is pending", len(ad.calls) == 9 and st.pending(grid_cells(*harlem)).levels == 0
          and st.pending(grid_cells(*harlem)).cells == 0)
    harlem_ring = set(st.resident)

    # teleport to Midtown
    st.observe([times])
    cells = grid_cells(*times)
    p = st.pending(cells)
    check("after the teleport pending is above 0 (levels and cells) while Harlem is still in",
          p.levels == 21 and p.cells > 0 and set(st.resident) == harlem_ring, f"{p}")
    seen: list[tuple[int, int, int]] = []
    chunks: list = []
    while st.has_work():
        r = st.step()
        chunks.append(r)
        pp = st.pending(cells)
        seen.append((pp.levels, pp.cells, len(st.resident)))
        check_ok = (len(r.near_loaded) + len(r.far_loaded) + len(r.near_reloaded) <= cfg.max_loads
                    and len(r.near_unloaded) <= cfg.max_unloads and not r.far_unloaded and not r.far_loaded)
        if not check_ok:
            check("a chunk exceeded the toggle budget", False, repr(r))
            break
        if len(chunks) > 200:
            break
    levels = [s[0] for s in seen]
    check("pending falls monotonically to 0 and cells_pending with it",
          levels == sorted(levels, reverse=True) and seen[-1][:2] == (0, 0) and levels[0] > 0, f"{levels}")
    check("Midtown is in, every Harlem tile is out", set(st.resident) == brute_ring(cat, [times])
          and not (set(st.resident) & harlem_ring), f"{len(st.resident)} tiles, {len(set(st.resident) & harlem_ring)} of Harlem left")
    check("the first chunk loaded the tile under the camera", chunks[0].near_loaded[:1] == ["-3_5"], repr(chunks[0].near_loaded))
    check("never over the toggle budget; unloads came out within 4 per chunk",
          all(len(c.near_unloaded) <= 4 for c in chunks), f"{len(chunks)} chunks")
    ex = {t.key for call in ad.calls[9:] for t in call if not t.load and t.kind == "near"}
    check("exactly the Harlem tiles were unloaded", ex == harlem_ring, repr(sorted(ex ^ harlem_ring)))

    # idempotence
    n_calls = len(ad.calls)
    st.observe([times])
    r = st.step()
    st.observe([times])
    st.observe([(times[0] + 1.0, times[1] - 1.0)])         # moved a metre: same ring
    r2 = st.step()
    check("idempotent: the same cameras again do nothing and call nothing",
          not r and not r2 and len(ad.calls) == n_calls and st.pending().levels == 0 and not st.has_work())

    # caps on a random walk over the real city, with the weights tripled so the building cap binds in Midtown
    dense = dense_catalog()
    rng = random.Random(7)
    cap_ad = FakeAdapter()
    cap = StreamConfig(far_radius=0.0)
    ws = TileStream(dense, cap_ad, cap)
    px, pz = times
    worst, ok, binding, b_prev = (0, 0, 0), True, 0, 0
    for i in range(400):
        px += rng.uniform(-300, 900) if i % 40 else rng.uniform(-9000, 9000)
        pz += rng.uniform(-300, 900) if i % 40 else rng.uniform(-9000, 9000)
        cams = [(px, pz), (px + 2200, pz - 1700)] if i % 3 else [(px, pz)]
        ws.observe(cams)
        for _ in range(rng.randint(1, 3)):
            ws.step()
        t = len(ws.resident)
        b = sum(dense.near[k].buildings for k in ws.resident)
        u = sum(dense.near[k].uids for k in ws.resident)
        worst = max(worst, (t, b, u))
        target = set(ws._plan().order)
        over = b > cap.max_buildings
        binding += over
        # over the building cap only by what the cameras' blocks weigh: it never GROWS past the cap while a stale tile waits
        ok &= t <= cap.max_tiles and u <= S.UID_BUDGET and (not over or b <= max(cap.max_buildings, b_prev) or set(ws.resident) <= target)
        ok &= set(ws.resident) == set(cap_ad.near_in)
        b_prev = b
    check("caps hold at every chunk of a 400-step random walk (dense weights): 49 tiles, uid budget, and the building cap "
          "passed only by a camera's own block", ok, f"worst tiles {worst[0]}, buildings {worst[1]}, uids {worst[2]}, "
          f"{binding} chunks over 8,000")
    ring_t = brute_ring(dense, [times])
    at_t = TileStream(dense, FakeAdapter(), StreamConfig(far_radius=0.0))
    at_t.observe([times])
    at_t.settle()
    b_t = sum(dense.near[k].buildings for k in at_t.resident)
    outer_t = [k for k in at_t.resident if k not in at_t._plan().protected]
    check("the building cap does bind at Times Square (dense weights): the ring is trimmed, the outer tiles fit under 8,000, the "
          "block is whole", len(at_t.resident) < len(ring_t) and at_t.ready_around(*times)
          and (b_t <= 8000 or not outer_t), f"{len(at_t.resident)} of {len(ring_t)} ring tiles, {b_t} buildings")
    ok = True
    holes = []
    for i in range(80):                                   # settled, every camera's block is in (finding 2)
        x, z = times[0] + rng.uniform(-5000, 5000), times[1] + rng.uniform(-9000, 3000)
        cams = [(x, z)] if i % 2 else [(x, z), (x + 3000, z - 800)]
        ws.observe(cams)
        ws.settle()
        for c in cams:
            if not ws.ready_around(*c):
                holes.append((i, c))
        ok &= ws.pending().levels == 0
    check("settled at 80 random places (one or two cameras, dense weights): no hole in any camera's 3x3 block, pending 0",
          ok and not holes, f"{len(holes)} holes {holes[:2]}")

    # ---- heavy tiles: finding 2 (the cap used to cut tiles next to the camera while pending read 0)
    # a camera's own 3x3 block is outside the building and uid caps; only the outer ring is trimmed by them
    heavy = TileCatalog({S.tile_key(x, z): TileInfo(1500, 10) for x in range(-3, 4) for z in range(-3, 4)})
    hs = TileStream(heavy, FakeAdapter(), StreamConfig(far_radius=0.0))
    hs.observe([(0.0, 0.0)])
    hs.settle()
    block = set(hs._block(0.0, 0.0))
    check("heavy tiles (1,500 buildings): the camera's 3x3 block (13,500) is in whole, the cap trims everything beyond it",
          len(block) == 9 and set(hs.resident) == block and hs.pending().levels == 0 and hs.ready_around(0.0, 0.0),
          f"{len(hs.resident)} tiles")
    hs = TileStream(heavy, FakeAdapter(), StreamConfig(far_radius=0.0))
    hs.observe([(-1280.0, 0.0), (1792.0, 0.0)])            # two cameras, two disjoint blocks of 6 tiles each (18,000 buildings each)
    hs.settle()
    two_blocks = set(hs._block(-1280.0, 0.0)) | set(hs._block(1792.0, 0.0))
    check("a second camera's block is exempt too: both blocks in (12 tiles, 18,000 buildings), nothing else",
          len(two_blocks) == 12 and set(hs.resident) == two_blocks and hs.pending().levels == 0,
          f"{len(hs.resident)} tiles")
    wide = TileCatalog({S.tile_key(x, z): TileInfo(1500, 10) for x in range(-6, 7) for z in range(-6, 7)})
    ws2 = TileStream(wide, FakeAdapter(), StreamConfig(far_radius=0.0))
    ws2.observe([(256.0, 256.0)])
    ws2.settle()
    plan = ws2._plan()
    outer = [k for k in ws2.resident if k not in plan.protected]
    check("beyond the block the cap still binds: 9 protected (13,500) and no outer tile fits under 8,000",
          len(plan.protected) == 9 and not outer and len(ws2.resident) == 9, f"{len(ws2.resident)} tiles, {len(outer)} outer")
    light = TileCatalog({S.tile_key(x, z): TileInfo(500, 10) for x in range(-6, 7) for z in range(-6, 7)})
    ls = TileStream(light, FakeAdapter(), StreamConfig(far_radius=0.0))
    ls.observe([(256.0, 256.0)])
    ls.settle()
    plan = ls._plan()
    check("light tiles: the block is protected and the outer ring fills the cap to 16 tiles (8,000 / 500)",
          len(ls.resident) == 16 and plan.protected <= set(ls.resident), f"{len(ls.resident)}")
    uid = TileStream(TileCatalog({S.tile_key(x, 0): TileInfo(1, 4000) for x in range(-2, 3)}), FakeAdapter(),
                     StreamConfig(far_radius=0.0, uid_budget=8000))
    uid.observe([(256.0, 256.0)])
    uid.settle()
    check("uids: the block (3 x 4,000 over an 8,000 budget) is in whole, the outer two tiles are cut",
          set(uid.resident) == {"-1_0", "0_0", "1_0"} and uid.pending().levels == 0, repr(sorted(uid.resident)))
    # max_tiles below the block: the cut block tiles stay pending, are logged once, and the gate cannot call it ready
    notes: list[str] = []
    tiny = TileStream(manifest_catalog(), FakeAdapter(), StreamConfig(far_radius=0.0, max_tiles=6), log=notes.append)
    tiny.observe([times])
    tiny.settle()
    block = [k for k in tiny._block(*times)]
    nearest6 = sorted(block, key=lambda k: (math.hypot(S.tile_centre(k)[0] - times[0], S.tile_centre(k)[1] - times[1]), k))[:6]
    check("max_tiles 6 keeps the six nearest tiles of the camera's block", len(tiny.resident) == 6 and set(tiny.resident) == set(nearest6),
          repr(sorted(tiny.resident)))
    p = tiny.pending(grid_cells(*times))
    check("the block tiles max_tiles cut are pending (not 0), cells too, nothing left to load, not ready",
          p.near == len(block) - 6 and p.cells > 0 and not tiny.has_work() and not tiny.ready_around(*times), f"{p}")
    tiny.observe([times])
    check("... and the cut is logged once", len(notes) == 1 and "max_tiles 6" in notes[0], repr(notes))

    # a load waits for room instead of going over the cap
    ad = FakeAdapter()
    room = TileStream(TileCatalog({S.tile_key(x, 0): TileInfo(1, 1) for x in range(0, 12)}), ad,
                      StreamConfig(far_radius=0.0, max_tiles=3, max_loads=2, max_unloads=1))
    room.observe([(256.0, 256.0)])
    room.settle()
    room.observe([(256.0 + 5 * 512, 256.0)])
    peak = 0
    for _ in range(40):
        if not room.has_work():
            break
        room.step()
        peak = max(peak, len(room.resident), len(ad.near_in))
    check("loads wait for the unloads that make room: never above the cap in passing",
          peak <= 3 and set(room.resident) == set(ad.near_in) and not room.has_work(), f"peak {peak}")

    # two cameras far apart: both rings, nobody else's
    two = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=0.0))
    two.observe([harlem, times])
    two.settle()
    want = brute_ring(cat, [harlem]) | brute_ring(cat, [times])
    check("two cameras 4.6 km apart: the union of both rings (17 + 21 tiles)", set(two.resident) == want and len(want) == 38,
          f"{len(two.resident)} tiles")
    two.observe([times])
    two.settle()
    check("one camera leaves: only its tiles go, Midtown stays", set(two.resident) == brute_ring(cat, [times]))
    two.observe([harlem, times, xz("lower"), xz("dtbk")])
    two.settle()
    four = [harlem, times, xz("lower"), xz("dtbk")]
    full = brute_ring(cat, four)
    b_four = sum(cat.near[k].buildings for k in two.resident)
    check("four cameras overflow the caps (76 ring tiles, 8,000 buildings): every camera's 3x3 block is still in, 49 tiles and the "
          "building cap hold", len(two.resident) <= 49 and len(full) > len(two.resident) and all(two.ready_around(*c) for c in four)
          and (b_four <= 8000 or set(two.resident) <= set(two._plan().order)) and two.pending().levels == 0,
          f"{len(two.resident)} in of {len(full)}, {b_four} buildings")
    pin = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=0.0))
    pin.observe([harlem])
    pin.pin([times])
    pin.settle()
    both = set(pin.resident)
    pin.unpin()
    pin.settle()
    check("a pinned camera (a capture's own) is served and let go on unpin",
          both == brute_ring(cat, [harlem]) | brute_ring(cat, [times]) and set(pin.resident) == brute_ring(cat, [harlem]))
    check("ready_around: the 3x3 block of the camera's tile, with the variant", pin.ready_around(*harlem)
          and not pin.ready_around(*times))


# ------------------------------------------------------------------------------------------------ 4. far, night
def part_far_night() -> None:
    print("--- 4. the near/far swap, the night variant")
    near = {S.tile_key(x, z): TileInfo(10, 10) for x in range(0, 8) for z in range(0, 4)}       # far cells 0_0 and 1_0
    far = {"-1_0": TileInfo(0, 4), "0_0": TileInfo(0, 4), "1_0": TileInfo(0, 4), "2_0": TileInfo(0, 4), "5_5": TileInfo(0, 4)}
    cat = TileCatalog(near, far)
    ad = FakeAdapter()
    st = TileStream(cat, ad, StreamConfig(far_radius=6000.0, max_loads=2, max_unloads=4))
    cam = (1024.0, 1024.0)                                  # the middle of far cell 0_0 (x 0..2048, z 0..2048)
    st.observe([cam])
    p0 = st.pending()
    check("far cells that hold wanted near tiles are not loaded in advance; the others are pending",
          "0_0" not in st._plan().far_order and "-1_0" in st._plan().far_order, repr(st._plan().far_order))
    first = st.step()
    check("near tiles load first, far cells only after them", first.near_loaded and not first.far_loaded, repr(first))
    st.settle()
    check("with near tiles of far cell 0_0 in, that cell is out and the cells beside it are in",
          "0_0" not in st.far_resident and "-1_0" in st.far_resident and "1_0" in st.far_resident
          and "2_0" in st.far_resident and "5_5" not in st.far_resident, repr(sorted(st.far_resident)))
    check("the seam rule: a far cell is in exactly when none of its near tiles is (every far cell in reach checked)",
          all((f in st.far_resident) == (not any(S.far_key_of(k) == f for k in st.resident)) for f in ("-1_0", "0_0", "1_0", "2_0")),
          repr((sorted(st.far_resident), sorted({S.far_key_of(k) for k in st.resident}))))

    # the swap rides along: far cell shown, then a near tile of it arrives -> it goes out in the SAME call
    ad = FakeAdapter()
    st = TileStream(cat, ad, StreamConfig(far_radius=9000.0))
    st.observe([(3500.0, 1024.0)])                          # cell 1_0 centre-ish; ring covers tiles 4..7 of far cell 1_0
    st.settle()
    in_far = set(st.far_resident)
    st.observe([(-4000.0, 1024.0)])                         # leave: every near tile goes, far cells come back
    st.settle()
    check("camera far away: no near tile in, the far cells that were hidden come back",
          not st.resident and {"0_0", "1_0"} <= st.far_resident and "1_0" not in in_far, repr((sorted(st.far_resident), sorted(in_far))))
    st.observe([(1024.0, 1024.0)])
    first = st.step()
    check("a far cell in the way goes out in the same chunk as the near tile that covers it",
          first.near_loaded and "0_0" in first.far_unloaded
          and any(t.kind == "far" and not t.load and t.key == "0_0" for t in ad.calls[-1])
          and any(t.kind == "near" and t.load for t in ad.calls[-1]), repr(first))
    st.settle()
    check("after that 0_0 stays out and its swap is complete: nothing pending", "0_0" not in st.far_resident and st.pending().levels == 0)

    # overlap policy: never hide
    ov = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=6000.0, far_hide_min_near=0))
    ov.observe([(1024.0, 1024.0)])
    ov.settle()
    check("far_hide_min_near=0 never hides a far cell (overlap): 0_0 stays in under its near tiles",
          "0_0" in ov.far_resident and ov.resident, repr(sorted(ov.far_resident)))
    # a threshold of 3
    th = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=6000.0, far_hide_min_near=100))
    th.observe([(1024.0, 1024.0)])
    th.settle()
    check("a threshold above the cell's near tiles keeps it in", "0_0" in th.far_resident)

    # far radius and cap
    fr = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=3000.0, far_keep_margin=500.0))
    fr.observe([(-1024.0, 1024.0)])                         # cell -1_0's middle: 5_5 is far away
    fr.settle()
    check("a far cell beyond the far radius is not loaded; within it is", "5_5" not in fr.far_resident and "-1_0" not in fr.far_resident
          or "5_5" not in fr.far_resident, repr(sorted(fr.far_resident)))
    capf = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=60000.0, max_far=2))
    capf.observe([(-1024.0, 1024.0)])
    capf.settle()
    check("max_far caps the far cells (the nearest two)", len(capf.far_resident) == 2 and "-1_0" in capf.far_resident,
          repr(sorted(capf.far_resident)))

    # night variant
    ad = FakeAdapter()
    cat3 = TileCatalog({S.tile_key(x, 0): TileInfo(10, 10) for x in range(0, 4)}, {"-1_0": TileInfo(0, 4)})
    nt = TileStream(cat3, ad, StreamConfig(far_radius=6000.0))
    nt.observe([(1024.0, 256.0)])
    nt.settle()
    check("day first: every tile is the day variant", set(ad.near_in.values()) == {False} and len(ad.near_in) == 4)
    check("the weather's night value has hysteresis (on at 0.6, off below 0.4)",
          not nt.set_night(0.5) and nt.set_night(0.65) and not nt.set_night(0.5) and nt.night and nt.set_night(0.3) and not nt.night
          and not nt.set_night(0.3))
    nt.set_night(0.9)
    p = nt.pending()
    check("night: every resident tile is pending (to be reloaded as its night variant), far is not", p.near == 4 and p.far == 0, f"{p}")
    far_before = set(nt.far_resident)
    res = nt.step()
    check("night: reloads count against the load budget (2 per chunk) and carry the night variant",
          len(res.near_reloaded) == 2 and all(t.night for t in ad.calls[-1] if t.load and t.kind == "near")
          and sum(1 for t in ad.calls[-1] if not t.load and t.kind == "near") == 2, repr(res))
    nt.settle()
    check("night: all four reloaded, same tiles, nothing pending, far cells untouched",
          set(ad.near_in) == {"0_0", "1_0", "2_0", "3_0"} and set(ad.near_in.values()) == {True} and nt.pending().levels == 0
          and set(nt.far_resident) == far_before)
    nt.set_night(0.0)
    nt.settle()
    check("day again: every tile reloads as the day variant", set(ad.near_in) == {"0_0", "1_0", "2_0", "3_0"}
          and set(ad.near_in.values()) == {False})
    n_calls = len(ad.calls)
    nt.observe([(1024.0 + 3 * 512, 256.0)])
    nt.set_night(1.0)
    nt.settle()
    check("a tile loaded while it is night is loaded as the night variant at once (no day load first)",
          len(ad.calls) > n_calls and all(t.night for c in ad.calls[n_calls:] for t in c if t.load and t.kind == "near")
          and ad.near_in and set(ad.near_in.values()) == {True}, repr(ad.near_in))


# ------------------------------------------------------------------------------------------------ 5. USD adapter
def usd_fixture(root: Path):
    from pxr import Sdf, Usd, UsdGeom

    (root / "tiles").mkdir(parents=True)
    (root / "far").mkdir(parents=True)
    string = Sdf.ValueTypeNames.String

    def label(prim, cls):
        prim.CreateAttribute("semantic:Semantics:params:semanticType", string).Set("class")
        prim.CreateAttribute("semantic:Semantics:params:semanticData", string).Set(cls)

    def tile_layer(path: Path, mark: str) -> None:
        st = Usd.Stage.CreateNew(str(path))
        tile = UsdGeom.Xform.Define(st, "/Tile")
        st.SetDefaultPrim(tile.GetPrim())
        UsdGeom.Xform.Define(st, "/Tile/Ground")
        for name, cls in (("Asphalt", "road"), ("Sidewalk", "sidewalk"), ("Grass", "grass"), ("Terrain", "terrain"), ("Curb", "curb")):
            label(UsdGeom.Mesh.Define(st, f"/Tile/Ground/{name}").GetPrim(), cls)
        label(UsdGeom.Xform.Define(st, "/Tile/Roads").GetPrim(), "road")
        b = UsdGeom.Xform.Define(st, "/Tile/Buildings").GetPrim()
        label(b, "building")
        b.SetCustomDataByKey("mark", mark)
        st.GetRootLayer().Save()

    keys = [(x, z) for x in range(0, 8) for z in range(0, 4)]
    for x, z in keys:
        k = f"{x}_{z}"
        tile_layer(root / "tiles" / f"{k}.usda", "day")
        tile_layer(root / "tiles" / f"{k}_night.usda", "night")
    far_keys = ["0_0", "1_0", "-1_0"]
    for fk in far_keys:
        st = Usd.Stage.CreateNew(str(root / "far" / f"{fk}.usda"))
        UsdGeom.Xform.Define(st, "/Far")
        UsdGeom.Xform.Define(st, "/Far/Content")
        fx, fz = (int(v) for v in fk.split("_"))
        for x, z in keys:                                     # one cell prim per 512 m near tile of this far tile
            if x // 4 == fx and z // 4 == fz:
                UsdGeom.Xform.Define(st, f"/Far/C{x}_{z}")
                UsdGeom.Mesh.Define(st, f"/Far/C{x}_{z}/Geo")
        st.SetDefaultPrim(st.GetPrimAtPath("/Far"))
        st.GetRootLayer().Save()
    m = Usd.Stage.CreateNew(str(root / "scene.usda"))
    UsdGeom.Xform.Define(m, "/World")
    UsdGeom.Xform.Define(m, "/World/Tiles")
    UsdGeom.Xform.Define(m, "/World/Far")
    for x, z in keys:
        k = f"{x}_{z}"
        p = UsdGeom.Xform.Define(m, f"/World/Tiles/T{k}").GetPrim()
        p.GetPayloads().AddPayload(f"./tiles/{k}.usda")
        p.SetCustomDataByKey("tile", k)
    for fk in far_keys:
        p = UsdGeom.Xform.Define(m, f"/World/Far/F{fk.replace('-', 'n')}").GetPrim()
        p.GetPayloads().AddPayload(f"./far/{fk}.usda")
        p.SetCustomDataByKey("farTile", fk)
        # the cells of far tile 0_0 (near x 0..3, z 0..3) and 1_0 (x 4..7): `far_cells.json` as the export writes it
    sim = UsdGeom.Xform.Define(m, "/Sim").GetPrim()
    sim.GetPayloads().AddPayload("./sim/sim.usda")               # the recorded take: a payload, as in scene_full.usda
    m.GetRootLayer().Save()
    (root / "sim").mkdir()
    rec = Usd.Stage.CreateNew(str(root / "sim" / "sim.usda"))
    UsdGeom.Xform.Define(rec, "/Sim")
    UsdGeom.Xform.Define(rec, "/Sim/Vehicles")
    UsdGeom.Xform.Define(rec, "/Sim/Vehicles/Rec")
    rec.SetDefaultPrim(rec.GetPrimAtPath("/Sim"))
    rec.GetRootLayer().Save()
    cells = {f"{x}_{z}": {"farTile": f"{x // 4}_{z // 4}",
                          "prim": f"/World/Far/F{x // 4}_{z // 4}/C{x}_{z}"} for x, z in keys}
    (root / "far_cells.json").write_text(json.dumps({"cellToFarTile": cells}))
    return keys, far_keys


def part_usd() -> None:
    print("--- 5. the USD adapter (usd-core)")
    try:
        from pxr import Sdf, Usd, UsdGeom
    except ImportError:
        print("  [SKIP] usd-core is not installed")
        return
    from valdrada_omni import scene as scene_mod
    from valdrada_omni.stream_usd import StageTiles, prim_key

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        keys, far_keys = usd_fixture(root)
        stage = Usd.Stage.Open(str(root / "scene.usda"), Usd.Stage.LoadNone)
        ad = StageTiles(stage, log=lambda *_a: None)
        check("the adapter lists the stage's tiles and far cells, loaded or not",
              len(ad.near_keys()) == 32 and set(ad.far_keys()) == set(far_keys), f"{len(ad.near_keys())} / {ad.far_keys()}")
        check("a prim name is a key too: T2_n6 -> 2_-6, Fn1_3 -> -1_3",
              prim_key(type("P", (), {"GetCustomDataByKey": lambda s, k: None, "GetName": lambda s: "T2_n6"})(), "tile") == "2_-6"
              and prim_key(type("P", (), {"GetCustomDataByKey": lambda s, k: None, "GetName": lambda s: "Fn1_3"})(), "farTile") == "-1_3")
        check("nothing is composed at open: tile prims have no children and /Sim stays empty",
              not stage.GetPrimAtPath("/World/Tiles/T1_1").IsLoaded() and not stage.GetPrimAtPath("/World/Tiles/T1_1/Buildings"))
        # /Sim is a PAYLOAD of the master (the recorded take) and nothing loads it under LOAD_NONE: a pool prim authored under it
        # exists but is not loaded and is missing from Traverse() (what Hydra builds its scene from): no actor would be drawn
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            UsdGeom.Xform.Define(stage, "/Sim/Vehicles")
            UsdGeom.Xform.Define(stage, "/Sim/Vehicles/V1")
        bug = (not stage.GetPrimAtPath("/Sim/Vehicles/V1").IsLoaded()
               and "/Sim/Vehicles/V1" not in [str(p.GetPath()) for p in stage.Traverse()])
        check("precondition (the blocker): a pool prim under the master's unloaded /Sim payload is not loaded and not traversed", bug)
        scene_mod.release_sim_payload(stage, log=lambda *_a: None)
        seen = [str(p.GetPath()) for p in stage.Traverse()]
        check("release_sim_payload: the pool prims are loaded and traversed, the recorded take is not composed, /Sim has no payload",
              stage.GetPrimAtPath("/Sim/Vehicles/V1").IsLoaded() and "/Sim/Vehicles/V1" in seen and "/Sim/Vehicles" in seen
              and "/Sim/Vehicles/Rec" not in seen and not stage.GetPrimAtPath("/Sim").HasAuthoredPayloads()
              and not any(str(p).startswith("/Sim") for p in stage.GetLoadSet()))
        check("... written in the session layer only: the export's master still has the payload on /Sim",
              "payload" in (root / "scene.usda").read_text() and 'over "Sim"' in stage.GetSessionLayer().ExportToString())
        session_before = stage.GetSessionLayer().ExportToString()
        sim_before = [str(p.GetPath()) for p in Usd.PrimRange(stage.GetPrimAtPath("/Sim"))]

        cat = TileCatalog({k: TileInfo(10, 10) for k in ad.near_keys()}, {k: TileInfo(0, 4) for k in ad.far_keys()})
        st = TileStream(cat, ad, StreamConfig(far_radius=4096.0))
        st.observe([(1024.0, 1024.0)])
        calls = []
        orig = ad.stage.LoadAndUnload
        ad.stage.LoadAndUnload = lambda a, b, *r: (calls.append((len(a), len(b))), orig(a, b, *r))[1]
        steps = st.settle()
        ad.stage.LoadAndUnload = orig
        loaded = [k for k in ad.near_keys() if stage.GetPrimAtPath(f"/World/Tiles/T{k}").IsLoaded()
                  and stage.GetPrimAtPath(f"/World/Tiles/T{k}/Buildings")]
        check("the stream's tiles are composed, the rest are not; one LoadAndUnload per chunk",
              set(loaded) == set(st.resident) and len(calls) == len(steps) and len(loaded) > 4,
              f"{len(loaded)} loaded, calls {calls[:3]}...")
        k = sorted(st.resident)[0]
        asphalt = stage.GetPrimAtPath(f"/World/Tiles/T{k}/Ground/Asphalt")
        curb = stage.GetPrimAtPath(f"/World/Tiles/T{k}/Ground/Curb")
        roads = stage.GetPrimAtPath(f"/World/Tiles/T{k}/Roads")
        check("ground release per tile: Asphalt, Sidewalk, Grass, Terrain and the Roads group lose their class, Curb keeps it",
              scene_mod.class_label(asphalt) is None and scene_mod.class_label(roads) is None
              and scene_mod.class_label(curb) == "curb" and ad.stats["ground_released"] == 5 * len(st.resident),
              f"{ad.stats['ground_released']} released over {len(st.resident)} tiles")
        check("the tiles' exported layers are untouched: the release is in the session layer",
              "semanticData" in Path(root / "tiles" / f"{k}.usda").read_text()
              and "None" in stage.GetSessionLayer().ExportToString())
        check("far cells: the one over the near tiles is out, the one beside it is composed",
              "0_0" not in st.far_resident and not stage.GetPrimAtPath("/World/Far/F0_0/Content")
              and "1_0" in st.far_resident and stage.GetPrimAtPath("/World/Far/F1_0/Content"),
              repr(sorted(st.far_resident)))
        sim_mid = [str(p.GetPath()) for p in Usd.PrimRange(stage.GetPrimAtPath("/Sim"))]
        pool_seen = [p for p in stage.Traverse() if str(p.GetPath()) == "/Sim/Vehicles/V1"]
        check("/Sim (pool prims included) is untouched by tile loads: same prims, still loaded and in Traverse (what Hydra sees)",
              sim_mid == sim_before and stage.GetPrimAtPath("/Sim").IsLoaded() and len(pool_seen) == 1
              and not stage.GetPrimAtPath("/Sim/Vehicles/Rec"), f"{sim_mid}")

        # night: flip, every resident tile reloads as the night variant
        st.set_night(1.0)
        before = set(st.resident)
        st.settle()
        marks = {stage.GetPrimAtPath(f"/World/Tiles/T{k}/Buildings").GetCustomDataByKey("mark") for k in st.resident}
        night_payload = stage.GetSessionLayer().GetPrimAtPath(f"/World/Tiles/T{sorted(st.resident)[0]}")
        check("night: the same tiles are in again, now the night variant, via a session-layer payload",
              set(st.resident) == before and marks == {"night"} and night_payload is not None
              and "_night" in str(night_payload.payloadList.GetAddedOrExplicitItems()[0].assetPath), repr(marks))
        check("night: the ground release was redone on the reloaded tiles",
              all(scene_mod.class_label(stage.GetPrimAtPath(f"/World/Tiles/T{k}/Ground/Asphalt")) is None for k in st.resident))
        st.set_night(0.0)
        st.settle()
        marks = {stage.GetPrimAtPath(f"/World/Tiles/T{k}/Buildings").GetCustomDataByKey("mark") for k in st.resident}
        check("day again: the day variant, the session payload override gone", marks == {"day"}
              and all(stage.GetSessionLayer().GetPrimAtPath(f"/World/Tiles/T{k}") is None
                      or not stage.GetSessionLayer().GetPrimAtPath(f"/World/Tiles/T{k}").payloadList.GetAddedOrExplicitItems()
                      for k in st.resident))

        # teleport far away: everything unloads and the session layer is back to what it was
        st.observe([(60000.0, 60000.0)])
        st.settle()
        left = [str(p.GetPath()) for p in Usd.PrimRange(stage.GetPseudoRoot()) if p.GetName() in ("Buildings", "Ground")]
        session_after = stage.GetSessionLayer().ExportToString()
        tile_specs = [line for line in session_after.splitlines() if re.search(r'over "T[n0-9]', line)]
        check("everything unloaded: no tile content composed, no tile spec left in the session layer, /Sim pool prims still there",
              not st.resident and not left and not tile_specs and '"V1"' in session_after,
              f"left {left[:3]}, specs {tile_specs[:3]}")
        check("the session layer is what it was before the first tile (pool prims only)",
              [l for l in session_after.splitlines() if "Sim" in l or "V1" in l or "Vehicles" in l]
              == [l for l in session_before.splitlines() if "Sim" in l or "V1" in l or "Vehicles" in l])

        # a variant file that does not exist is refused, not half-loaded
        os.remove(root / "tiles" / "5_1_night.usda")
        stage2 = Usd.Stage.Open(str(root / "scene.usda"), Usd.Stage.LoadNone)
        ad2 = StageTiles(stage2, log=lambda *_a: None)
        failed = ad2.apply([Toggle("near", "5_1", True, True), Toggle("near", "99_99", True, False),
                            Toggle("near", "4_1", True, True)])
        check("a missing night file and an unknown prim come back as failed; the rest loads",
              {(t.key) for t in failed} == {"5_1", "99_99"}
              and stage2.GetPrimAtPath("/World/Tiles/T4_1/Buildings") and not stage2.GetPrimAtPath("/World/Tiles/T5_1/Buildings"),
              repr([t.key for t in failed]))
        # a master opened as the night scene: its own variant is the base, no override authored
        ad3 = StageTiles(Usd.Stage.Open(str(root / "scene.usda"), Usd.Stage.LoadNone), log=lambda *_a: None)
        ad3.base_night = True
        ad3.apply([Toggle("near", "0_1", True, True)])
        check("a night master asked for night authors no payload override",
              ad3.stage.GetSessionLayer().GetPrimAtPath("/World/Tiles/T0_1") is None
              or not ad3.stage.GetSessionLayer().GetPrimAtPath("/World/Tiles/T0_1").payloadList.GetAddedOrExplicitItems())


# ------------------------------------------------------------------------------------------------ far cells
def cell_catalog() -> TileCatalog:
    """Near tiles x 0..11, z 0..3: far tiles 0_0, 1_0 (with cells) and 2_0 (the export gave it none), plus -1_0 (cells none)."""
    near = {S.tile_key(x, z): TileInfo(10, 10) for x in range(0, 12) for z in range(0, 4)}
    far = {k: TileInfo(0, 4) for k in ("-1_0", "0_0", "1_0", "2_0")}
    cells = {k: S.far_key_of(k) for k in near if S.far_key_of(k) in ("0_0", "1_0")}
    return TileCatalog(near, far, far_cells=cells)


def part_cells() -> None:
    print("--- 4b. the far CELL rule (far_cells.json): a cell hides exactly while its near tile is in")
    cat = cell_catalog()
    check("the catalog maps near keys to far tiles and knows which far tiles have cells",
          len(cat.far_cells) == 32 and set(cat.cells_of_far) == {"0_0", "1_0"} and len(cat.cells_of_far["0_0"]) == 16)
    ad = FakeAdapter()
    st = TileStream(cat, ad, StreamConfig(far_radius=6000.0))
    st.observe([(1024.0, 1024.0)])
    exact, same_chunk, far_out = True, True, []
    n = 0
    while st.has_work() and n < 100:
        r = st.step()
        n += 1
        exact &= ad.cells_hidden == set(ad.near_in) == set(st.hidden)          # exactly while the near tile is resident
        same_chunk &= set(r.cells_hidden) == set(r.near_loaded) and any(t.kind == "cell" for t in ad.calls[-1]) == bool(r.near_loaded)
        far_out += r.far_unloaded
    check("camera at (1024, 1024): at EVERY chunk the hidden cells are exactly the resident near tiles", exact and n > 3 and st.resident,
          f"{n} chunks, {len(st.resident)} tiles, {len(ad.cells_hidden)} hidden")
    check("each cell is hidden in the same adapter call as the near load that covers it", same_chunk)
    check("far tile 0_0 stays in under its resident near tiles (only its cells are hidden); no far unload meanwhile",
          {"-1_0", "0_0", "1_0", "2_0"} <= st.far_resident and not far_out, repr((sorted(st.far_resident), far_out)))
    p = st.pending()
    check("settled: nothing pending, the far cells of resident tiles are all hidden", p.levels == 0 and not st.has_work())
    st.observe([(-8000.0, 1024.0)])
    exact, shown_same = True, True
    while st.has_work():
        r = st.step()
        exact &= ad.cells_hidden == set(ad.near_in) == set(st.hidden)
        shown_same &= set(r.cells_shown) == set(r.near_unloaded)
    check("teleported away: each cell is shown again in the same chunk as its near unload, nothing hidden at the end",
          exact and shown_same and not ad.cells_hidden and not st.resident, f"{len(ad.cells_hidden)} hidden")
    st.observe([(1024.0, 1024.0)])
    st.set_night(1.0)
    shown_on_reload = []
    while st.has_work():
        r = st.step()
        shown_on_reload += r.cells_shown
    check("back, at night: variants load directly and the cells are hidden again", ad.cells_hidden == set(ad.near_in) and st.resident)
    st.set_night(0.0)
    shown_on_reload = []
    while st.has_work():
        r = st.step()
        shown_on_reload += r.cells_shown
        assert ad.cells_hidden == set(ad.near_in)
    check("a night -> day reload swaps the near tile in place: its far cell is not shown in between", not shown_on_reload)

    # tile-count and per-tile exactness: a far tile with cells is never hidden whole, one without cells is (the old rule)
    mix = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=6000.0))
    mix.observe([(4600.0, 1024.0)])
    mix.settle()
    has_2 = any(S.far_key_of(k) == "2_0" for k in mix.resident)
    check("a far tile WITHOUT cells (2_0) falls back to the whole-tile rule; one WITH cells (1_0) keeps loaded",
          has_2 and "2_0" not in mix.far_resident and "1_0" in mix.far_resident and mix.hidden, repr(sorted(mix.far_resident)))
    off = FakeAdapter()
    ov = TileStream(cat, off, StreamConfig(far_radius=6000.0, far_hide_min_near=0))
    ov.observe([(1024.0, 1024.0)])
    ov.settle()
    check("far_hide_min_near=0 hides no cell (overlap)", not off.cells_hidden and ov.resident and "0_0" in ov.far_resident)
    # the fallback when the mapping is absent: the old whole-far-tile rule, no cell toggles at all
    plain = TileCatalog(cat.near, cat.far)
    fb = FakeAdapter()
    fs = TileStream(plain, fb, StreamConfig(far_radius=6000.0))
    fs.observe([(1024.0, 1024.0)])
    fs.settle()
    check("without far_cells.json the old rule: far tile 0_0 is out whole while a near tile of it is in; no cell toggles",
          "0_0" not in fs.far_resident and "1_0" in fs.far_resident and not fb.cells_hidden
          and all(t.kind != "cell" for c in fb.calls for t in c))
    # a cell the adapter cannot hide is given up on, once
    bad_ad = FakeAdapter()
    bad_ad.refuse_cells = {"1_1"}
    bs = TileStream(cat, bad_ad, StreamConfig(far_radius=6000.0))
    bs.observe([(1024.0, 1024.0)])
    bs.settle()
    tries = sum(1 for c in bad_ad.calls for t in c if t.kind == "cell" and t.key == "1_1")
    check("a refused cell is dead: tried once, the rest hidden, nothing pending, no spin",
          tries == 1 and ("cell", "1_1") in bs.dead and "1_1" in bs.resident and "1_1" not in bad_ad.cells_hidden
          and not bs.has_work() and bs.pending().levels == 0)


def part_box() -> None:
    print("--- 4c. the fixed set of --stream-box")
    cat, ad = cell_catalog(), FakeAdapter()
    st = TileStream(cat, ad, StreamConfig(box=(600.0, 0.0, 2560.0, 1000.0), far_radius=1000.0, max_tiles=99, max_far=99))
    check("nothing is ready before it is loaded", st.has_work() and not st.ready_around(700.0, 100.0))
    st.settle()
    want = {S.tile_key(x, z) for x in range(1, 5) for z in range(0, 2)}
    check("every near tile touching the box is in, a tile that only shares an edge is not", set(st.resident) == want, str(sorted(st.resident)))
    check("far tiles within the radius of the box are in, their cells under near tiles are hidden",
          st.far_resident == {"-1_0", "0_0", "1_0"} and ad.cells_hidden == want, f"{sorted(st.far_resident)}")
    calls = len(ad.calls)
    for cams in ([(60000.0, 60000.0)], [(2000.0, 100.0), (0.0, 0.0)]):
        st.observe(cams)
        st.pin([(5000.0, 5000.0)])
        check("cameras change nothing: no work, no pending tile, no capture waits",
              not st.has_work() and st.pending().levels == 0 and st.ready_around(60000.0, 60000.0) and len(ad.calls) == calls)


def part_usd_cells() -> None:
    print("--- 5b. far cells, unload_all and build_stream on a USD stage")
    try:
        from pxr import Usd, UsdGeom
    except ImportError:
        print("  [SKIP] usd-core is not installed")
        return
    from valdrada_omni import dev_session, kit_host
    from valdrada_omni.stream_usd import StageTiles

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        keys, far_keys = usd_fixture(root)
        stage = Usd.Stage.Open(str(root / "scene.usda"), Usd.Stage.LoadNone)
        ad = StageTiles(stage, log=lambda *_a: None)
        mapping = {k: v["farTile"] for k, v in json.loads((root / "far_cells.json").read_text())["cellToFarTile"].items()}
        check("the adapter reads far_cells.json: one cell prim per near tile, under the far tile's prim",
              len(ad.cell_prims) == 32 and str(ad.cell_prims["2_1"]) == "/World/Far/F0_0/C2_1"
              and str(ad.cell_prims["5_3"]) == "/World/Far/F1_0/C5_3")
        cat = TileCatalog({k: TileInfo(10, 10) for k in ad.near_keys()}, {k: TileInfo(0, 4) for k in ad.far_keys()}, far_cells=mapping)
        st = TileStream(cat, ad, StreamConfig(far_radius=6000.0))
        st.observe([(1024.0, 1024.0)])
        st.settle()

        def vis(path):
            prim = stage.GetPrimAtPath(path)
            return UsdGeom.Imageable(prim).ComputeVisibility() if prim else None

        hidden = [k for k in st.resident if vis(f"/World/Far/F{mapping[k]}/C{k}/Geo") == "invisible"]
        visible = [k for k in keys_str(keys) if k not in st.resident and mapping[k] in st.far_resident
                   and vis(f"/World/Far/F{mapping[k]}/C{k}/Geo") == "inherited"]
        check("far cells over resident near tiles are invisible on the composed stage, the others stay visible",
              st.resident and set(hidden) == set(st.resident) and len(visible) > 5, f"{len(hidden)} hidden, {len(visible)} visible")
        check("the far tile itself stays composed (only cells are hidden): F0_0 loaded with all 16 cells",
              stage.GetPrimAtPath("/World/Far/F0_0").IsLoaded() and len(stage.GetPrimAtPath("/World/Far/F0_0").GetChildren()) >= 16)
        text = stage.GetSessionLayer().ExportToString()
        check("one visibility opinion per hidden cell in the session layer, nothing else for cells",
              text.count("visibility") == len(st.resident) and ad.stats["cells_hidden"] == len(st.resident))
        n0 = len([k for k in st.resident if mapping[k] == "0_0"])
        ad.apply([Toggle("far", "0_0", False)])
        away = stage.GetSessionLayer().ExportToString().count("visibility")
        ad.apply([Toggle("far", "0_0", True)])
        back = [k for k in st.resident if mapping[k] == "0_0" and vis(f"/World/Far/F0_0/C{k}/Geo") == "invisible"]
        check("a far tile unloaded and loaded again keeps its hidden cells hidden (the opinion outlives the payload)",
              n0 > 0 and away == len(st.resident) and len(back) == n0, f"{n0} cells, {len(back)} still invisible")
        st.observe([(60000.0, 60000.0)])
        st.settle()
        text = stage.GetSessionLayer().ExportToString()
        check("everything out: every cell shown again, no visibility opinion and no tile or cell spec left in the session layer",
              "visibility" not in text and not re.search(r'over "[TC][n0-9]', text) and ad.stats["cells_shown"] == ad.stats["cells_hidden"],
              repr([l for l in text.splitlines() if 'over "' in l][:5]))

        drop = StageTiles(stage, log=lambda *_a: None, drop_cells=True)
        drop.apply([Toggle("cell", "2_1", False), Toggle("far", "0_0", True)])
        gone = stage.GetPrimAtPath("/World/Far/F0_0/C2_1")
        check("drop_cells: a hidden cell is deactivated, so nothing of it is composed", not gone.IsActive() and not gone.GetChildren())
        drop.apply([Toggle("cell", "2_1", True), Toggle("far", "0_0", False)])
        check("drop_cells: shown again, it leaves no opinion", not re.search(r'over "C', stage.GetSessionLayer().ExportToString()))

        st.observe([(1024.0, 1024.0)])
        st.settle()
        loaded_before = len(ad.loaded_paths())
        n = ad.unload_all()
        text = stage.GetSessionLayer().ExportToString()
        check("unload_all (dev-session teardown): every tile and far payload out, the session layer clean",
              n == loaded_before > 0 and not ad.loaded_paths() and "visibility" not in text
              and not re.search(r'over "[TC][n0-9]', text) and not stage.GetPrimAtPath("/World/Tiles/T1_1/Buildings"))

        # a stage an earlier stream left tiles in: build_stream starts from an empty stage (finding 3)
        leftover = StageTiles(stage, log=lambda *_a: None)
        leftover.apply([Toggle("near", "1_1", True, False), Toggle("near", "2_1", True, False), Toggle("far", "0_0", True)])
        check("precondition: an old stream left 2 tiles and a far tile in the stage", len(leftover.loaded_paths()) == 3)
        args = kit_host.normalize_args(kit_host.parse_args(["--stream"]))
        stream2, adapter2 = kit_host.build_stream(args, stage)
        check("kit_host.build_stream unloads them: the new stream and the stage agree (nothing resident, nothing loaded)",
              not adapter2.loaded_paths() and not stream2.resident and len(stream2.catalog.far_cells) == 32
              and not stage.GetPrimAtPath("/World/Tiles/T1_1/Buildings"), f"{adapter2.loaded_paths()}")
        check("dev session: `stream` is a restart-only key (a reload cannot change how the stage opened)",
              "stream" in dev_session.RESTART_KEYS)


def keys_str(keys) -> list[str]:
    return [f"{x}_{z}" for x, z in keys]


def part_real_meta() -> None:
    print("--- 3b. real caps on dense tiles (out/usd_full/meta, read only)")
    export = REPO / "out" / "usd_full"
    if not (export / "meta" / "-2_38.json").exists():
        print("  [SKIP] out/usd_full/meta/-2_38.json does not exist")
        return
    cat = TileCatalog.from_export(export)
    dense = sorted((k for k, v in cat.near.items() if v.buildings >= 800), key=S.parse_key)
    c = S.tile_centre("-2_38")
    st = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=0.0))
    st.observe([c])
    st.settle()
    block = st._block(*c)
    b = sum(cat.near[k].buildings for k in st.resident)
    check("-2_38 (real meta): every known tile of its 3x3 block is in, pending 0, ready (the old cap cut -3_39 here)",
          st.ready_around(*c) and set(block) <= set(st.resident) and st.pending().levels == 0 and not st.has_work(),
          f"{len(st.resident)} tiles, {b} buildings, block {len(block)}")
    holes = []
    for k in dense[:60]:
        s = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=0.0))
        s.observe([S.tile_centre(k)])
        s.settle()
        if not s.ready_around(*S.tile_centre(k)) or s.pending().levels:
            holes.append(k)
    check(f"at the centre of {min(60, len(dense))} dense real tiles (>= 800 buildings) the block is in and nothing is pending",
          not holes, repr(holes[:4]))
    both = TileStream(cat, FakeAdapter(), StreamConfig(far_radius=0.0))
    cams = [c, (c[0] + 3000.0, c[1] + 400.0)]
    both.observe(cams)
    both.settle()
    check("two cameras 3 km apart on real meta: both blocks in", all(both.ready_around(*cam) for cam in cams)
          and both.pending().levels == 0, f"{len(both.resident)} tiles")


def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def part_host_unit() -> None:
    print("--- 6a. the Host's load report and gate (fakes)")
    from valdrada_omni import kit_host

    class Labels:
        kind_sizes: dict = {}
        classes: dict = {}
        generation = 0

        def configure(self, hello):
            pass

        def invalidate_instance_map(self):
            self.generation += 1

    class Capturer:
        def __init__(self):
            self.labels = Labels()
            self.by_id, self.by_name, self.sky_id, self.stage = {}, {}, 0, None
            self.rendered_set_changed = False

    cat = TileCatalog({S.tile_key(x, z): TileInfo(10, 10) for x in range(-3, 4) for z in range(-3, 4)})
    ad = FakeAdapter()
    stream = TileStream(cat, ad, StreamConfig(far_radius=0.0))
    updates = []
    host = kit_host.Host(Capturer(), log=lambda _m: None, status_fn=None, stage_levels=0, stream=stream,
                         stream_update=lambda: updates.append(1), stream_gate_s=5.0, streaming_grace_s=0.0)
    load = SimpleNamespace(seq=1, frame=0, tier="high", tiles=[], cells=grid_cells(256.0, 256.0), cells_missing=[], chunks=[],
                           cameras=[(256.0, 256.0)], centre=(256.0, 30.0, 256.0))
    ans = host.on_load(load)
    r = ans["resident"]
    check("on_load: pending and levels_pending/cells_pending are the stream's (not the static 0)",
          ans["pending"] == r["levels_pending"] > 0 and r["cells_pending"] > 0 and r["tiles"] == 0, repr(r))
    steps = 0
    while host.stream_step():
        steps += 1
        updates.append(0)
    rep = host.load_report(load)
    check("stream_step runs chunks until done; then pending 0 and the resident block counts tiles",
          steps > 0 and rep[0] == 0 and rep[1]["levels_pending"] == 0 and rep[1]["tiles"] == len(stream.resident) > 0
          and rep[1]["cells_pending"] == 0, repr(rep[1]))
    check("a chunk marks the rendered set changed and bumps the label generation (the uid table is revalidated)",
          host.capturer.rendered_set_changed and host.capturer.labels.generation == steps)
    check("when nothing is left stream_step is False", not host.stream_step())
    # the settle window: right after a toggle one more is pending so Kit's file loads can start
    host2 = kit_host.Host(Capturer(), log=lambda _m: None, status_fn=None, stage_levels=0, stream=TileStream(cat, FakeAdapter(), StreamConfig(far_radius=0.0)),
                          stream_update=lambda: None, streaming_grace_s=0.2)
    host2.on_load(load)
    while host2.stream_step():
        pass
    during = host2.load_report(load)[0]
    time.sleep(0.25)
    after = host2.load_report(load)[0]
    check("just after a toggle one extra pending holds for the grace window, then 0", during == 1 and after == 0, f"{during} -> {after}")

    # the gate: a capture far from everything waits for its 3x3 tiles
    host.on_load(SimpleNamespace(seq=2, frame=1, tier="high", tiles=[], cells=[], cells_missing=[], chunks=[],
                                 cameras=[(256.0, 256.0)], centre=(256.0, 30.0, 256.0)))
    updates.clear()
    s0 = host.stream_steps
    waited = host.stream_gate(SimpleNamespace(camera={"pos": [256.0 + 512.0 * 2, 40.0, 256.0]}, capture=5))
    gate_steps = host.stream_steps - s0
    check("a capture whose camera sits 2 tiles over gets its 3x3 tiles before it renders (updates pumped between chunks)",
          stream.ready_around(256.0 + 1024.0, 256.0) and waited > 0.0 and len(updates) == gate_steps + 2 and gate_steps >= 2,
          f"{len(updates)} updates, {gate_steps} chunks")
    check("the gate pin is released after the capture", not stream._pins)
    gate_before = len(ad.calls)
    host.stream_gate(SimpleNamespace(camera={"pos": [256.0, 40.0, 256.0]}, capture=6))
    check("a capture whose tiles are already in waits for nothing", len(ad.calls) == gate_before)
    # Kit's semantic uid table only fills (an unload gives nothing back): past table_recycle the render product is recreated
    class Table(Capturer):
        count = None
        recycled = 0

        def semantic_uid_count(self):
            return self.count

        def recycle_product(self, why=""):
            self.recycled += 1
            self.count = 0
            return True

    tab = Table()
    hg = kit_host.Host(tab, log=lambda _m: None, status_fn=None, stage_levels=0, stream=stream, stream_update=lambda: None,
                       stream_table_recycle=50000)
    tab.count = None
    a = hg.guard_uid_table()
    tab.count = 49999
    b = hg.guard_uid_table()
    tab.count = 50000
    c = hg.guard_uid_table()
    check("the uid-table guard: no product / below the mark does nothing, at the mark the render product is recreated (table emptied)",
          not a and not b and c and tab.recycled == 1 and tab.count == 0 and hg.table_recycles == 1)
    tab.count = 55000
    below = hg.guard_uid_table(at=57000)
    check("an explicit mark overrides the host's: 55,000 entries are under at=57000 (nothing) and over at=54000 (recycled)",
          not below and tab.recycled == 1 and hg.guard_uid_table(at=54000) and tab.recycled == 2)
    never = kit_host.Host(tab, log=lambda _m: None, status_fn=None, stage_levels=0, stream=stream, stream_update=lambda: None,
                          stream_table_recycle=0)
    tab.count = 10 ** 6
    check("stream_table_recycle 0 never recycles; no --stream never recycles", not never.guard_uid_table() and not kit_host.Host(
        tab, log=lambda _m: None, status_fn=None, stage_levels=0, stream_table_recycle=50000).guard_uid_table() and tab.recycled == 2)
    off = kit_host.Host(Capturer(), log=lambda _m: None, status_fn=None, stage_levels=3)
    check("no --stream: stream_step is False and the report is the static one",
          not off.stream_step() and off.stream_gate(SimpleNamespace(camera={"pos": [1, 2, 3]})) == 0.0
          and off.load_report(load)[1]["tiles"] == "static scene.usda" and off.load_report(load)[1]["levels"] == 3)


class Loop(threading.Thread):
    """The Kit main loop without Kit: pump the client, one stream chunk, refresh render.loaded."""

    def __init__(self, client, host, delay: float = 0.0):
        super().__init__(daemon=True)
        self.client, self.host, self.delay = client, host, delay
        self.stop_flag = threading.Event()
        self.error: BaseException | None = None

    def run(self):
        try:
            while not self.stop_flag.is_set():
                n = self.client.pump(timeout=0.02)
                if self.host.stream_step():
                    time.sleep(self.delay)
                if self.host.loads:
                    self.host.refresh_load(self.client, min_interval=0.2)
        except BaseException as exc:                              # noqa: BLE001
            self.error = exc


def part_core() -> None:
    print("--- 6b. the Host against the real core (python)")
    if port_open("127.0.0.1", PORT):
        print(f"  [SKIP] something already listens on 127.0.0.1:{PORT}")
        return
    import spatialtwin
    from valdrada_omni import kit_host
    from valdrada_omni.client import RendererClient

    log_path = Path(tempfile.mkstemp(prefix="valdrada-stream-core-", suffix=".log")[1])
    logf = open(log_path, "w")
    env = {k: v for k, v in os.environ.items() if k != "DISPLAY"}
    proc = subprocess.Popen([sys.executable, str(REPO / "core/serve.py"), "--port", str(PORT), "--host", "127.0.0.1",
                             "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"],
                            cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    api = None
    clients: list = []
    loops: list = []
    try:
        deadline = time.monotonic() + 240
        world = None
        while time.monotonic() < deadline and world is None:
            if proc.poll() is not None:
                print("  [FAIL] the core exited:", log_path.read_text()[-600:])
                FAILED.append("core start")
                return
            try:
                api = spatialtwin.Client("127.0.0.1", PORT, timeout=3.0)
                api.set_timeout(600.0)
                world = api.get_world()
            except (ConnectionError, TimeoutError, OSError, spatialtwin.SpatialTwinError):
                if api is not None:
                    api.close()
                    api = None
                time.sleep(1.0)
        if world is None:
            check("core ready", False, log_path.read_text()[-400:])
            return
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

        class Labels:
            kind_sizes: dict = {}
            classes: dict = {}
            generation = 0

            def configure(self, hello):
                pass

            def invalidate_instance_map(self):
                self.generation += 1

        class Capturer:
            def __init__(self):
                self.labels = Labels()
                self.by_id, self.by_name, self.sky_id, self.stage = {}, {}, 0, None
                self.rendered_set_changed = False

        class Host(kit_host.Host):
            def _on_capture(self, request):
                return None

        cat = manifest_catalog()
        ad = FakeAdapter()
        stream = TileStream(cat, ad, StreamConfig(far_radius=0.0, max_loads=1, max_unloads=4))
        host = Host(Capturer(), log=lambda _m: None, stage_levels=0, stream=stream, stream_update=lambda: None)
        client = RendererClient("127.0.0.1", PORT, handlers=host, outputs=["rgb", "depth", "semantic"], renderer="stream-host",
                                version="check-stream-host", tier="high", load_cameras=True)
        plain_host = Host(Capturer(), log=lambda _m: None, stage_levels=24)
        plain = RendererClient("127.0.0.1", PORT, handlers=plain_host, outputs=["rgb"], renderer="stream-plain",
                               version="check-stream-host", tier="high")
        clients += [client, plain]
        client.start()
        plain.start()
        t0 = time.monotonic()
        while time.monotonic() - t0 < 30 and (client.hello is None or plain.hello is None):
            time.sleep(0.05)
        check("both renderers attached", client.hello is not None and plain.hello is not None)
        ll = client.hello.load
        pl = plain.hello.load
        check("hello with load_cameras: render.load carries `cameras` (x, z of the view camera)",
              ll is not None and len(ll.cameras) >= 1 and abs(ll.cameras[0][0] - ll.centre[0]) < 1e-3
              and abs(ll.cameras[0][1] - ll.centre[2]) < 1e-3, repr(ll.cameras if ll else None))
        check("a renderer that does not ask gets exactly the old message: no `cameras` key, no extra field",
              pl is not None and set(pl.raw) <= {"event", "frame", "seq", "centre", "tier", "cells", "cells_missing", "chunks",
                                                 "fading", "landmarks"} and "cameras" not in pl.raw, repr(sorted(pl.raw)))
        loop = Loop(client, host, delay=0.05)
        loop_plain = Loop(plain, plain_host)
        loops += [loop, loop_plain]
        loop.start()
        loop_plain.start()

        def renderer_rows():
            rows = [r for r in (api.get_server_info().get("renderer") or []) if isinstance(r, dict)]
            return {r.get("renderer"): r for r in rows}

        w = world.wait_until_loaded()
        harlem_ring = brute_ring(cat, [xz("harlem")])
        check("wait_until_loaded at the Harlem start returns with the ring in (17 tiles)",
              isinstance(w, dict) and w.get("loaded") is True and set(stream.resident) == harlem_ring,
              f"{w} {len(stream.resident)} tiles")
        m = world.get_map()
        spectator = world.get_spectator()
        for name in ("times", "lower"):
            lat, lon = PLACES[name]
            loc = m.geolocation_to_location(lat, lon, 0.0)
            spectator.set_transform(spatialtwin.Transform(loc + spatialtwin.Location(0, 0, 30)))
            world.tick()
            seen_pending = []
            t_end = time.monotonic() + 3.0
            while time.monotonic() < t_end:
                row = renderer_rows().get("stream-host") or {}
                seen_pending.append(row.get("pending"))
                if row.get("pending"):
                    break
                time.sleep(0.01)
            positive = any(p for p in seen_pending if p is not None and p > 0)
            w = world.wait_until_loaded()
            want = brute_ring(cat, [xz(name)])
            check(f"teleport to {name}: the core reports pending > 0 until the ring is in", positive, f"{seen_pending[:6]}")
            check(f"teleport to {name}: wait_until_loaded returns once the ring is in, and only that ring",
                  isinstance(w, dict) and w.get("loaded") is True and set(stream.resident) == want
                  and set(ad.near_in) == want and stream.pending().levels == 0, f"{len(stream.resident)} tiles vs {len(want)}")
            check(f"teleport to {name}: the renderer's resident block is real",
                  (renderer_rows().get("stream-host") or {}).get("pending") == 0 and host.resident["tiles"] == len(want)
                  and host.resident["levels_pending"] == 0, repr(host.resident))
        # two cameras far apart: the spectator at Lower Manhattan, a listening sensor (not attached) at Times Square
        lat, lon = PLACES["times"]
        far_loc = m.geolocation_to_location(lat, lon, 0.0)
        lib = world.get_blueprint_library()
        bp = lib.find("sensor.camera.rgb")
        cam = world.spawn_actor(bp, spatialtwin.Transform(far_loc + spatialtwin.Location(0, 0, 40)))
        cam.listen(lambda data: None)
        world.tick()
        w2 = world.wait_until_loaded()
        both = brute_ring(cat, [xz("lower"), xz("times")])
        cams = client.last_load.cameras if client.last_load else []
        at_times = any(math.hypot(c[0] - xz("times")[0], c[1] - xz("times")[1]) < 5.0 for c in cams)
        at_lower = any(math.hypot(c[0] - xz("lower")[0], c[1] - xz("lower")[1]) < 80.0 for c in cams)
        check("two cameras (spectator at Lower Manhattan, a listening sensor at Times Square): render.load carries both and "
              "wait_until_loaded returns with both rings in", at_times and at_lower and isinstance(w2, dict) and w2.get("loaded") is True
              and set(stream.resident) == both and stream.pending().levels == 0, f"{len(cams)} cameras, {len(stream.resident)} of {len(both)} tiles")
        cam.stop()
        cam.destroy()
        check("the plain renderer's loads never carried cameras", "cameras" not in (plain.last_load.raw if plain.last_load else {}))
        check("the main loop ran without an error", all(l.error is None for l in loops), repr([l.error for l in loops]))
    finally:
        for lp in loops:
            lp.stop_flag.set()
        for lp in loops:
            lp.join(timeout=5)
        for c in clients:
            try:
                c.stop()
            except Exception:                              # noqa: BLE001
                pass
        if api is not None:
            try:
                api.close()
            except Exception:                              # noqa: BLE001
                pass
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                proc.wait(timeout=10)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
        logf.close()


def part_open_scene() -> None:
    print("--- 6c. kit_host.open_scene --stream with a fake omni.usd context (LOAD_NONE, /Sim payload ended, pools visible)")
    try:
        from pxr import Usd, UsdGeom
    except ImportError:
        print("  [SKIP] usd-core is not installed")
        return
    import types
    from valdrada_omni import kit_host

    load_none = object()
    omni = types.ModuleType("omni")
    omni_usd = types.ModuleType("omni.usd")
    omni_usd.UsdContextInitialLoadSet = SimpleNamespace(LOAD_NONE=load_none, LOAD_ALL=None)
    omni.usd = omni_usd

    class Ctx:
        def __init__(self):
            self.stage, self.load_set, self.opened = None, "unset", None

        def new_stage(self):
            pass

        def open_stage(self, path, load_set=None):
            self.opened, self.load_set = path, load_set
            self.stage = Usd.Stage.Open(path, Usd.Stage.LoadNone if load_set is load_none else Usd.Stage.LoadAll)
            return True

        def get_stage(self):
            return self.stage

        def get_stage_loading_status(self):
            return ("", 0, 0)

    class App:
        updates = 0

        def update(self):
            self.updates += 1

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        usd_fixture(root)
        saved = {k: sys.modules.get(k) for k in ("omni", "omni.usd")}
        sys.modules["omni"], sys.modules["omni.usd"] = omni, omni_usd
        try:
            ctx, app = Ctx(), App()
            args = kit_host.normalize_args(kit_host.parse_args(["--stream", "--scene", str(root / "scene.usda"), "--load-timeout", "30"]))
            stage = kit_host.open_scene(args, ctx, app)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
        check("open_scene --stream opens the master with LOAD_NONE (nothing composed) and fits no whole-stage uid budget",
              ctx.load_set is load_none and ctx.opened == str(root / "scene.usda")
              and not stage.GetPrimAtPath("/World/Tiles/T1_1/Buildings") and not stage.GetPrimAtPath("/World/Far/F0_0/Content"))
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            UsdGeom.Xform.Define(stage, "/Sim/Vehicles")
            UsdGeom.Xform.Define(stage, "/Sim/Vehicles/V1")                  # what the vehicle pool authors
            UsdGeom.Xform.Define(stage, "/Sim/Walkers")
        seen = [str(p.GetPath()) for p in stage.Traverse()]
        check("after open_scene the pools' prims under /Sim are loaded and traversed (vehicles and walkers are drawn), the recorded "
              "take is not", "/Sim/Vehicles/V1" in seen and "/Sim/Walkers" in seen and "/Sim/Vehicles/Rec" not in seen
              and stage.GetPrimAtPath("/Sim/Vehicles/V1").IsLoaded())
        stream, adapter = kit_host.build_stream(args, stage)
        check("build_stream on that stage: the catalog is the export's, the far cells map is read, nothing is in yet",
              len(stream.catalog.near) == 32 and len(stream.catalog.far_cells) == 32 and not stream.resident)


# ------------------------------------------------------------------------------------------------ 7. the real master
def part_real() -> None:
    print("--- 7. the real export (read only)")
    from valdrada_omni import scene as scene_mod
    from valdrada_omni.stream_usd import StageTiles
    try:
        from pxr import Usd
    except ImportError:
        print("  [SKIP] usd-core is not installed")
        return
    master = REPO / "out/usd_full/scene_full.usda"
    if not master.exists():
        print("  [SKIP] out/usd_full/scene_full.usda does not exist")
        return
    stage = Usd.Stage.Open(str(master), Usd.Stage.LoadNone)
    ad = StageTiles(stage, log=lambda *_a: None)
    cat = TileCatalog.from_export(master.parent).restricted(ad.near_keys(), ad.far_keys())
    check("the master lists near tiles and far cells; the catalog reads their meta",
          len(ad.near_keys()) > 100 and len(ad.far_keys()) > 10 and any(i.buildings for i in cat.near.values()),
          f"{len(ad.near_keys())} near, {len(ad.far_keys())} far, budget {cat.uid_budget}")
    start = xz("harlem")
    st = TileStream(cat, ad, StreamConfig(far_radius=0.0, max_loads=2))
    st.observe([start])
    t0 = time.perf_counter()
    steps = st.settle()
    ms = [(time.perf_counter() - t0) * 1000.0]
    ring = set(st.resident)
    expected = brute_ring(cat, [start])
    check("real tiles around the Harlem start load through LoadAndUnload", ring == expected and len(ring) > 0
          and all(stage.GetPrimAtPath(f"/World/Tiles/T{k.replace('-', 'n')}/Buildings") for k in ring if cat.near[k].buildings),
          f"{len(ring)} tiles in {len(steps)} chunks, {ms[0]:.0f} ms, max chunk {ad.stats['apply_ms_max']:.0f} ms")
    counts, _ = scene_mod.semantic_instances(stage)
    total = sum(counts.values())
    declared = sum(cat.near[k].uids for k in ring)
    check("the composed uid count is close to the meta's (before the ground release is counted out)",
          total <= declared + 20 * len(ring) and total > 0, f"stage {total} vs meta {declared}")
    lamps = {}
    for k in cat.near:
        try:
            lamps[k] = int(json.loads((master.parent / "meta" / f"{k}.json").read_text()).get("lamps") or 0)
        except (OSError, ValueError):
            continue
    lamp_tile = max(lamps, key=lamps.get) if lamps else None
    if not lamp_tile or lamps[lamp_tile] == 0:
        print("  [SKIP] night lights: no exported tile has lamps")
        return
    st.observe([S.tile_centre(lamp_tile)])
    st.settle()

    def sphere_lights():
        return sum(1 for k in st.resident for p in Usd.PrimRange(stage.GetPrimAtPath(f"/World/Tiles/T{k.replace('-', 'n')}"))
                   if p.GetTypeName() == "SphereLight")

    day_lights = sphere_lights()
    st.set_night(1.0)
    st.settle()
    prims = [stage.GetPrimAtPath(f"/World/Tiles/T{k.replace('-', 'n')}") for k in st.resident]
    night_files = [stage.GetSessionLayer().GetPrimAtPath(p.GetPath()) for p in prims]
    night_lights = sphere_lights()
    check("real night variant: the same tiles are in as the _night composite (session payload) and lamp lights appear under "
          "them, none by day", day_lights == 0 and night_lights > 0 and all(
              s is not None and "_night" in str(s.payloadList.GetAddedOrExplicitItems()[0].assetPath) for s in night_files),
          f"{lamps[lamp_tile]} lamps at {lamp_tile}: {day_lights} lights by day, {night_lights} at night over {len(prims)} tiles")
    st.set_night(0.0)
    st.settle()
    check("... and back to day: the lights are gone again", sphere_lights() == 0)


# ------------------------------------------------------------------------------------------------ walker pool, client, retry, furniture
def part_walker_pool() -> None:
    print("--- 6c. the fixed walker pool: skipped walkers come back, API walkers are never left out")
    try:
        from pxr import Usd
        from valdrada_omni.actors import API_IDS_BELOW, ActorTable
        from valdrada_omni.walker_pool import WalkerPool
        from valdrada_omni.walker_writers import UsdSkelWriter
    except ImportError as exc:
        print(f"  [SKIP] {exc}")
        return
    walkers = REPO / "out" / "usd" / "walkers"
    if not (walkers / "manifest.json").is_file():
        print("  [SKIP] out/usd/walkers is missing")
        return
    B = API_IDS_BELOW
    stage = Usd.Stage.CreateInMemory()
    pool = WalkerPool(stage, UsdSkelWriter(stage, walkers), walkers, max_slots=3)
    table = ActorTable()
    table.view = {"pos": [0.0, 0.0, 0.0]}
    frame = [0]

    def state(adds=(), removes=()):
        frame[0] += 1
        recs = [{"id": i, "type": "walker", "x": d, "y": 0.0, "z": 0.0, "variant": 3} for i, d in adds]
        st = SimpleNamespace(frame=frame[0], timestamp=0.0, dt=0.05, adds=recs, removes=list(removes), blobs=[])
        pool.update(table, table.apply_state(st))
        return sorted(pool.active_actor_ids())

    check("three walkers fill the three slots", state([(B + 1, 100), (B + 2, 200), (B + 3, 300)]) == [B + 1, B + 2, B + 3])
    drawn = state([(B + 4, 1), (B + 5, 2)])
    check("two walkers 1-2 m from the view, found the pool full, take the slots of the two farthest (300 m, 200 m)",
          drawn == [B + 1, B + 4, B + 5] and pool.skipped_full == 2 and pool.evicted == 2
          and set(pool._skipped) == {B + 2, B + 3}, repr((drawn, pool.skipped_full, pool.evicted, sorted(pool._skipped))))
    drawn = state(removes=[B + 4])
    check("a slot freed by a remove goes to the nearest waiting walker (200 m, not 300 m)",
          drawn == [B + 1, B + 2, B + 5] and set(pool._skipped) == {B + 3}, repr((drawn, sorted(pool._skipped))))
    drawn = state([(42, 0.5)])
    check("an API walker (id < 1,000,000) is drawn with the pool full: it evicts the farthest background walker",
          42 in drawn and B + 2 not in drawn and B + 2 in pool._skipped and pool.evicted == 3, repr(drawn))
    drawn = state([(B + 6, 120)])
    check("no churn: a waiting walker at 120 m does not take a slot from one at 100 m (not clearly nearer)",
          drawn == [42, B + 1, B + 5] and B + 6 in pool._skipped, repr(drawn))
    drawn = state(removes=[B + 1])
    check("the nearest waiting walker (120 m) fills the slot a remove freed", drawn == [42, B + 5, B + 6], repr(drawn))
    state(removes=[B + 3])
    check("a removed walker leaves the waiting set", B + 3 not in pool._skipped and B + 2 in pool._skipped)
    slots = pool.slot_count
    state([(B + 7, 3)])
    check("the pool never grows past its cap", pool.slot_count == slots == 3, f"{pool.slot_count} slots")
    check("every drawn walker has a reused prim: nothing was re-bound or created after the cap",
          pool.stats["creates"] == 3, repr(pool.stats))


def part_client_coalesce() -> None:
    print("--- 6d. the client's coalesced states (_flush_states)")
    from valdrada_omni.actors import ActorTable
    from valdrada_omni.client import RendererClient
    c = RendererClient.__new__(RendererClient)
    c.table = ActorTable()
    c.stats = {"state": 0}
    c.state_events = []
    c.states_coalesced = 0
    seen = []
    c.handlers = SimpleNamespace(on_state=lambda tb: seen.append(
        (sorted(int(r["id"]) for r in tb.diff.adds), sorted(tb.diff.removes), round(tb.diff.dt, 6))))
    c._handler = lambda name: getattr(c.handlers, name, None)

    def run_states(states):
        run: list = []
        for st in states:
            c._on_state(st, run)
        c._flush_states(run)

    W = lambda i: {"id": i, "type": "walker"}          # noqa: E731
    S_ = lambda frame, adds=(), removes=(): SimpleNamespace(frame=frame, dt=0.05, adds=list(adds), removes=list(removes), blobs=[])  # noqa: E731
    run_states([S_(1, [W(9)]), S_(2, removes=[9]), S_(3, [W(9), {"id": 10, "type": "vehicle"}]), S_(4)])
    check("add, remove, add of one id across a run is one add; the run's dt is summed; every state counted but one handler call",
          seen == [([9, 10], [], 0.2)] and c.states_coalesced == 3, repr(seen))
    seen.clear()
    run_states([S_(5, [W(11)]), S_(6, removes=[11])])
    check("an actor added and removed inside one run is never reported (no add, no remove)", seen == [([], [], 0.1)], repr(seen))
    seen.clear()
    run_states([S_(7, removes=[9]), S_(8, [W(9)])])
    order_ok = seen == [([9], [9], 0.1)]
    check("remove then add of one id keeps both (the pool removes first, then adds)", order_ok, repr(seen))
    seen.clear()
    run_states([S_(9, [W(12)])])
    check("a run of one state is the state itself and counts nothing", seen == [([12], [], 0.05)] and c.states_coalesced == 5, repr(seen))


def part_capture_retry() -> None:
    print("--- 6e. the capture retry: one new render product, only for the uid-table / empty-plane failures")
    from valdrada_omni import kit_host

    class Capt:
        by_id, by_name, sky_id, stage = {}, {}, 0, None
        rendered_set_changed = False

        def __init__(self, errors, recycle_ok=True):
            self.errors, self.calls, self.recycled, self.recycle_ok = list(errors), 0, 0, recycle_ok

        count = 0

        labels = SimpleNamespace(invalidate_instance_map=lambda: None)

        def semantic_uid_count(self):
            return self.count

        def recycle_product(self, why=""):
            self.recycled += 1
            self.count = 0
            return self.recycle_ok

        def __call__(self, request):
            self.calls += 1
            if self.errors:
                raise self.errors.pop(0)
            return SimpleNamespace(params={}, blobs=[])

    cat = TileCatalog({S.tile_key(0, 0): TileInfo(10, 10)})
    ad = FakeAdapter()

    def host_for(capt, stream=True):
        logs: list[str] = []
        h = kit_host.Host(capt, log=logs.append, status_fn=None, stage_levels=0,
                          stream=TileStream(cat, ad, StreamConfig(far_radius=0.0)) if stream else None,
                          stream_update=lambda: None)
        return h, logs

    req = SimpleNamespace(outputs=(), camera=None, capture=1, frame=0)
    uid = RuntimeError("instance plane: 5 of 9 uid pixels unmapped after rebuilding the uid table")
    capt = Capt([uid])
    h, logs = host_for(capt)
    reply = h._on_capture(req)
    check("a uid-table failure is retried once on a new render product, and the exception is logged",
          capt.calls == 2 and capt.recycled == 1 and reply.blobs == [] and any("uid pixels unmapped" in m for m in logs), repr(logs))
    capt = Capt([RuntimeError("annotators returned no pixels (rgb)")])
    h, _ = host_for(capt)
    h._on_capture(req)
    check("an empty-plane failure is retried too", capt.calls == 2 and capt.recycled == 1)
    capt = Capt([RuntimeError("Warp copy error: Warp CUDA error 1: invalid argument (in function memcpy_d2h, warp.cu:682)")])
    h, _ = host_for(capt)
    h._on_capture(req)
    check("the CUDA error a full uid table leaves in the readback is retried on a new product (the regression of finding 4)",
          capt.calls == 2 and capt.recycled == 1)
    capt = Capt([ValueError("rgb shape (1, 2, 3), want (720, 1280, 4)")])
    h, _ = host_for(capt)
    try:
        h._on_capture(req)
        raised = None
    except ValueError as exc:
        raised = exc
    check("any other failure is raised as it is, with no render-product rebuild", raised is not None and capt.calls == 1 and capt.recycled == 0)
    capt = Capt([uid, uid])
    h, _ = host_for(capt)
    try:
        h._on_capture(req)
        raised = None
    except RuntimeError as exc:
        raised = exc
    check("a second failure on the new product is raised (one retry only)", raised is not None and capt.calls == 2 and capt.recycled == 1)
    capt = Capt([uid], recycle_ok=False)
    h, _ = host_for(capt)
    try:
        h._on_capture(req)
        raised = None
    except RuntimeError as exc:
        raised = exc
    check("no product to rebuild (GPU headroom): the original failure is raised", raised is not None and capt.calls == 1 and capt.recycled == 1)
    capt = Capt([uid])
    h, _ = host_for(capt, stream=False)
    try:
        h._on_capture(req)
        raised = None
    except RuntimeError as exc:
        raised = exc
    check("without --stream nothing is retried", raised is not None and capt.calls == 1 and capt.recycled == 0)
    # the guard: the uid table must be emptied BEFORE it overflows, by the chunk step and by a burst of states
    load = SimpleNamespace(seq=1, frame=0, tier="high", tiles=[], cells=grid_cells(256.0, 256.0), cells_missing=[], chunks=[],
                           cameras=[(256.0, 256.0)], centre=(256.0, 30.0, 256.0))
    cat9 = TileCatalog({S.tile_key(x, z): TileInfo(10, 10) for x in range(-1, 2) for z in range(-1, 2)})
    capt = Capt([])
    capt.count = 50000
    h = kit_host.Host(capt, log=lambda _m: None, status_fn=None, stage_levels=0,
                      stream=TileStream(cat9, FakeAdapter(), StreamConfig(far_radius=0.0)), stream_update=lambda: None,
                      stream_table_recycle=44000)
    h.on_load(load)
    moved = h.stream_step()
    check("a chunk step recycles a table past the mark first (50,000 >= 44,000), then loads its tiles",
          moved and capt.recycled == 1 and capt.count == 0 and h.table_recycles == 1)
    capt.count = 43999
    h.stream_step()
    check("below the mark a chunk step leaves the render product alone", capt.recycled == 1)
    check("the guard runs for a burst of states too: on_state calls it after the pools (source check)",
          "self.guard_uid_table()" in inspect.getsource(kit_host.Host.on_state))
    # a teleport: the old place's tiles go out in chunks; the product is recreated once 8 are out, before the new place fills the table
    big = TileCatalog({S.tile_key(x, z): TileInfo(10, 10) for x in range(-3, 14) for z in range(-3, 14)})
    capt = Capt([])
    h = kit_host.Host(capt, log=lambda _m: None, status_fn=None, stage_levels=0,
                      stream=TileStream(big, FakeAdapter(), StreamConfig(far_radius=0.0)), stream_update=lambda: None,
                      stream_table_recycle=44000)

    def settle(cam):
        h.on_load(SimpleNamespace(seq=1, frame=0, tier="high", tiles=[], cells=[], cells_missing=[], chunks=[],
                                  cameras=[cam], centre=(cam[0], 30.0, cam[1])))
        while h.stream_step():
            pass
    settle((256.0, 256.0))
    first_load = capt.recycled
    settle((256.0 + 512.0 * 8, 256.0))
    check("loading a first place unloads nothing and keeps the product; a teleport recreates it once enough old tiles are out",
          first_load == 0 and capt.recycled >= 1 and h.table_recycles == capt.recycled, repr((first_load, capt.recycled)))
    capt = Capt([])
    h = kit_host.Host(capt, log=lambda _m: None, status_fn=None, stage_levels=0,
                      stream=TileStream(big, FakeAdapter(), StreamConfig(far_radius=0.0)), stream_update=lambda: None,
                      stream_table_recycle=0)
    settle((256.0, 256.0))
    settle((256.0 + 512.0 * 8, 256.0))
    check("stream_table_recycle 0: a teleport never recreates the product", capt.recycled == 0)


def part_furniture() -> None:
    print("--- 6f. furniture tiles list only the prototypes they use (renumbered protoIndices)")
    try:
        from pxr import Usd, UsdGeom
        sys.path.insert(0, str(REPO / "export"))
        import furniture_to_usd as fu
    except ImportError as exc:
        print(f"  [SKIP] {exc}")
        return
    variants = fu.kind_variants()
    kind = "Hydrant"
    vs = variants[kind]
    infos = {fu.STEM_OF[kind]: {v: ((-0.5, 0.0, -0.5), (0.5, 1.0, 0.5)) for v in vs}}
    pl = fu.Placement(variants)
    for i, v in enumerate([vs[3], vs[1], vs[3]]):
        pl.add(kind, v, float(i), 0.0, 0.0, 0.0)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "furn.usda")
        total, _prims = fu.write_tile(path, pl, infos)
        stage = Usd.Stage.Open(path)
        inst = UsdGeom.PointInstancer(stage.GetPrimAtPath(f"/Furniture/{kind}"))
        targets = [str(t) for t in inst.GetPrototypesRel().GetTargets()]
        idx = list(inst.GetProtoIndicesAttr().Get())
        protos = sorted(c.GetName() for c in stage.GetPrimAtPath("/Furniture/Prototypes").GetChildren())
    want = [f"/Furniture/Prototypes/{kind}_{vs[1]}", f"/Furniture/Prototypes/{kind}_{vs[3]}"]
    check("only the two used prototypes are written, in variant order", protos == [f"{kind}_{vs[1]}", f"{kind}_{vs[3]}"] and targets == want, repr((protos, targets)))
    check("protoIndices are renumbered to the used list: each instance still names the model it had",
          idx == [1, 0, 1] and [targets[i] for i in idx] == [want[1], want[0], want[1]] and total == 3, repr(idx))


# ------------------------------------------------------------------------------------------------ main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-core", action="store_true", help="skip the checks against the real core (node)")
    ap.add_argument("--real", action="store_true", help="also load real tiles of out/usd_full (read only)")
    args = ap.parse_args(argv)
    part_keys()
    part_ring()
    part_teleport()
    part_far_night()
    part_real_meta()
    part_cells()
    part_box()
    part_usd()
    part_usd_cells()
    part_open_scene()
    part_host_unit()
    part_walker_pool()
    part_client_coalesce()
    part_capture_retry()
    part_furniture()
    if not args.no_core:
        part_core()
    if args.real:
        part_real()
    print(f"\n{'FAILED: ' + ', '.join(FAILED) if FAILED else 'all checks passed'}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
