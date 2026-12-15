# A recorded take through a renderer client (the Omniverse renderer, or any client of valdrada.render/0), with no
# simulation: speaks the core's side of valdrada.render/0 over TCP, sending camera, ATRK frame blocks, and StreamManager
# load sets, writing frame_NNNNN.jpg, optional _depth/depth_NNNN.png, timing.jsonl, and summary.json.

from __future__ import annotations

import asyncio
import json
import math
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import time
from typing import Any
import zlib

import numpy as np
from PIL import Image

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from core.streaming.stream import (
    StreamManager,
    normalize_cells,
    normalize_landmarks,
    normalize_lod,
    tier_params,
)
from core.tracks.format import frame_block, read_tracks
from sim.shared.math3d import Mat4, Quat, Vec3
from sim.sim.fleet24 import KIND24


def _opt(argv: list[str], name: str, default: str | None = None) -> str | None:
    flag = "--" + name
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            return argv[i + 1]
    return default


def _flag(argv: list[str], name: str) -> bool:
    return ("--" + name) in argv


def _pyjson(t: Any) -> Any:
    if not isinstance(t, str):
        return t
    s = t.replace("'", '"')
    s = re.sub(r"\bTrue\b", "true", s)
    s = re.sub(r"\bFalse\b", "false", s)
    s = re.sub(r"\bNone\b", "null", s)
    return json.loads(s)


def _depth_png(f32_bytes: bytes, w: int, h: int) -> bytes:
    arr = np.frombuffer(f32_bytes, dtype="<f4", count=w * h).reshape((h, w))
    clamped = np.maximum(arr.astype(np.float64), 0.25)
    scaled = np.clip(np.rint(((np.log2(clamped) + 2.0) / 18.0) * 65535.0), 0, 65535).astype(">u2")
    raw_rows = np.zeros((h, 1 + w * 2), dtype=np.uint8)
    raw_rows[:, 1:] = scaled.view(np.uint8).reshape((h, w * 2))

    def chunk(ctype: bytes, data: bytes) -> bytes:
        td = ctype + data
        return struct.pack(">I", len(data)) + td + struct.pack(">I", zlib.crc32(td) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 16, 0, 0, 0, 0)
    idat = zlib.compress(raw_rows.tobytes(), level=1)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _write_jpeg_sync(file_path: str, rgba: bytes, w: int, h: int, quality: int) -> float:
    t0 = time.perf_counter()
    im = Image.frombytes("RGBA", (w, h), rgba).convert("RGB")
    im.save(file_path, "JPEG", quality=quality)
    return (time.perf_counter() - t0) * 1000.0


