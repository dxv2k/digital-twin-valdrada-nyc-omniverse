"""Actor tracks, binary ATRK v1 format (mirrors `core/tracks/format.mjs`)."""
from __future__ import annotations

import json
import struct
from typing import Any

MAGIC = 0x4B525441  # 'ATRK'
VERSION = 1
VEH_BYTES = 52
WALK_BYTES = 44
TRAIN_BYTES = 72
TRAIN_KINDS = ["r62a", "m7a", "m8"]

_HDR_STRUCT = struct.Struct("<III")
_FHEAD_STRUCT = struct.Struct("<HHHH")
_VEH_STRUCT = struct.Struct("<IfffffffffffBBH")
_WALK_STRUCT = struct.Struct("<IfffffffffBBH")
_TRAIN_STRUCT = struct.Struct("<IfffffffffffffffBBBbBBH")


def frame_block(F: dict[str, Any]) -> bytes:
    veh = F["veh"]
    walk = F["walk"]
    sig = F["sig"]
    train = F.get("train") or ()
    sig_len = len(sig)
    sig_pad = (sig_len + 3) & ~3
    size = 8 + len(veh) * VEH_BYTES + len(walk) * WALK_BYTES + sig_pad + len(train) * TRAIN_BYTES
    buf = bytearray(size)
    _FHEAD_STRUCT.pack_into(buf, 0, len(veh), len(walk), sig_len, len(train))
    o = 8
    pack_veh = _VEH_STRUCT.pack_into
    for v in veh:
        q = v["q"]
        pack_veh(
            buf,
            o,
            int(v["id"]) & 0xFFFFFFFF,
            float(v["x"]),
            float(v["y"]),
            float(v["z"]),
            float(q[0]),
            float(q[1]),
            float(q[2]),
            float(q[3]),
            float(v["v"]),
            float(v["spin"]),
            float(v["steer"]),
            float(v["bend"]),
            int(v["lamps"]) & 255,
            int(v["flags"]) & 255,
            int(v["kind"]) & 0xFFFF,
        )
        o += VEH_BYTES
    pack_walk = _WALK_STRUCT.pack_into
    for w in walk:
        amp_u8 = int(round(max(0.0, min(1.0, float(w["amp"]))) * 255.0)) & 255
        pace_u16 = int(round(max(0.0, min(6.5, float(w.get("pace", 1.0)))) * 10000.0)) & 0xFFFF
        pack_walk(
            buf,
            o,
            int(w["id"]) & 0xFFFFFFFF,
            float(w["x"]),
            float(w["y"]),
            float(w["z"]),
            float(w["yaw"]),
            float(w["v"]),
            float(w["phase"]),
            float(w["hz"]),
            float(w["sxz"]),
            float(w["sy"]),
            amp_u8,
            int(w["pose"]) & 255,
            pace_u16,
        )
        o += WALK_BYTES
    if sig_len:
        buf[o : o + sig_len] = sig
    o += sig_pad
    pack_train = _TRAIN_STRUCT.pack_into
    for t in train:
        ta = t["ta"]
        tb = t["tb"]
        pack_train(
            buf,
            o,
            int(t["id"]) & 0xFFFFFFFF,
            float(t["x"]),
            float(t["y"]),
            float(t["z"]),
            float(t["yaw"]),
            float(ta[0]),
            float(ta[1]),
            float(ta[2]),
            float(ta[3]),
            float(tb[0]),
            float(tb[1]),
            float(tb[2]),
            float(tb[3]),
            float(t["roll"]),
            float(t["doors"]),
            float(t["v"]),
            int(t["lamps"]) & 255,
            int(t["kind"]) & 255,
            int(t["flags"]) & 255,
            max(-128, min(127, int(t["side"]))),
            int(t["num"]) & 255,
            int(t["dest"]) & 255,
            0,
        )
        o += TRAIN_BYTES
    if o != size:
        raise RuntimeError(f"frame block size {o} != {size}")
    return bytes(buf)


frameBlock = frame_block


