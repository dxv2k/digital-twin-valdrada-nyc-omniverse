"""Are the people of a track file where people can be?  uv run --group crowd python -m spatialos.crowd.check out/crowd/run1.atrk

Every person at every sample: inside the walkable polygon (no building, no pole, no roadway but crosswalks), the heading
against the way actually walked, and how many step onto a crosswalk while its signal is against them.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import shapely

from sim.sim.signals import walk_time_left
from spatialos.crowd import area as area_mod
from spatialos.crowd.frame import to_street
from spatialos.crowd.routes import distance, walls
from spatialos.crowd.tracks import Tracks


def main(path: str, area_path: str = "out/crowd/area.pkl") -> int:
    tracks, area = Tracks(Path(path)), area_mod.load(Path(area_path))
    shapely.prepare(area.walkable)
    tree = walls(area.walkable)
    outside = people = on = against = 0
    nearest, turn = [], []
    before: dict[int, tuple] = {}
    for i in range(0, len(tracks), 5):                        # every half second
        r = tracks.frame(i)
        uv = to_street(np.column_stack([r["x"], -r["z"]]).astype(float))
        people += len(r)
        outside += int((~shapely.contains_xy(area.walkable, *uv.T)).sum())
        nearest.append(distance(tree, uv).min())
        where = np.full(len(r), -1)
        for k, c in enumerate(area.crossings):
            if c.ew is not None:
                where[shapely.contains_xy(c.polygon, *uv.T)] = k
        t = tracks.t0 + i / tracks.fps
        for k, (pid, p, w) in enumerate(zip(r["id"].tolist(), uv, where.tolist())):
            if pid in before:
                q, old = before[pid]
                if w >= 0 and old != w:
                    on += 1
                    against += max(walk_time_left(t, area.crossings[w].ew), walk_time_left(t - 0.5, area.crossings[w].ew)) <= 0
                d = p - q
                if np.hypot(*d) > 0.3:
                    ahead = to_street([[np.sin(r["yaw"][k]), -np.cos(r["yaw"][k])], [0.0, 0.0]])
                    ahead = ahead[0] - ahead[1]
                    turn.append(abs(np.angle(complex(*ahead) / complex(*d))))
            before[pid] = p, w
    turn = np.degrees(turn)
    print(f"{people} positions of {len(before)} people: {outside} outside the walkable ground; closest to a wall {min(nearest):.2f} m")
    print(f"heading against the way walked: median {np.median(turn):.0f} deg, 95 % under {np.percentile(turn, 95):.0f} deg")
    print(f"{on} times somebody stepped onto a crosswalk, {against} against the signal")
    return 1 if outside else 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
