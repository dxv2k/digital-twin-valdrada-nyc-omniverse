# Plausibility of a take's actor tracks, from the file alone (what a renderer would replay).
#
#   python core/checks/tracks_qa.py shots/core/tuApolloSweep_s1/tracks.atrk

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from core.tracks.format import read_tracks
from sim.shared.math3d import Frustum, Mat4, PerspectiveCamera, Sphere, Vec3


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: tracks_qa.py <tracks.atrk>", file=sys.stderr)
        return 1
    file_path = argv[1]
    data = read_tracks(file_path)
    H = data["header"]
    frames = data["frames"]
    dt = float(H["dt"])
    N = len(frames)
    aspect = 16.0 / 9.0

    cams = []
    for r in H["camera"]["rows"]:
        cam = PerspectiveCamera(r[7], aspect, 0.4, 5000.0)
        cam.position.set(r[0], r[1], r[2])
        cam.quaternion.set(r[3], r[4], r[5], r[6])
        cam.update_matrix_world()
        fr = Frustum().set_from_projection_matrix(
            Mat4().multiply_matrices(cam.projection_matrix, cam.matrix_world_inverse)
        )
        cams.append((cam, fr))

    def in_view(f: int, x: float, y: float, z: float, r: float) -> bool:
        cam, fr = cams[f]
        pt = Vec3(x, y, z)
        return fr.intersects_sphere(Sphere(pt, r)) and cam.position.distance_to(pt) < 150.0

    tracks: dict[int, dict] = {}
    for f, F in enumerate(frames):
        for v in F["veh"]:
            T = tracks.get(v["id"])
            if T is None:
                T = {"type": "veh", "fr": []}
                tracks[v["id"]] = T
            T["fr"].append((f, v))
        for w in F["walk"]:
            T = tracks.get(w["id"])
            if T is None:
                T = {"type": "walk", "fr": []}
                tracks[w["id"]] = T
            T["fr"].append((f, w))

    def pct(a: list[float], p: float) -> float:
        if not a:
            return 0.0
        s = sorted(a)
        return round(s[min(len(s) - 1, math.floor(p * len(s)))], 2)

    R = {
        "veh": {
            "tracks": 0, "jumps": 0, "maxStep": 0.0, "speeds": [],
            "popsIn": 0, "popsOut": 0, "brakeToggles": 0, "blinkToggles": 0, "vehSeconds": 0.0, "gaps": 0,
        },
        "walk": {
            "tracks": 0, "jumps": 0, "maxStep": 0.0, "speeds": [],
            "popsIn": 0, "popsOut": 0, "phaseErr": [], "gaps": 0,
        },
    }
    pop_list: list[str] = []

    for aid, T in tracks.items():
        S = R[T["type"]]
        S["tracks"] += 1
        lim = 4.0 if T["type"] == "veh" else 1.0
        fr = T["fr"]
        for k in range(1, len(fr)):
            f0, a = fr[k - 1]
            f1, b = fr[k]
            if f1 != f0 + 1:
                S["gaps"] += 1
                continue
            d = math.hypot(b["x"] - a["x"], b["z"] - a["z"])
            S["maxStep"] = max(S["maxStep"], d)
            if d > lim:
                S["jumps"] += 1
            S["speeds"].append(d / dt)
            if T["type"] == "veh":
                if (a["lamps"] ^ b["lamps"]) & 4:
                    S["brakeToggles"] += 1
                if (a["lamps"] ^ b["lamps"]) & 24:
                    S["blinkToggles"] += 1
                S["vehSeconds"] += dt
            elif a["amp"] > 0.5 and b["amp"] > 0.5:
                adv = b["phase"] - a["phase"]
                adv -= math.floor(adv)
                S["phaseErr"].append(abs(adv - b["hz"] * dt))
        fa, A = fr[0]
        fb, B = fr[-1]
        r = 3.0 if T["type"] == "veh" else 1.0
        if fa > 0 and in_view(fa, A["x"], A["y"] + 1.0, A["z"], r):
            S["popsIn"] += 1
            dist = round(cams[fa][0].position.distance_to(Vec3(A["x"], A["y"], A["z"])))
            pop_list.append(f"{T['type']} {aid} appears at frame {fa} in view, {dist} m")
        if fb < N - 1 and in_view(fb, B["x"], B["y"] + 1.0, B["z"], r):
            S["popsOut"] += 1
            dist = round(cams[fb][0].position.distance_to(Vec3(B["x"], B["y"], B["z"])))
            pop_list.append(f"{T['type']} {aid} vanishes after frame {fb} in view, {dist} m")

    out = {
        "file": file_path,
        "shot": H.get("shot"),
        "seed": H.get("seed"),
        "frames": N,
        "vehicles": {
            "tracks": R["veh"]["tracks"],
            "jumps": R["veh"]["jumps"],
            "maxStepM": round(R["veh"]["maxStep"], 2),
            "speedP50": pct(R["veh"]["speeds"], 0.5),
            "speedP95": pct(R["veh"]["speeds"], 0.95),
            "speedMax": pct(R["veh"]["speeds"], 1.0),
            "popsIn": R["veh"]["popsIn"],
            "popsOut": R["veh"]["popsOut"],
            "brakeTogglesPerS": round(R["veh"]["brakeToggles"] / max(1e-9, R["veh"]["vehSeconds"]), 3),
            "blinkTogglesPerS": round(R["veh"]["blinkToggles"] / max(1e-9, R["veh"]["vehSeconds"]), 3),
            "regionGaps": R["veh"]["gaps"],
        },
        "walkers": {
            "tracks": R["walk"]["tracks"],
            "jumps": R["walk"]["jumps"],
            "maxStepM": round(R["walk"]["maxStep"], 2),
            "speedP50": pct(R["walk"]["speeds"], 0.5),
            "speedP95": pct(R["walk"]["speeds"], 0.95),
            "speedMax": pct(R["walk"]["speeds"], 1.0),
            "popsIn": R["walk"]["popsIn"],
            "popsOut": R["walk"]["popsOut"],
            "gaitPhaseErrP95": pct(R["walk"]["phaseErr"], 0.95),
            "regionGaps": R["walk"]["gaps"],
        },
        "pops": pop_list[:12],
    }
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