def write_tracks(file_path: str, header: dict[str, Any], frames: list[dict[str, Any]]) -> int:
    hdr = json.dumps(header, separators=(",", ":")).encode("utf-8")
    hpad = (4 - ((12 + len(hdr)) % 4)) % 4
    blocks = [frame_block(f) for f in frames]
    size = 12 + len(hdr) + hpad + 4 + 4 * len(frames) + sum(len(b) for b in blocks)
    buf = bytearray(size)
    _HDR_STRUCT.pack_into(buf, 0, MAGIC, VERSION, len(hdr) + hpad)
    o = 12
    buf[o : o + len(hdr)] = hdr
    o += len(hdr)
    if hpad:
        buf[o : o + hpad] = b" " * hpad
        o += hpad
    struct.pack_into("<I", buf, o, len(frames))
    o += 4
    table = o
    o += 4 * len(frames)
    for i, b in enumerate(blocks):
        struct.pack_into("<I", buf, table + 4 * i, o)
        buf[o : o + len(b)] = b
        o += len(b)
    if o != size:
        raise RuntimeError(f"tracks size {o} != {size}")
    with open(file_path, "wb") as fh:
        fh.write(buf)
    return size


writeTracks = write_tracks


def read_tracks(file_path: str) -> dict[str, Any]:
    with open(file_path, "rb") as fh:
        buf = fh.read()
    magic, version, hl = _HDR_STRUCT.unpack_from(buf, 0)
    if magic != MAGIC:
        raise ValueError("not an ATRK file")
    header = json.loads(buf[12 : 12 + hl].decode("utf-8"))
    o = 12 + hl
    n = struct.unpack_from("<I", buf, o)[0]
    o += 4
    frames: list[dict[str, Any]] = []
    for i in range(n):
        p = struct.unpack_from("<I", buf, o + 4 * i)[0]
        nv, nw, ns, nt = _FHEAD_STRUCT.unpack_from(buf, p)
        p += 8
        veh = []
        for _ in range(nv):
            vid, vx, vy, vz, qx, qy, qz, qw, vv, spin, steer, bend, lamps, flags, kind = _VEH_STRUCT.unpack_from(buf, p)
            p += VEH_BYTES
            veh.append({
                "id": vid, "x": vx, "y": vy, "z": vz, "q": [qx, qy, qz, qw],
                "v": vv, "spin": spin, "steer": steer, "bend": bend,
                "lamps": lamps, "flags": flags, "kind": kind,
            })
        walk = []
        for _ in range(nw):
            wid, wx, wy, wz, wyaw, wv, phase, hz, sxz, sy, amp_u8, pose, pace_u16 = _WALK_STRUCT.unpack_from(buf, p)
            p += WALK_BYTES
            walk.append({
                "id": wid, "x": wx, "y": wy, "z": wz, "yaw": wyaw, "v": wv,
                "phase": phase, "hz": hz, "sxz": sxz, "sy": sy,
                "amp": amp_u8 / 255.0, "pose": pose, "pace": pace_u16 / 10000.0,
            })
        sig = bytes(buf[p : p + ns])
        p += (ns + 3) & ~3
        train = []
        for _ in range(nt):
            (
                tid, tx, ty, tz, tyaw,
                ta0, ta1, ta2, ta3, tb0, tb1, tb2, tb3,
                roll, doors, tv, lamps, kind, flags, side, num, dest, _pad,
            ) = _TRAIN_STRUCT.unpack_from(buf, p)
            p += TRAIN_BYTES
            train.append({
                "id": tid, "x": tx, "y": ty, "z": tz, "yaw": tyaw,
                "ta": [ta0, ta1, ta2, ta3], "tb": [tb0, tb1, tb2, tb3],
                "roll": roll, "doors": doors, "v": tv, "lamps": lamps,
                "kind": kind, "flags": flags, "side": side, "num": num, "dest": dest,
            })
        frames.append({"veh": veh, "walk": walk, "sig": sig, "train": train})
    return {"version": version, "header": header, "frames": frames}


readTracks = read_tracks
