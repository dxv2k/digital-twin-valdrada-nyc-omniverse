#!/usr/bin/env python3
"""Host-side checks (no Kit, no GPU) of the cull's camera union: `pools.CullHistory` and `pools._outside_all`.

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_cull_union_host.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from valdrada_omni.pools import CullHistory, _frusta, _outside_all   # noqa: E402

FAILED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILED.append(name)


def cam(i: int) -> dict:
    return {"pos": [float(i), 0.0, 0.0], "quat": [0.0, 0.0, 0.0, 1.0], "fov_y_deg": 60.0, "aspect": 1.78, "near": 0.1}


def as_list(result) -> list:
    return list(result) if isinstance(result, (list, tuple)) else [result]


def main() -> int:
    # one camera, nothing else seen: the mapping itself comes back
    h = CullHistory()
    check("a lone camera is returned as is", h.cameras(cam(0), 5) == cam(0))
    check("an unknown frame gets no history", h.cameras(cam(1), None) == cam(1))

    # three groups per frame, two frames: all of them are kept, the current one last
    h = CullHistory()
    for f in (10, 11):
        for g in range(3):
            got = as_list(h.cameras(cam(g), f))
    check("three groups over two frames: the three cameras, the current one last",
          len(got) == 3 and got[-1] == cam(2), f"{len(got)} cameras")

    # the blocker: more cameras than the cap, a camera that never moves is in its OWN list on every capture
    h = CullHistory(max_cameras=8)
    n = 12
    ok_self, ok_cap = True, True
    for f in range(20, 26):
        for g in range(n):
            got = as_list(h.cameras(cam(g), f))
            ok_self &= got[-1] == cam(g)
            ok_cap &= len(got) <= 8
    check("with 12 cameras per frame the capture's own camera is always in its union", ok_self)
    check("the union never exceeds max_cameras", ok_cap)

    # only frames {frame, frame-1} are kept
    h = CullHistory()
    for f, g in ((1, 0), (2, 1), (3, 2)):
        got = as_list(h.cameras(cam(g), f))
    check("frames older than frame-1 are dropped", cam(0) not in got and cam(1) in got and got[-1] == cam(2))

    # a frame number that goes backwards (restarted core) clears the history
    h = CullHistory()
    h.cameras(cam(0), 500)
    got = as_list(h.cameras(cam(1), 3))
    check("a frame that goes backwards clears the history", got == [cam(1)], f"{len(got)} cameras")

    # per-frame cap: a flood of distinct cameras in one frame is bounded, the current one still last
    h = CullHistory(max_cameras=4, per_frame=4)
    for g in range(40):
        got = as_list(h.cameras(cam(g), 7))
    check("a flood of cameras in one frame is bounded", len(got) <= 4 and got[-1] == cam(39)
          and len(h._frames[7]) <= 4 + 1, f"{len(got)} returned, {len(h._frames[7])} remembered")

    # geometry: the union hides exactly the spheres no camera sees
    rng = np.random.default_rng(3)
    cams = [{"pos": [0, 0, 0], "quat": [0, 0, 0, 1], "fov_y_deg": 60, "aspect": 1.78, "near": 0.1},
            {"pos": [200, 0, 0], "quat": [0, 0.7071068, 0, 0.7071068], "fov_y_deg": 75, "aspect": 1.78, "near": 0.1}]
    c = rng.uniform(-300, 300, (4000, 3))
    r = rng.uniform(1, 3, 4000)
    a = _outside_all(_frusta(cams[0]), c, r, frustum=True, distance_m=0.0)
    b = _outside_all(_frusta(cams[1]), c, r, frustum=True, distance_m=0.0)
    u = _outside_all(_frusta(cams), c, r, frustum=True, distance_m=0.0)
    check("union hidden set == intersection of the single-camera hidden sets", bool((u == (a & b)).all()))
    check("the union draws at least what each camera needs", int((~u).sum()) >= max(int((~a).sum()), int((~b).sum())))

    print(f"\nRESULT: {'all' if not FAILED else 'NOT all'} checks passed ({len(FAILED)} failed)")
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