async def _run(argv: list[str]) -> int:
    shot = _opt(argv, "shot", "lfBroadway125") or "lfBroadway125"
    takes = Path(_opt(argv, "takes", "/data0/projectnyc_aux/cellcache/takes") or "/data0/projectnyc_aux/cellcache/takes")
    f0, f1 = (int(x) for x in (_opt(argv, "frames", "0-29") or "0-29").split("-", 1))
    pci = _opt(argv, "pci", "61") or "61"
    port = int(_opt(argv, "port", "2410") or "2410")
    out_dir = Path(_opt(argv, "out", f"/data0/projectnyc_aux/dev/v2/speed/replay/{shot}") or "").resolve()
    mode = _opt(argv, "mode", "lumen") or "lumen"
    spp = int(_opt(argv, "spp", "4") or "4")
    warm = _opt(argv, "warm", None)
    tod = _opt(argv, "time", "golden") or "golden"
    tier = _opt(argv, "tier", "cinematic") or "cinematic"
    w_px, h_px = (int(x) for x in (_opt(argv, "res", "2560x1440") or "2560x1440").split("x", 1))
    quality = int(_opt(argv, "quality", "95") or "95")
    walkers = _flag(argv, "walkers")
    oidn = (_opt(argv, "oidn") or "high") if _flag(argv, "oidn") else None
    want_depth = _flag(argv, "depth")
    temporal = float(_opt(argv, "temporal") or "0.7") if _flag(argv, "temporal") else None
    if temporal is not None and not oidn:
        print("--temporal needs --oidn", file=sys.stderr)
        return 2
    if want_depth:
        (out_dir / "_depth").mkdir(parents=True, exist_ok=True)

    cellcache = Path(os.environ.get("VALDRADA_CELLCACHE") or "/data0/projectnyc_aux/cellcache")
    t_start = time.perf_counter()
    secs = lambda: round(time.perf_counter() - t_start, 2)
    log = lambda *a: print(f"[replay {secs()}s]", *a, flush=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    tr = read_tracks(takes / shot / "tracks.atrk")
    hd = tr["header"]
    frames = tr["frames"]
    cams = json.loads((takes / shot / "harvest" / f"cam_{shot}.json").read_text(encoding="utf-8"))
    last = min(f1, len(frames) - 1, len(cams) - 1)
    log(f"{shot}: {len(frames)} frames, {len(cams)} camera rows; frames {f0}-{last}, {mode}{f' {spp} spp' if mode == 'pathtrace' else ''}, {w_px}x{h_px}")

    actor_by_id = {a["id"]: a for a in hd["actors"]}
    kinds = [{**k, "base": KIND24.get(k["kind"], {}).get("base")} for k in hd["vehicleKinds"]]
    kind_ix = {k["kind"]: i for i, k in enumerate(kinds)}
    parked = [{**p, "type": "parked", "kind_index": kind_ix.get(p["kind"], 65535)} for p in (hd.get("parked") or ())]
    parked_by_id = {p["id"]: p for p in parked}
    signals = [{"id": 3000000 + i, **s} for i, s in enumerate((hd.get("signals") or {}).get("list") or ())]

    def take_look() -> dict[str, Any]:
        hdir = takes / shot / "harvest"
        try:
            ls = json.loads((hdir / "light_static.json").read_text(encoding="utf-8"))
            lj = json.loads((hdir / "lights.json").read_text(encoding="utf-8"))
            phys = json.loads((_REPO / "core" / "phys_light.json").read_text(encoding="utf-8"))
            sun = _pyjson(ls["sun"])
            g = _pyjson(ls["grade"]) or {}
            d = [sun["pos"][i] - sun["target"][i] for i in range(3)]
            n = math.sqrt(d[0] ** 2 + d[1] ** 2 + d[2] ** 2)
            dirs = [l for l in (lj.get("lights") or ()) if l.get("type") == "DirectionalLight" and l.get("visible") is not False]
            col = sun.get("color") or [1.0, 1.0, 1.0]
            lmode = ls.get("mode") or tod
            res: dict[str, Any] = {
                "sun": {
                    "dir": [v / n for v in d],
                    "intensity": (sum(float(l.get("intensity") or 0.0) for l in dirs) or 3.0) * float(_opt(argv, "sun-k", "1") or "1"),
                    "color": [0.5 + 0.5 * c for c in col],
                },
                "film": {
                    "Expo": (phys.get("exposure") or {}).get(lmode, 1),
                    "Sat": g.get("uSat", 1),
                    "Con": g.get("uCon", 0),
                    "Blk": g.get("uBlk", 0),
                    "Wht": g.get("uWht", 1),
                    "Hi": g.get("uHi", 0),
                    "Warm": g.get("uWarm", 0),
                    "TintG": g.get("uTintG", 0),
                    "Vig": g.get("uVig", 0) + 0.22,
                    "Grain": 0 if oidn else 0.035,
                },
                "aerial": {"scale": 1.0, "start_km": 6.0},
            }
            if _opt(argv, "atmo"):
                res["atmosphere"] = json.loads(_opt(argv, "atmo") or "{}")
            if _flag(argv, "fog"):
                inscatter = [0.6, 0.7, 0.9]
                try:
                    sv = _pyjson(ls.get("skyVis"))
                    if sv and sv.get("mean"):
                        inscatter = sv["mean"]
                except Exception:
                    pass
                res["fog"] = {
                    "density": float(_opt(argv, "fog-density", str(0.010 * 0.25)) or "0.0025"),
                    "falloff": 0.12,
                    "max_opacity": 0.45,
                    "cutoff_m": 12000,
                    "inscatter": [v * 0.5 for v in inscatter],
                    "volumetric": lmode in ("golden", "day"),
                    "vol_distance_m": float(_opt(argv, "fog-radius", "350") or "350"),
                }
            return res
        except Exception as e:
            log(f"no take light ({e}): the time of day's preset")
            return {}

    classes = json.loads((_REPO / "renderer" / "semantic_classes.json").read_text(encoding="utf-8"))
    mtx = Mat4()
    P_v = Vec3()
    Q_v = Quat()
    S_v = Vec3()

    def cam_at(f: int) -> dict[str, Any]:
        c = cams[f]
        mtx.from_array(c["m"]).decompose(P_v, Q_v, S_v)
        return {
            "pos": [P_v.x, P_v.y, P_v.z],
            "quat": [Q_v.x, Q_v.y, Q_v.z, Q_v.w],
            "fov_y_deg": c["fov"],
            "aspect": w_px / h_px,
            "near": c.get("near", 0.4),
            "far": c.get("far", 20000),
        }

    lod_idx = json.loads((cellcache / "lod16" / "index.json").read_text(encoding="utf-8"))
    tiers = json.loads((_REPO / "data" / "data" / "tiers.json").read_text(encoding="utf-8")).get("tiers") or {}
    lod = normalize_lod(lod_idx)
    sm = StreamManager(
        lod=lod,
        cells=normalize_cells(json.loads((cellcache / "index.json").read_text(encoding="utf-8"))),
        landmarks=normalize_landmarks(lod_idx),
        tier=tier_params({"name": tier, **tiers[tier]} if tier in tiers else None, tier),
        finest=max(3, min(c["level"] for c in lod["chunks"])),
    )

    load_key = ""
    load_seq = 0
    ls_file = None if _flag(argv, "stream") else Path(_opt(argv, "loadset") or (takes / shot / "loadset.json"))
    ls_doc = json.loads(ls_file.read_text(encoding="utf-8")) if (ls_file is not None and ls_file.exists()) else None
    ls_frames = {int(x["f"]): x for x in (ls_doc.get("frames") or ())} if ls_doc else {}
    ls_persistent = ((ls_doc or {}).get("persistent") or {}).get("chunks") or []

    def load_for(f: int, cam: dict[str, Any], dt: float) -> dict[str, Any] | None:
        nonlocal load_key, load_seq
        e = ls_frames.get(f)
        if e is not None:
            chunks = list(dict.fromkeys([*(e.get("chunks") or ()), *ls_persistent]))
            fading = [x if isinstance(x, list) else [x, 1, 0] for x in (e.get("fading") or ())]
            key = json.dumps([e.get("cells"), chunks, [x[0] for x in fading if x[1] >= 0.5]], separators=(",", ":"))
            if key == load_key:
                return None
            load_key = key
            load_seq += 1
            return {
                "event": "render.load",
                "frame": f,
                "seq": load_seq,
                "centre": cam["pos"],
                "tier": tier,
                "cells": e.get("cells") or [],
                "cells_missing": [],
                "chunks": chunks,
                "fading": fading,
                "landmarks": ((ls_doc or {}).get("persistent") or {}).get("landmarks") or [],
            }
        out = sm.update(
            cameras=[{"x": cam["pos"][0], "y": cam["pos"][1], "z": cam["pos"][2], "fovV": cam["fov_y_deg"], "heightPx": h_px, "q": cam["quat"]}],
            dt=dt,
            resident=lambda _k: True,
        )
        chunks = []
        fading = []
        for k, a, mode_i in out["chunks"]:
            if a >= 1.0 and mode_i == 0:
                chunks.append(k)
            else:
                fading.append([k, round(a, 3), mode_i])
        key = json.dumps([out["cells"]["baked"], out["cells"]["missing"], chunks, [x[0] for x in fading if x[1] >= 0.5]], separators=(",", ":"))
        if key == load_key:
            return None
        load_key = key
        load_seq += 1
        return {
            "event": "render.load",
            "frame": f,
            "seq": load_seq,
            "centre": cam["pos"],
            "tier": tier,
            "cells": out["cells"]["baked"],
            "cells_missing": out["cells"]["missing"],
            "chunks": chunks,
            "fading": fading,
            "landmarks": out["landmarks"],
        }

    # ---- TCP link
    loop = asyncio.get_running_loop()
    client_writer: list[asyncio.StreamWriter | None] = [None]
    waiting: dict[str, asyncio.Future[Any]] = {}
    hello_fut: asyncio.Future[dict[str, Any]] = loop.create_future()
    last_loaded: dict[str, Any] = {}
    exit_code = 0

    def send(obj: dict[str, Any], blobs: list[bytes] = ()) -> None:  # type: ignore[assignment]
        w = client_writer[0]
        if w is None or w.is_closing():
            return
        body = {**obj, "blobs": len(blobs)} if blobs else obj
        js = json.dumps(body, separators=(",", ":")).encode("utf-8")
        w.write(struct.pack(">IB", len(js) + 1, 1) + js)
        for b in blobs:
            w.write(struct.pack(">IB", len(b) + 1, 2) + b)

    def handle_msg(m: dict[str, Any]) -> None:
        method = m.get("method")
        if method == "render.hello":
            if not hello_fut.done():
                hello_fut.set_result(m)
            return
        if method == "render.loaded":
            if m.get("id") is not None:
                send({"id": m["id"], "result": {"ok": True}})
            p = m.get("params") or {}
            last_loaded.clear()
            last_loaded.update(p)
            if p.get("seq") == load_seq and p.get("pending") == 0 and "load" in waiting:
                f_wait = waiting.pop("load")
                if not f_wait.done():
                    f_wait.set_result(p)
            return
        if method == "render.result":
            if m.get("id") is not None:
                send({"id": m["id"], "result": {"ok": True}})
            k = "cap" + str(m["params"]["capture"])
            if k in waiting:
                f_wait = waiting.pop(k)
                if not f_wait.done():
                    f_wait.set_result(m)

    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal exit_code
        if client_writer[0] is not None:
            writer.close()
            return
        client_writer[0] = writer
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        log("renderer connected")
        buf = bytearray()
        open_msg: dict[str, Any] | None = None
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                while len(buf) >= 5:
                    n = struct.unpack_from(">I", buf, 0)[0]
                    if len(buf) < 4 + n:
                        break
                    kind = buf[4]
                    payload = bytes(buf[5 : 4 + n])
                    del buf[: 4 + n]
                    if kind == 2:
                        if open_msg is not None:
                            open_msg["_blobs"].append(payload)
                            if len(open_msg["_blobs"]) >= open_msg["blobs"]:
                                m = open_msg
                                open_msg = None
                                handle_msg(m)
                        continue
                    m = json.loads(payload.decode("utf-8"))
                    if int(m.get("blobs") or 0) > 0:
                        m["_blobs"] = []
                        open_msg = m
                    else:
                        handle_msg(m)
        finally:
            log("renderer disconnected")
            if exit_code == 0:
                exit_code = 2
            try:
                writer.close()
            except Exception:
                pass

    async def wait_key(key: str, timeout_s: float) -> Any:
        fut: asyncio.Future[Any] = loop.create_future()
        waiting[key] = fut
        try:
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError:
            waiting.pop(key, None)
            raise RuntimeError(f"{key}: no answer in {timeout_s} s")

    srv = await asyncio.start_server(handle_client, "127.0.0.1", port)
    log(f"listening on 127.0.0.1:{port}")

    h_msg = await hello_fut
    cam0 = cam_at(f0)
    load0 = load_for(f0, cam0, 0.0)
    sim_t = hd.get("simTime") or []
    env: dict[str, Any] = {
        "time_of_day": tod,
        "night": 1 if tod == "night" else (0.55 if tod == "dusk" else hd.get("night", 0.05)),
        "rain": 0,
        "clock": sim_t[f0] if f0 < len(sim_t) else 0,
        **({} if _flag(argv, "preset-light") else take_look()),
    }
    if _flag(argv, "sky-once"):
        env["skylight_realtime"] = False
    log("env", json.dumps(env))
    send({
        "id": h_msg["id"],
        "result": {
            "protocol": "valdrada.render/0",
            "api_version": "0.1.0",
            "geo_origin": {"lat": 40.7831, "lon": -73.9712},
            "frame": f0,
            "timestamp": env["clock"],
            "classes": classes,
            "vehicle_kinds": kinds,
            "walker_variants": [],
            "train_kinds": hd.get("trainKinds") or ["r62a", "m7a", "m8"],
            "env": env,
            "view": {"pos": cam0["pos"], "quat": cam0["quat"], "fov_y_deg": cam0["fov_y_deg"], "aspect": cam0["aspect"]},
            "load": load0,
        },
    })
    t_hello = secs()
    hp = h_msg.get("params") or {}
    log(f"hello from {hp.get('renderer')} {hp.get('version') or ''}")

    timing_fh = open(out_dir / "timing.jsonl", "w", encoding="utf-8")
    known: set[int] = set()
    writes: list[asyncio.Task[float]] = []
    cap_id = 0
    t_first: float | None = None
    load_wait_s = 0.0
    pipe = max(1, int(_opt(argv, "pipeline", "1") or "1"))
    inflight: list[dict[str, Any]] = []
    last_done: float | None = None
    stop = False

    worker: subprocess.Popen[bytes] | None = None
    worker_sent = 0
    worker_done: list[dict[str, Any]] = []
    if oidn:
        rows = subprocess.check_output(["nvidia-smi", "--query-gpu=index,pci.bus_id", "--format=csv,noheader"]).decode().strip().splitlines()
        gpu_idx = "0"
        for line in rows:
            parts = [x.strip() for x in line.split(",")]
            if len(parts) >= 2 and f":{pci.lower()}:00.0" in parts[1].lower():
                gpu_idx = parts[0]
                break
        env_w = {**os.environ, "CUDA_DEVICE_ORDER": "PCI_BUS_ID", "CUDA_VISIBLE_DEVICES": gpu_idx}
        worker = subprocess.Popen(
            [sys.executable, str(_REPO / "core" / "oidn_worker.py")],
            env=env_w,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        log(f"denoiser: Open Image Denoise ({oidn}) on CUDA device {gpu_idx} (PCI {pci})")

    encode_ms: list[float] = []

    async def _save_jpg(file_path: str, rgba: bytes, w: int, h: int) -> float:
        ms = await asyncio.to_thread(_write_jpeg_sync, file_path, rgba, w, h, quality)
        encode_ms.append(ms)
        return ms

    async def finish_one() -> bool:
        nonlocal t_first, last_done, exit_code, worker_sent
        j = inflight.pop(0)
        r = await j["task"]
        now = time.perf_counter() * 1000.0
        rp = r["params"]
        if rp.get("error"):
            log(f"frame {j['f']}: {rp['error']['code']} {rp['error']['message']}")
            exit_code = 3
            return False
        file_path = str(out_dir / f"frame_{j['f']:05d}.jpg")
        if want_depth:
            db = r["_blobs"][rp["outputs"].index("depth")]
            (out_dir / "_depth" / f"depth_{j['f']:04d}.png").write_bytes(_depth_png(db, rp["width"], rp["height"]))
        if worker is not None:
            assert worker.stdin is not None and worker.stdout is not None
            hdr_d: dict[str, Any] = {"file": file_path, "w": rp["width"], "h": rp["height"], "quality": quality, "oidn": oidn}
            if temporal is not None:
                hdr_d["temporal"] = temporal
                hdr_d["cam"] = {"m": cams[j["f"]]["m"], "fov": cams[j["f"]]["fov"]}
            hdr = json.dumps(hdr_d).encode("utf-8")
            worker.stdin.write(struct.pack("<I", len(hdr)) + hdr)
            for b in r["_blobs"][:3]:
                worker.stdin.write(b)
            if temporal is not None:
                worker.stdin.write(r["_blobs"][rp["outputs"].index("depth")])
            worker.stdin.flush()
            worker_sent += 1
            while worker_sent - len(worker_done) > 4:
                line = await asyncio.to_thread(worker.stdout.readline)
                if not line:
                    break
                worker_done.append(json.loads(line.decode("utf-8")))
        else:
            writes.append(asyncio.create_task(_save_jpg(file_path, r["_blobs"][0], rp["width"], rp["height"])))
            if len(writes) > 8:
                await writes.pop(0)

        if t_first is None:
            t_first = secs()
            log(f"first frame at {t_first} s")
        frame_s = (now - (last_done if last_done is not None else j["tf"])) / 1000.0
        last_done = now
        timing_fh.write(
            json.dumps({
                "f": j["f"],
                "load_s": round(j["tl"], 3),
                "cap_s": round((now - j["tc"]) / 1000.0, 3),
                "frame_s": round(frame_s, 3),
                "renderer": rp.get("timing"),
                "add": j["add"],
            }) + "\n"
        )
        if (j["f"] - f0) % 50 == 0:
            log(f"frame {j['f']}: {(now - j['tc']) / 1000.0:.3f} s capture, {j['tl']:.2f} s load")
        return True

    fps_val = hd.get("fps") or 30
    for f in range(f0, last + 1):
        if stop:
            break
        tf = time.perf_counter() * 1000.0
        cam = cam_at(f)
        ld = load0 if f == f0 else load_for(f, cam, 1.0 / fps_val)
        tl = 0.0
        if ld is not None:
            while inflight and not stop:
                stop = not (await finish_one())
            if stop:
                break
            if f != f0:
                send(ld)
            t_l = time.perf_counter() * 1000.0
            if not (last_loaded.get("seq") == load_seq and last_loaded.get("pending") == 0):
                await wait_key("load", 900.0)
            tl = (time.perf_counter() * 1000.0 - t_l) / 1000.0
            load_wait_s += tl

        F = frames[f]
        fb = {"veh": F["veh"], "walk": F["walk"] if walkers else [], "sig": F["sig"], "train": F["train"]}
        ids: set[int] = set()
        for v in fb["veh"]:
            ids.add(v["id"])
        for w_item in fb["walk"]:
            ids.add(w_item["id"])
        for t_item in fb["train"]:
            ids.add(t_item["id"])
        ids.update(parked_by_id.keys())
        add = []
        remove = []
        for aid in ids:
            if aid not in known:
                known.add(aid)
                add.append(parked_by_id.get(aid) or actor_by_id.get(aid) or {"id": aid, "type": "vehicle"})
        for aid in list(known):
            if aid not in ids:
                known.discard(aid)
                remove.append(aid)
        ts = sim_t[f] if f < len(sim_t) else f / 30.0
        st: dict[str, Any] = {
            "event": "render.state",
            "frame": f,
            "timestamp": ts,
            "dt": 0.0 if f == f0 else 1.0 / fps_val,
            "env": {**env, "clock": ts},
            "view": {"pos": cam["pos"], "quat": cam["quat"], "fov_y_deg": cam["fov_y_deg"], "aspect": cam["aspect"]},
            "actors": {"add": add, "remove": remove},
        }
        if f == f0:
            st["signals"] = [{"id": s["id"], "key": s["key"], "x": s["x"], "z": s["z"]} for s in signals]
        send(st, [frame_block(fb)])

        cap_id += 1
        cid = cap_id
        outputs = [*(["rgb", "albedo", "normal"] if oidn else ["rgb"]), *(["depth"] if (want_depth or temporal is not None) else [])]
        cap_msg: dict[str, Any] = {
            "event": "render.capture",
            "frame": f,
            "timestamp": ts,
            "capture": cid,
            "primary": True,
            "sensors": [1],
            "outputs": outputs,
            "width": w_px,
            "height": h_px,
            "fov": 0,
            "camera": cam,
            "exposure": {"mode": "manual", "compensation": float(_opt(argv, "ev", "0") or "0")},
            "mode": mode,
            "spp": spp,
            "burst": not _flag(argv, "no-burst"),
            "denoise": (not oidn) and (not _flag(argv, "no-denoise")),
        }
        if warm is not None:
            cap_msg["warm"] = int(warm)
        tc = time.perf_counter() * 1000.0
        send(cap_msg)
        inflight.append({"f": f, "tf": tf, "tl": tl, "tc": tc, "add": len(add), "task": asyncio.create_task(wait_key("cap" + str(cid), 600.0))})
        while len(inflight) >= pipe and not stop:
            stop = not (await finish_one())

    while inflight and not stop:
        stop = not (await finish_one())
    if worker is not None:
        assert worker.stdin is not None and worker.stdout is not None
        worker.stdin.close()
        for line in worker.stdout:
            if line.strip():
                worker_done.append(json.loads(line.decode("utf-8")))
        rc = worker.wait()
        if rc:
            log(f"denoiser exited ({rc})")
            exit_code = 4
    if writes:
        await asyncio.gather(*writes)
    timing_fh.close()

    t_end = secs()
    raw_rows = [json.loads(l) for l in (out_dir / "timing.jsonl").read_text(encoding="utf-8").strip().splitlines() if l.strip()]
    steady = [r["frame_s"] for r in raw_rows[1:]]
    renderer_ms_mean: dict[str, float] = {}
    for k in ("render_ms", "readback_ms", "convert_ms", "total_ms"):
        vals = [r["renderer"][k] for r in raw_rows[1:] if (r.get("renderer") or {}).get(k) is not None]
        if vals:
            renderer_ms_mean[k] = round(sum(vals) / len(vals), 1)

    summary = {
        "shot": shot,
        "frames": [f0, last],
        "pipeline": pipe,
        "warm": warm,
        "denoise": not _flag(argv, "no-denoise"),
        "mode": mode,
        "spp": spp if mode == "pathtrace" else None,
        "res": [w_px, h_px],
        "pci": pci,
        "hello_s": t_hello,
        "first_frame_s": t_first,
        "total_s": t_end,
        "frame_s_mean": round(sum(steady) / len(steady), 3) if steady else None,
        "frame_s_median": sorted(steady)[len(steady) // 2] if steady else None,
        "load_wait_s": round(load_wait_s, 2),
        "loads": load_seq,
        "oidn": oidn,
        "temporal": temporal,
        "ev": float(_opt(argv, "ev", "0") or "0"),
        "worker_ms_mean": (
            {k: round(sum(w_item[k] for w_item in worker_done) / len(worker_done), 1) for k in ("unpack_ms", "denoise_ms", "temporal_ms", "jpeg_ms")}
            if worker_done
            else None
        ),
        "encode_ms_mean": round(sum(encode_ms) / len(encode_ms), 1) if encode_ms else None,
        "renderer_ms_mean": renderer_ms_mean,
        "projected_2700_frames_3gpus_s": round((t_first or 0.0) + (2700.0 / 3.0) * (sum(steady) / len(steady))) if steady else None,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    log("done", json.dumps(summary))
    srv.close()
    await srv.wait_closed()
    return exit_code


def main() -> int:
    return asyncio.run(_run(sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
