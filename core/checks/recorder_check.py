# The track recorder's ids against the API's pruning (core/api/render.py drops the record of every actor out of range
# after each frame): a train car that leaves the range and comes back keeps its id and has its record again.
#
#   python core/checks/recorder_check.py

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from core.tracks.recorder import TrackRecorder
from sim.shared.math3d import Object3D, PerspectiveCamera

fails = 0


def ok(cond: bool, msg: str) -> None:
    global fails
    print(f"{'ok  ' if cond else 'FAIL'} {msg}")
    if not cond:
        fails += 1


car = {
    "sv": "1", "k": 3, "i": 0, "x": 0.0, "y": 12.0, "z": 0.0,
    "yaw": 0.0, "trucks": [0.0, 0.0], "roll": 0.0, "v": 8.0,
    "kind": "r142", "num": 1, "dest": 0, "lamps": [1, 1, 0, 0],
}
W = {
    "kinds": {},
    "peds": None,
    "scene": Object3D(),
    "camera": PerspectiveCamera(),
    "traffic": {"cars": [], "pools": {}, "time": 0.0, "signals": {}, "parkedRecs": []},
    "ENV": {"time": {"value": 0.0}},
    "trains": {"carsAt": lambda _t: [car]},
}
rec = TrackRecorder(W, radius=250.0, path_pts=[[0.0, 0.0]])


def step() -> dict:
    try:
        rec.capture(1.0 / 30.0)
    except Exception as e:
        return {"err": e}
    F = rec.frames[-1]
    rec.frames.clear()
    rec.camera.clear()
    rec.simTime.clear()
    rec.lightFrames.clear()
    ids = {t["id"] for t in F["train"]}
    for aid in list(rec.actors.keys()):
        if aid not in ids:
            del rec.actors[aid]
    return F


def main() -> int:
    F1 = step()
    cid = F1.get("train", [{}])[0].get("id") if F1.get("train") else None
    ok(
        "err" not in F1 and len(F1.get("train", [])) == 1 and (rec.actors.get(cid) or {}).get("type") == "train",
        f"a train car in range recorded ({F1.get('err') or f'id {cid}'})",
    )
    car["x"] = 5000.0
    F2 = step()
    ok(
        "err" not in F2 and len(F2.get("train", [])) == 0 and cid not in rec.actors,
        f"the car out of range: no row, its record dropped ({F2.get('err') or len(F2.get('train', []))})",
    )
    car["x"] = 40.0
    F3 = step()
    ok("err" not in F3, f"the car back in range steps ({F3.get('err') or 'no error'})")
    t3 = F3.get("train", [])
    ok(
        "err" not in F3 and len(t3) > 0 and t3[0].get("id") == cid and (rec.actors.get(cid) or {}).get("type") == "train",
        f"the car back in range keeps its id and has its record ({'-' if 'err' in F3 else (t3[0].get('id') if t3 else None)})",
    )
    print(f"[recorder] {fails} failed" if fails else "[recorder] all passed")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
