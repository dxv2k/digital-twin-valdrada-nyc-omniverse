"""The scenes of the film (storyboard: docs/spatialos/demo-video.md). Which drone, station and moment a scene shows is
looked up in the run's files by the rules below, so the film follows the runs when they are made again."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from spatialos.config import load_config
from tools.demo_video.camera_path import Pose, ease
from tools.demo_video.fleet_data import BIG, SMALL, FleetTrace
from tools.demo_video.gl import Camera
from tools.demo_video.hud import BLUE, GREEN, GREY, INK, ORANGE, REFUSED, VIOLET, WARN
from tools.demo_video.render import H, W
from tools.demo_video.shots import (PALE, TIER, TOP, A, B, Frame, G, O, R, Shot, V, clock, number, paint_lines, paint_route,
                                    paint_stations, paint_traffic, tier_counts)

if TYPE_CHECKING:
    from tools.demo_video.film import Film

CHAPTERS = {
    1: ("Registration", "Every drone signs in with Spatial OS before it may fly."),
    2: ("Asking for a path", "No drone moves without a path that is its own."),
    3: ("10,000 deliveries", "Big drones fill the sub-stations, small drones reach the roofs."),
    4: ("High wind", "A weather notice comes in and paths are changed in the air."),
}
WHERE = {"midtown": (3600.0, 5900.0), "queens": (6300.0, 5200.0)}       # places the camera likes to go to, grid metres
WIDTH = 2.0 * np.tan(np.radians(20.0)) * W / H                             # of the picture per metre of distance
CLASS = ("small", "big")
HUE = (BLUE, ORANGE)


# ---- looking things up in a run --------------------------------------------------------------------------------------
@lru_cache(maxsize=None)
def config(folder: Path):
    return load_config(folder / "config.yaml")


@lru_cache(maxsize=None)
def kernel_events(folder: Path, kind: str) -> list[dict]:
    mark = f'"kind": "{kind}"'
    plain = f'"kind":"{kind}"'
    with open(folder / "events.jsonl") as f:
        return [json.loads(line) for line in f if mark in line or plain in line]


@lru_cache(maxsize=None)
def drone_of_actor(folder: Path) -> dict[int, int]:
    """Kernel actor id -> drone number: both registered the same serial."""
    serials = np.load(folder / "trace.npz")["serials"].tolist()
    number_of = {s: d for d, s in enumerate(serials)}
    return {e["actor"]: number_of[e["detail"]["serial"]] for e in kernel_events(folder, "register")}


def station_name(tr: FleetTrace, station: int) -> str:
    kind = int(tr.stations[station, 0])
    n = int(np.count_nonzero(tr.stations[:station, 0] == kind)) + 1
    return f"{'Warehouse' if kind == 0 else 'Sub-station'} {n}"


def place_name(tr: FleetTrace, name: str) -> str:
    n = int(name.rsplit("/", 1)[1])
    return station_name(tr, int(tr.pads[n, 0])) if n < len(tr.pads) else f"roof {n - len(tr.pads) + 1}"


def event(tr: FleetTrace, drone: int, kind: str, after: float, claim: int | None = None) -> dict:
    return next(e for e in tr.story(drone, after) if e["kind"] == kind and (claim is None or e["claim"] == claim))


def nearest_station(tr: FleetTrace, xy, kind: int = 1) -> int:
    d = np.hypot(tr.stations[:, 1] - xy[0], tr.stations[:, 2] - xy[1])
    return int(np.argmin(np.where(tr.stations[:, 0] == kind, d, np.inf)))


@lru_cache(maxsize=1)
def heights(folder: Path) -> np.ndarray:
    """Height of the buildings of every 20 m cell, metres."""
    return np.load(config(folder).city.static_occupancy)["top_m"]


def look_from(film: Film, points: np.ndarray, dist: float, elevation: float, prefer: float, aside: float = 0.13,
              fit: bool = False) -> Pose:
    """A pose toward the points from the side on which fewest of them are behind a building; of equals the nearest to
    `prefer` degrees. `aside`: the points stand this part of the picture's width right of the middle, beside the cards.
    `fit`: from farther away than `dist` if they do not all fit into the free part of the picture; near poses first."""
    top = heights(film.runs / "register")
    points = np.asarray(points, float).reshape(-1, 3)
    middle = points.mean(axis=0)
    u = np.linspace(0.02, 1.0, 160)[:, None, None]
    best = None
    for turn in range(0, 360, 10):
        a = np.radians(prefer + turn)
        left = np.array([np.sin(a), -np.cos(a), 0.0])
        for d in dist * 1.08 ** np.arange(20 if fit else 1):
            pose = Pose(tuple((middle + aside * d * WIDTH * left).tolist()), float(d), prefer + turn, elevation)
            if not fit:
                break
            cam = Camera.from_eye_target(pose.eye(), pose.target, pose.fov)
            x, y = np.array([cam.project(q, W, H) for q in points]).T
            if x.min() > 0.36 * W and x.max() < 0.95 * W and y.min() > 0.14 * H and y.max() < 0.86 * H:
                break
        ray = points[None] + u * (pose.eye() - points)[None]
        cell = np.clip((ray[..., :2] / 20.0).astype(int), 0, len(top) - 1)
        hidden = (top[cell[..., 0], cell[..., 1]] > ray[..., 2]).any(axis=0).mean()
        score = 10.0 * round(hidden, 2) + min(turn, 360 - turn) / 180.0 + 3.0 * np.log(d / dist), turn
        if best is None or score < best[0]:
            best = score, pose
    pose = best[1]
    az = (pose.azimuth + 180.0) % 360.0 - 180.0
    return Pose(pose.target, pose.dist, az if az <= 90.0 else az - 360.0, elevation)


def along(points: np.ndarray, n: int = 24) -> np.ndarray:
    """Points at equal steps along a route."""
    leg = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])
    s = np.linspace(0.0, leg[-1], n)
    return np.column_stack([np.interp(s, leg, points[:, k]) for k in range(3)])


# ---- blocks that several scenes use ----------------------------------------------------------------------------------
def nothing(film: Film, f: Frame) -> None:
    pass


def title(chapter: int, run: str) -> Shot:
    name, line = CHAPTERS[chapter]

    def paint(film: Film, f: Frame) -> None:
        paint_stations(f, 0.6)

    def write(film: Film, f: Frame) -> None:
        f.hud.title_card(chapter, name, line, alpha=f.fade(0.0, 0.45) * ease(f.left / 0.4))

    return Shot(0, f"{chapter} title", 3.2, run, TOP, [(0.0, 0.0), (3.2, 0.0)], paint, write, show_clock=False)


def enlarged(f: Frame, scale: float) -> list[tuple[str, tuple, str]]:
    return [("disc", GREY, f"drones drawn {scale:.0f} times larger")] if scale > 1.5 else []


STEPS = ("request", "granted", "departed", "landed")


def state_of(tr: FleetTrace, drone: int, request: dict, t: float) -> str:
    """The state of the drone on the flight that began with `request`."""
    state = "registered"
    for e in tr.story(drone, request["s"], t + 1e-6):
        if e["kind"] in STEPS:
            state = {"request": "requested", "granted": "granted", "departed": "flying", "landed": "landed"}[e["kind"]]
            if state == "landed":
                break
    return state


def drone_px(f: Frame, drone: int):
    drones, pos, _ = f.tr.at(f.t)
    i = np.nonzero(drones == drone)[0]
    if not len(i):
        return None
    xy, _ = f.view.project(pos[i] + (0.0, 0.0, 1.1 * f.scale))
    return tuple(xy[0])


def home_model(f: Frame, drone: int, pad: int, scale: float | None = None) -> None:
    """A drone that is in its rack, drawn on a pad of its station: the rack is not part of the simulated world."""
    c = int(f.tr.cls[drone])
    scale = f.scale if scale is None else scale
    p = f.tr.pads[pad, 2:5]
    f.view.drones([p + (0.0, 0.0, 0.5 * scale)], [2.2], TIER[c][None], scale, [c], shadow_z=float(p[2]))


def pads_of(tr: FleetTrace, station: int, role: int | None = None) -> np.ndarray:
    return np.nonzero((tr.pads[:, 0] == station) & ((tr.pads[:, 1] == role) if role is not None else True))[0]


def paint_pads(f: Frame, station: int, alpha: float = 1.0) -> None:
    rows = pads_of(f.tr, station)
    big = f.tr.pads[rows, 1] == 0
    for mask, color in ((big, O), (~big, B)):
        if mask.any():
            f.view.ring(f.tr.pads[rows[mask], 2:5] + (0.0, 0.0, 0.6), 8.0, color, 2.5, alpha, fill_alpha=0.18 * alpha)


# ---- 0 overview ------------------------------------------------------------------------------------------------------
def overview(film: Film) -> list[Shot]:
    tr = film.trace("delivery")
    cfg = config(film.runs / "delivery")
    n_ware, n_sub = (int(np.count_nonzero(tr.stations[:, 0] == k)) for k in (0, 1))
    size = cfg.grid.world_size_m[0]
    busy = 400.0

    def card(film: Film, f: Frame) -> None:
        f.hud.title_card("A KERNEL FOR CITY AIR", "Spatial OS", "10,000 delivery drones share the air over New York",
                         alpha=f.fade(0.0, 0.5) * ease(f.left / 0.4))

    def actors(film: Film, f: Frame) -> None:
        homes = f.fade(5.2, 1.2)
        if homes > 0:
            f.view.dots(tr.houses[:, :3], np.array([0.10, 0.55, 0.45]), 2.2, outline=None, alpha=0.8 * homes, on_top=True)
        paint_stations(f, f.fade(2.6, 0.8), kinds=(1,))
        paint_stations(f, f.fade(0.2, 0.8), kinds=(0,))

    def who(film: Film, f: Frame) -> None:
        rows = [("disc", ORANGE, f"{n_ware} warehouses: big drones load here", 0.2),
                ("ring", INK, f"{n_sub} sub-stations: small drones start here", 2.6),
                ("disc", (26, 140, 115), f"{len(tr.houses):,} homes: small drones land on the roof", 5.2)]
        for i, (kind, color, text, start) in enumerate(rows):
            f.hud.legend(660, 760 + 84 * i, [(kind, color, text)], alpha=f.fade(start, 0.6))
        f.hud.legend(660, 1048, [("fill", GREY, f"{size / 1000:.0f} × {size / 1000:.0f} km of New York")])
        f.shown |= {"warehouses": n_ware, "substations": n_sub, "homes": len(tr.houses)}

    layers = {c: [10.0 * iz + 5.0 for iz in cfg.fleet.classes[c].layers] for c in CLASS}
    side = Pose((3500.0, 5200.0, 200.0), 4300.0, -118.0, 15.0)

    def bands(film: Film, f: Frame) -> None:
        paint_stations(f, 0.9 * (1.0 - f.fade(1.0, 1.5)))
        a = f.fade(4.2, 1.2)
        for c, color in ((SMALL, B), (BIG, O)):
            z = layers[CLASS[c]]
            f.view.voxels(np.array([[0.0, 0.0, z[0] - 8.0, size, size, z[-1] + 8.0]]), color, 0.10 * a)
        paint_traffic(f)

    def band_labels(film: Film, f: Frame) -> None:
        a = f.fade(4.8, 0.8)
        for c, x in ((BIG, 2100.0), (SMALL, 2500.0)):
            z = layers[CLASS[c]]
            xy, _ = f.view.project(np.array([[x, 4300.0, sum(z) / len(z)]]))
            f.hud.label(tuple(xy[0]), [f"{CLASS[c]} drones", f"{'over the roofs' if c == BIG else 'last mile'}, {z[0]:.0f} to {z[-1]:.0f} m"], HUE[c], a,
                        dy=-70 if c == BIG else 150)
        f.hud.legend(W - 32, H - 32, [("disc", BLUE, "small drone"), ("disc", ORANGE, "big drone")], alpha=a)

    return [
        Shot(0, "0.1 title", 4.0, "delivery", TOP, [(0.0, 0.0), (4.0, 0.0)], nothing, card, show_clock=False),
        Shot(0, "0.2 who is where", 10.0, "delivery", TOP, [(0.0, 0.0), (10.0, 0.0)], actors, who, show_clock=False),
        Shot(0, "0.3 two altitude bands", 12.0, "delivery", TOP, [(0.0, busy), (12.0, busy + 24.0)], bands, band_labels,
             to=side, move=(0.4, 5.0)),
    ]


# ---- 1 registration --------------------------------------------------------------------------------------------------
def registration(film: Film) -> list[Shot]:
    run = "register"
    tr, folder = film.trace(run), film.runs / run
    cfg = config(folder)
    station = nearest_station(tr, WHERE["midtown"])
    name = station_name(tr, station)
    # one of the station's small drones that registers early, so that most of the fleet is still to come
    events = [e for e in tr.events if e["kind"] == "registered"]
    mine = [e for e in events if e["class"] == "small" and int(tr.drones[e["drone"], 1]) == station]
    hero = next(e for e in mine if e["t"] >= 2)
    d, t0 = hero["drone"], hero["t"] * tr.tick_s
    record = next(e for e in kernel_events(folder, "register") if e["detail"]["serial"] == hero["serial"])
    kind = cfg.fleet.classes[hero["class"]]
    pad = int(pads_of(tr, station, 1)[0])
    block = tr.pads[pads_of(tr, station), 2:5]
    close = look_from(film, np.concatenate([tr.pads[pad, 2:5][None], block.mean(axis=0)[None]]), 150.0, 30.0, -100.0, 0.10)
    last = max(e["t"] for e in events) * tr.tick_s
    home = tr.drones[:, 1].astype(int)
    size = np.bincount(home[1:], minlength=len(tr.stations))
    by_time = np.array([(e["t"] * tr.tick_s, home[e["drone"]]) for e in events])

    def there(film: Film, f: Frame) -> None:
        paint_stations(f, 1.0 - f.fade(2.4, 1.2))
        paint_pads(f, station, f.fade(2.4, 1.2))
        if f.pose.dist < 2500.0:
            home_model(f, d, pad)

    def there_text(film: Film, f: Frame) -> None:
        xy, _ = f.view.project(block.mean(axis=0)[None])
        f.hud.label(tuple(xy[0]), [name, "home of one drone"], BLUE, f.fade(0.2, 0.5))

    def one(film: Film, f: Frame) -> None:
        paint_pads(f, station)
        home_model(f, d, pad)

    def panel(film: Film, f: Frame) -> None:
        done = f.t >= t0 + 1e-6
        f.hud.call_panel(32, 120, f"drone {hero['serial']} → Spatial OS", "register(drone)",
                         [("serial", hero["serial"]), ("class", hero["class"]), ("home", name)],
                         status=("REGISTERED", GREEN),
                         reply=[("drone id", record["actor"]), ("may fly up to", f"{kind.ceiling_m:.0f} m"),
                                ("wind limit", f"{kind.max_wind_mps:.0f} m/s"), ("carries", f"{kind.payload} parcel")],
                         progress=f.s / 6.4)
        f.hud.state_strip(32, H - 104, "registered", alpha=f.fade(3.6, 0.5))
        xy, _ = f.view.project(tr.pads[pad, 2:5][None] + (0.0, 0.0, 1.5 * f.scale))
        f.hud.label(tuple(xy[0]), ["small drone", hero["serial"]], BLUE, f.fade(0.2))
        f.hud.legend(W - 32, H - 32, enlarged(f, f.scale))
        f.shown |= {"actor": record["actor"], "registered_event": done}

    def fleet(film: Film, f: Frame) -> None:
        now = np.bincount(by_time[by_time[:, 0] <= f.t, 1].astype(int), minlength=len(tr.stations))
        share = now / np.maximum(size, 1)
        a = f.fade(1.2, 1.0)
        paint_stations(f, a)
        for k, color in ((0, O), (1, B)):
            rows = np.nonzero((tr.stations[:, 0] == k) & (share > 0))[0]
            if len(rows):
                f.view.dots(tr.stations[rows, 1:4], color, (15.0 if k == 0 else 11.0) * np.sqrt(share[rows]), outline="white",
                            alpha=a, on_top=True)

    def fleet_text(film: Film, f: Frame) -> None:
        n = tr.counters(f.t)
        f.shown |= {"small.registered": n["small"]["registered"], "big.registered": n["big"]["registered"]}
        a = f.fade(2.6, 0.6)
        f.hud.numbers(32, 700, [("drones registered", n["all"]["registered"], INK),
                                ("small", n["small"]["registered"], BLUE), ("big", n["big"]["registered"], ORANGE)], a)

    return [
        title(1, run),
        Shot(1, "1.2 one sub-station", 5.6, run, TOP, [(0.0, 0.0), (5.6, t0)], there, there_text, to=close, move=(1.0, 5.2),
             show_clock=False),
        Shot(1, "1.3 one drone registers", 10.0, run, close, [(0.0, t0 - 0.9), (3.4, t0 - 0.9), (3.6, t0), (10.0, t0)], one, panel,
             show_clock=False),
        Shot(1, "1.4 the fleet", 13.0, run, close, [(0.0, t0), (3.0, t0 + 1.0), (11.0, last + 1.0), (13.0, last + 2.0)], fleet, fleet_text,
             to=TOP, move=(0.0, 4.2)),
    ]


# ---- 2 asking for a path ---------------------------------------------------------------------------------------------
def refusal(film: Film, run: str) -> dict:
    """A small drone whose first request is refused because of another small drone's path from the same sub-station, and
    which gets the slot offered: the clearest pair is the one with the shortest wait for the camera, close to Queens."""
    tr, folder = film.trace(run), film.runs / run
    grid = tr.voxel
    nz = int(round(config(folder).grid.world_size_m[2] / grid[2]))
    ny = int(round(config(folder).grid.world_size_m[1] / grid[1]))
    decisions = {e["claim"]: e["detail"] for e in kernel_events(folder, "claim_decision") if e["detail"]["result"] < 0}
    home = tr.drones[:, 1].astype(int)
    found = []
    for e in tr.events:
        if e["kind"] != "refused" or not e.get("offer") or not 8 <= e["offer"] <= 45 or tr.cls[e["drone"]] != SMALL:
            continue
        d, t = e["drone"], e["t"] * tr.tick_s
        story = tr.story(d, t - 5.0, t + 10.0)
        first = [x for x in story if x["kind"] == "request" and x["claim"] == e["claim"]]
        again = [x for x in story if x["kind"] == "request" and x["s"] >= t and x["claim"] != e["claim"]]
        granted = [x for x in story if x["kind"] == "granted" and again and x["claim"] == again[0]["claim"]]
        if not first or not granted or granted[0]["tries"] != 2 or not decisions.get(e["claim"], {}).get("conflicts"):
            continue
        vid, c0, c1 = decisions[e["claim"]]["conflicts"][0]
        box = np.array([vid // nz // ny, vid // nz % ny, vid % nz])
        for row in tr.claims_at(t).tolist():
            other = tr.claim_drone(row)
            if other == d or tr.cls[other] != SMALL or home[other] != home[d] or len(tr.route_points(row)) < 2:
                continue
            v = tr.volumes[tr.claims[row, 4]:tr.claims[row, 5]]
            hit = v[(v[:, :3] == box).all(axis=1) & (v[:, 3] < c1) & (v[:, 4] > c0)]
            if not len(hit):
                continue
            theirs = [x for x in tr.story(other, t - 60.0, t + 1.0) if x["kind"] == "granted" and tr.claim_row(x["claim"]) == row]
            asked = [x for x in tr.story(other, t - 60.0, t + 1.0) if x["kind"] == "request" and theirs and x["claim"] == theirs[0]["claim"]]
            if not theirs or theirs[0]["tries"] != 1 or not asked or not 4.0 <= t - theirs[0]["s"] <= 40.0:
                continue
            st = tr.stations[home[d], 1:3]
            far = min(np.hypot(*(st - np.array(w))) for w in WHERE.values())
            found.append((far / 1000.0 + (t - theirs[0]["s"]) / 20.0 + 2.0 * (box[2] < 3), dict(
                drone=d, request=first[0], refused=e, again=again[0], granted=granted[0], box=box, until=int(hit[0, 4]) * tr.tick_s,
                other=other, other_row=row, other_request=asked[0], other_granted=theirs[0], station=int(home[d]))))
    if not found:
        raise SystemExit(f"{run}: no refusal that fits the scene")
    return min(found, key=lambda x: x[0])[1]


def asking(film: Film) -> list[Shot]:
    run = "request"
    tr = film.trace(run)
    k = refusal(film, run)
    station, name = k["station"], station_name(tr, k["station"])
    a_row, b_row = k["other_row"], tr.claim_row(k["granted"]["claim"])
    both = np.concatenate([along(tr.route_points(a_row)), along(tr.route_points(b_row))])
    pose = look_from(film, both, 300.0, 44.0, -100.0, fit=True)
    ra, ga, rb = k["other_request"]["s"], k["other_granted"]["s"], k["request"]["s"]
    rg, end = k["granted"]["s"], float(tr.t[-1])
    corner = (k["box"] * tr.voxel)
    box = np.concatenate([corner, corner + tr.voxel])[None]

    def zoom(film: Film, f: Frame) -> None:
        paint_stations(f, 1.0 - f.fade(2.4, 1.2))
        paint_pads(f, station, f.fade(2.4, 1.2))
        paint_traffic(f)

    def zoom_text(film: Film, f: Frame) -> None:
        xy, _ = f.view.project(tr.stations[station, 1:4][None])
        f.hud.label(tuple(xy[0]), [name, "a drone has a parcel to deliver"], BLUE, f.fade(0.2, 0.5))

    def ask(film: Film, f: Frame) -> None:
        paint_pads(f, station)
        if f.t < ga:
            paint_route(f, a_row, PALE, 0.75 * f.fade(2.4, 0.3), 5.0, f.fade(2.4, 1.6))
        else:
            paint_route(f, a_row, B, 0.95, radius_m=tube_radius(f))
        paint_traffic(f)

    def panel(f: Frame, drone: int, request: dict, status, reply, progress: float, alpha: float = 1.0) -> None:
        route = tr.route_points(tr.claim_row(k["other_granted"]["claim"]) if drone == k["other"] else b_row)
        f.hud.call_panel(32, 120, f"drone {tr.serials[drone]} → Spatial OS", "claim(path)",
                         [("from", place_name(tr, request["from"])), ("to", place_name(tr, request["to"])),
                          ("height", f"{route[1][2]:.0f} m"), ("air blocks", number(request["n"])),
                          ("leaves at", clock(request["t0"] + int(config(tr.folder).lib.t_buf)))],
                         status=status, reply=reply, progress=progress, alpha=alpha)

    def ask_text(film: Film, f: Frame) -> None:
        g = k["other_granted"]
        panel(f, k["other"], k["other_request"], ("GRANTED", GREEN),
              [("leaves", clock(g["t_depart"])), ("lands", clock(g["t_arrive"]))], min(f.s / 4.6, 1.0) * 5.0 / 8.0
              + (0.0 if f.t < ga else ease((f.s - 5.0) / 1.2) * 3.0 / 8.0))
        f.hud.state_strip(32, H - 104, state_of(tr, k["other"], k["other_request"], f.t))
        at = drone_px(f, k["other"])
        if at:
            f.hud.label(at, [str(tr.serials[k["other"]]), "1 parcel"], BLUE, f.fade(0.2))
        mid = along(tr.route_points(a_row), 9)[5]
        xy, _ = f.view.project(mid[None])
        f.hud.label(tuple(xy[0]), ["its own path", "nobody else may enter"], GREEN, f.fade(5.6, 0.5), dx=120)
        f.hud.legend(W - 32, H - 32, enlarged(f, f.scale))

    def refuse(film: Film, f: Frame) -> None:
        paint_pads(f, station)
        paint_route(f, a_row, B, 0.6, radius_m=tube_radius(f))
        if f.t < rg:
            paint_route(f, b_row, PALE if f.t < k["refused"]["t"] * tr.tick_s else R, 0.8 * f.fade(1.8, 0.3), 5.0, f.fade(1.8, 1.4))
        else:
            paint_route(f, b_row, G, 0.95, radius_m=tube_radius(f))
        if f.t >= k["refused"]["t"] * tr.tick_s and f.t < rg:
            grown = box + np.array([[-4.0, -4.0, -3.0, 4.0, 4.0, 3.0]])
            f.view.voxels(grown, R, 0.6, 3.0)
        paint_traffic(f, {k["drone"]: G if f.t >= rg else R if f.t >= k["refused"]["t"] * tr.tick_s else B})

    def refuse_text(film: Film, f: Frame) -> None:
        offer = k["refused"]["offer"]
        first = 1.0 - f.fade(7.2, 0.4)
        if first > 0:
            panel(f, k["drone"], k["request"], ("REFUSED", REFUSED),
                  [("taken by", str(tr.serials[k["other"]])), ("next free slot", f"+{offer} s")],
                  min(f.s / 3.0, 1.0) * 5.0 / 8.0 + ease((f.s - 3.6) / 1.6) * 3.0 / 8.0, first)
        if f.s > 7.65:
            g = k["granted"]
            panel(f, k["drone"], k["again"], ("GRANTED", GREEN),
                  [("leaves", clock(g["t_depart"])), ("lands", clock(g["t_arrive"]))],
                  min((f.s - 7.6) / 1.0, 1.0) * 5.0 / 8.0 + ease((f.s - 9.0) / 1.0) * 3.0 / 8.0, f.fade(7.65, 0.3))
        f.hud.state_strip(32, H - 104, state_of(tr, k["drone"], k["request"], f.t))
        if f.t < rg:
            xy, _ = f.view.project(box.reshape(2, 3).mean(axis=0)[None])
            f.hud.label(tuple(xy[0]), ["already taken", f"free at {clock(k['until'])}"], REFUSED, f.fade(4.0, 0.4), dx=130)
        at = drone_px(f, k["drone"])
        if at:
            f.hud.label(at, [str(tr.serials[k["drone"]])], GREEN if f.t >= rg else BLUE, f.fade(0.2))
        f.shown |= {"offer": offer}

    def city(film: Film, f: Frame) -> None:
        a = f.fade(0.0, 1.5)
        rows = [r for r in tr.claims_at(f.t).tolist() if len(tr.route_points(r)) > 1]
        if rows:
            paint_lines(f, rows, 2.6, 0.9 * a)
        paint_stations(f, 0.9 * f.fade(2.0, 1.0))
        paint_traffic(f)

    def city_text(film: Film, f: Frame) -> None:
        a = f.fade(2.6, 0.6)
        n = tr.counters(f.t)["all"]
        granted = n["granted_first"] + n["granted_offered"] + n["granted_waited"]
        f.shown |= {"granted": granted, "granted_first": n["granted_first"], "granted_later": granted - n["granted_first"],
                    "airborne": n["airborne"]}
        f.hud.numbers(32, 640, [("paths granted", granted, INK), ("at once", n["granted_first"], GREEN),
                                ("at the next free slot", granted - n["granted_first"], WARN), ("drones in the air", n["airborne"], BLUE)], a)
        f.hud.legend(W - 32, H - 32, [("line", BLUE, "granted path"), ("disc", BLUE, "small drone")], alpha=a)

    fly = min(float(k["other_granted"]["t_depart"]) + 6.0, rb - 1.0)
    return [
        title(2, run),
        Shot(2, "2.2 to the drone", 5.2, run, TOP, [(0.0, max(ra - 10.0, 0.0)), (5.2, max(ra, 0.0))], zoom, zoom_text, to=pose, move=(0.8, 4.9)),
        Shot(2, "2.3 request, path, granted", 11.0, run, pose, [(0.0, ra), (4.9, ra + 0.5), (5.0, ga), (11.0, max(fly, ga + 1.0))], ask, ask_text),
        Shot(2, "2.4 refused, next free slot", 15.0, run, pose,
             [(0.0, rb), (3.4, rb + 0.5), (3.6, k["refused"]["t"] * tr.tick_s), (8.8, rg - 0.05), (9.0, rg), (15.0, rg + 24.0)], refuse, refuse_text),
        Shot(2, "2.5 the city", 13.0, run, pose, [(0.0, rg + 24.0), (3.0, rg + 34.0), (12.0, end), (13.0, end)], city, city_text, to=TOP, move=(0.0, 4.4)),
    ]


def tube_radius(f: Frame) -> float:
    """The buffer of a claim is 8 m; drawn at least 5 pixels wide."""
    return max(8.0, 2.5 * f.pose.dist * 0.728 / H)


# ---- 3 deliveries ----------------------------------------------------------------------------------------------------
def supply(film: Film, run: str) -> dict:
    """A big drone that brings parcels to a sub-station that has run out of them, and a small drone that starts there
    soon after and delivers."""
    tr = film.trace(run)
    pad_station = lambda name: int(tr.pads[int(name.rsplit("/", 1)[1]), 0]) if int(name.rsplit("/", 1)[1]) < len(tr.pads) else -1
    requests = {e["claim"]: e for e in tr.events if e["kind"] == "request" and e["from"] != "hold"}
    changed = {e["new"] for e in tr.events if e["kind"] == "amended"}
    legs: dict[tuple[int, int], list[dict]] = {}           # (drone, station it leaves) -> granted flights
    for e in tr.events:
        if e["kind"] == "granted" and e["claim"] in requests and e["claim"] not in changed:
            legs.setdefault((e["drone"], pad_station(requests[e["claim"]]["from"])), []).append(e)
    delivered = [e for e in tr.events if e["kind"] == "delivered"]
    found = []
    for e in tr.events:
        t = e["t"] * tr.tick_s
        if e["kind"] != "stocked" or e["parcels"] < 20 or not 300.0 <= t <= 900.0:
            continue
        big, st = e["drone"], e["station"]
        ride = [g for (d, s), gs in legs.items() if d == big and tr.stations[s, 0] == 0 for g in gs
                if g["t_arrive"] * tr.tick_s <= t and pad_station(requests[g["claim"]]["to"]) == st]
        if not ride:
            continue
        ride = max(ride, key=lambda g: g["t_arrive"])
        length = float(np.linalg.norm(np.ptp(tr.route_points(tr.claim_row(ride["claim"]))[:, :2], axis=0)))
        empty = tr.station_state(st, t - 5.0)["stock"] == 0
        for x in delivered:
            home, dt = int(tr.drones[x["drone"], 1]), x["t"] * tr.tick_s - t
            if home != st or not 45.0 < dt < 200.0:
                continue
            out = [g for g in legs.get((x["drone"], st), ()) if t + 4.0 < g["t_depart"] * tr.tick_s < x["t"] * tr.tick_s]
            if not out:
                continue
            row = tr.claim_row(out[-1]["claim"])
            reach = float(np.linalg.norm(np.ptp(tr.route_points(row)[:, :2], axis=0)))
            far = min(np.hypot(*(tr.stations[st, 1:3] - np.array(w))) for w in WHERE.values())
            found.append((far / 1500.0 + abs(length - 3500.0) / 3000.0 + abs(reach - 420.0) / 300.0 + 2.0 * (not empty),
                          dict(stocked=e, ride=ride, request=requests[ride["claim"]], big=big, station=st, big_row=tr.claim_row(ride["claim"]),
                               small=x["drone"], delivered=x, small_row=row, small_leg=out[-1], small_request=requests[out[-1]["claim"]])))
    if not found:
        raise SystemExit(f"{run}: no big flight that fits the scene")
    return min(found, key=lambda q: q[0])[1]


def deliveries(film: Film) -> list[Shot]:
    run = "delivery"
    tr = film.trace(run)
    k = supply(film, run)
    big, small = k["big"], k["small"]
    leave, ts = k["ride"]["t_depart"] * tr.tick_s, k["stocked"]["t"] * tr.tick_s
    touch = event(tr, big, "landed", leave)["s"]
    warehouse = int(tr.pads[int(k["request"]["from"].rsplit("/", 1)[1]), 0])
    route = tr.route_points(k["big_row"])
    yard = tr.pads[pads_of(tr, warehouse), 2:5]
    at_ware = look_from(film, np.concatenate([yard, route[0] + np.array([[0, 0, z] for z in (30.0, 60.0, 90.0)])]), 340.0, 24.0, -110.0, 0.02)
    wide = look_from(film, along(route, 40), 1.35 * max(float(np.linalg.norm(np.ptp(route[:, :2], axis=0))), 1500.0), 28.0, -110.0)
    station, name = k["station"], station_name(tr, k["station"])
    block = tr.pads[pads_of(tr, station), 2:5]
    at_sub = look_from(film, np.concatenate([block, block + (0, 0, 30)]), 235.0, 34.0, -100.0)
    home = look_from(film, along(tr.route_points(k["small_row"]), 12), 300.0, 42.0, -100.0, fit=True)
    t_small, t_home = k["small_leg"]["t_depart"] * tr.tick_s, k["delivered"]["t"] * tr.tick_s
    end = float(tr.t[-1])
    parcels = k["stocked"]["parcels"]

    def load(film: Film, f: Frame) -> None:
        paint_stations(f, 1.0 - f.fade(2.4, 1.2))
        paint_pads(f, warehouse, f.fade(2.4, 1.0))
        paint_route(f, k["big_row"], O, 0.55 * f.fade(4.6, 0.6), radius_m=8.0)
        paint_traffic(f)

    def load_text(film: Film, f: Frame) -> None:
        xy, _ = f.view.project(tr.stations[warehouse, 1:4][None])
        f.hud.label(tuple(xy[0]), [station_name(tr, warehouse)], ORANGE, f.fade(0.2, 0.4, 4.4))
        at = drone_px(f, big)
        if at:
            f.hud.label(at, ["big drone", f"{parcels} parcels"], ORANGE, f.fade(5.0))

    def ride(film: Film, f: Frame) -> None:
        paint_stations(f, 0.9)
        paint_route(f, k["big_row"], O, 0.9, 4.0)
        paint_traffic(f)
        drones, pos, head = tr.at(f.t)
        i = np.nonzero(drones == big)[0]
        f.view.drones(pos[i], head[i], O[None], f.scale * 1.3, [BIG])

    def ride_text(film: Film, f: Frame) -> None:
        at = drone_px(f, big)
        if at:
            f.hud.label(at, ["big drone", f"{parcels} parcels, {route[1][2]:.0f} m high"], ORANGE)
        for s, color in ((warehouse, ORANGE), (station, BLUE)):
            xy, _ = f.view.project(tr.stations[s, 1:4][None])
            f.hud.label(tuple(xy[0]), [station_name(tr, s)], color, dy=110)

    def hub(film: Film, f: Frame) -> None:
        paint_pads(f, station)
        near = [r for r in tr.claims_at(f.t).tolist() if len(tr.route_points(r)) > 1
                and np.hypot(*(tr.route_points(r)[0, :2] - block.mean(axis=0)[:2])) < 120.0 and tr.claim_times(r)[1] > f.t - 25.0]
        if near:
            paint_lines(f, near, 2.5, 0.75)
        paint_traffic(f)

    def hub_text(film: Film, f: Frame) -> None:
        s = tr.station_state(station, f.t)
        f.hud.station_card(32, 120, name, s["pads"], s["taken"], s["bays"], s["queue"], s["stock"], alpha=f.fade(0.2))
        f.shown |= {f"station{station}.{key}": s[key] for key in ("taken", "queue", "stock")}
        at = drone_px(f, big)
        if at:
            f.hud.label(at, ["big drone", f"+{parcels} parcels" if f.t >= ts else f"{parcels} parcels"], ORANGE)
        f.hud.legend(W - 32, H - 32, [("ring", ORANGE, "pad for big drones"), ("ring", BLUE, "pad for small drones")]
                     + enlarged(f, f.scale))

    def last_mile(film: Film, f: Frame) -> None:
        paint_pads(f, station)
        paint_route(f, k["small_row"], B, 0.9, radius_m=tube_radius(f))
        roof = tr.route_points(k["small_row"])[-1]
        done = f.t >= t_home
        f.view.ring((roof + (0.0, 0.0, 1.0))[None], 10.0, G if done else B, 4.0, 1.0, fill_alpha=0.35)
        paint_traffic(f, {small: G} if done else None)

    def last_text(film: Film, f: Frame) -> None:
        request = k["small_request"]
        f.hud.state_strip(32, H - 104, state_of(tr, small, request | {"s": request["t"] * tr.tick_s}, f.t))
        at, done = drone_px(f, small), f.t >= t_home
        if at:
            f.hud.label(at, [str(tr.serials[small]), "delivered" if done else "1 parcel"], GREEN if done else BLUE)
        roof = tr.route_points(k["small_row"])[-1]
        xy, _ = f.view.project(roof[None])
        f.hud.label(tuple(xy[0]), ["home", f"roof, {roof[2]:.0f} m high"], (26, 140, 115), f.fade(0.3, 0.4, 9.0), dx=170, dy=-20)
        f.hud.legend(W - 32, H - 32, enlarged(f, f.scale))

    def city(film: Film, f: Frame) -> None:
        queue = np.array([tr.station_state(s, f.t)["queue"] for s in range(len(tr.stations))])
        fill = np.where((queue > 0)[:, None], A, np.where((tr.stations[:, 0] == 0)[:, None], O, 1.0))
        paint_stations(f, 1.0 if f.shot.to is None else f.fade(1.6, 1.0), fill=fill.astype(np.float32))
        paint_traffic(f)

    def city_text(film: Film, f: Frame) -> None:
        a = f.fade(0.2, 0.5)
        tier_counts(f, [("in the air", "airborne"), ("delivered", "delivered"), ("charging", "charging"), ("wait to charge", "queued"),
                        ("got a later slot", "granted_offered")],
                    [("in the air", "airborne"), ("parcels brought", "stocked"), ("charging", "charging"), ("wait to charge", "queued"),
                     ("got a later slot", "granted_offered")], alpha=a)
        f.hud.legend(W - 32, H - 32, [("disc", BLUE, "small drone"), ("disc", ORANGE, "big drone"),
                                      ("ring", INK, "sub-station"), ("disc", WARN, "station, drones wait for a charger")], alpha=a)

    return [
        title(3, run),
        Shot(3, "3.2 a big drone loads and leaves", 11.0, run, TOP, [(0.0, leave - 24.0), (5.0, leave - 6.0), (11.0, leave + 22.0)], load, load_text,
             to=at_ware, move=(0.8, 4.8), size=0.42),
        Shot(3, "3.2b over the roofs", 9.0, run, wide, [(0.0, leave + 40.0), (9.0, touch - 40.0)], ride, ride_text, size=0.7),
        Shot(3, "3.3 the sub-station", 16.0, run, at_sub, [(0.0, touch - 18.0), (6.0, touch), (11.0, ts), (16.0, ts + 25.0)], hub, hub_text, size=0.6),
        Shot(3, "3.4 the last mile", 13.0, run, home, [(0.0, t_small - 3.0), (11.0, t_home), (13.0, t_home + 2.0)], last_mile, last_text),
        Shot(3, "3.5 back up", 5.6, run, home, [(0.0, t_home + 2.0), (5.6, t_home + 58.0)], city, nothing, to=TOP, move=(0.0, 4.6)),
        Shot(3, "3.6 the whole run", 22.0, run, TOP, [(0.0, 0.0), (19.0, end), (22.0, end)], city, city_text),
    ]


# ---- 4 high wind -----------------------------------------------------------------------------------------------------
@lru_cache(maxsize=None)
def off_track(folder: Path) -> dict[int, list[tuple[float, float]]]:
    """drone -> times during which the kernel had one of its claims as non-conforming or contingent: the drone was not
    where its claim says."""
    owner = drone_of_actor(folder)
    since: dict[int, tuple[int, float]] = {}
    out: dict[int, list[tuple[float, float]]] = {}
    for e in kernel_events(folder, "claim_state"):
        bad = e["detail"]["to"] in ("NONCONFORMING", "CONTINGENT")
        if bad and e["actor"] in owner:
            since.setdefault(e["claim"], (owner[e["actor"]], float(e["t"])))
        elif not bad and e["claim"] in since:
            d, t0 = since.pop(e["claim"])
            out.setdefault(d, []).append((t0, float(e["t"])))
    for d, t0 in since.values():
        out.setdefault(d, []).append((t0, np.inf))
    return out


def changed_path(film: Film, run: str, box: np.ndarray) -> tuple[dict, Pose]:
    """The change that is easiest to see: around the wind if there is one, else at another height; a path that ends
    where it was going, seen from near."""
    tr = film.trace(run)
    best = None
    for e in tr.events:
        if e["kind"] != "amended" or not e["old"]:
            continue
        old, new = tr.route_points(tr.claim_row(e["old"])), tr.route_points(tr.claim_row(e["new"]))
        if len(old) < 2 or len(new) < 2:
            continue
        length = float(np.linalg.norm(np.diff(new, axis=0), axis=1).sum())
        score = {"around": 0.0, "layer": 2.0, "divert": 4.0, "back": 6.0}[e["way"]] + length / 4000.0 \
            + (e["t"] - config(tr.folder).fleet.weather.notice_s) / 10.0
        if best is None or score < best[0]:
            best = score, e, np.concatenate([along(old, 12), along(new, 12)])
    if best is None:
        raise SystemExit(f"{run}: no path was changed")
    return best[1], look_from(film, best[2], 900.0, 38.0, -100.0, fit=True)


def wind(film: Film) -> list[Shot]:
    run, blind = "wind", "wind_blind"
    tr, tb, folder = film.trace(run), film.trace(blind), film.runs / run
    w = config(folder).fleet.weather
    box = np.array(w.box_m, float)
    t0, t1, t2 = float(w.notice_s), float(w.start_s), float(w.end_s)
    notice = next(e for e in kernel_events(folder, "weather") if e["detail"]["phase"] == "notice")
    owner = drone_of_actor(folder)
    told = {owner[a] for a in notice["detail"]["actors"]}
    amended = [e for e in tr.events if e["kind"] == "amended"]
    done_at: dict[int, float] = {}
    for e in tr.events:
        if e["drone"] in told and e["t"] >= t0 and e["kind"] in ("amended", "waits", "landed"):
            done_at.setdefault(e["drone"], e["t"] * tr.tick_s)
    centre = np.array([(box[0] + box[3]) / 2, (box[1] + box[4]) / 2, 150.0])
    pose = Pose(tuple(centre), 4600.0, -100.0, 40.0)
    limits = {c: config(folder).fleet.classes[c].max_wind_mps for c in CLASS}
    closed = [c for c in CLASS if limits[c] < w.wind_mps]
    end = float(tr.t[-1])
    hero, near = changed_path(film, run, box)
    h, h_old, h_new = hero["drone"], tr.claim_row(hero["old"]), tr.claim_row(hero["new"])
    h_hue, h_rgb = HUE[int(tr.cls[h])], TIER[int(tr.cls[h])]
    asked = next(e for e in tr.story(h, t0 - 1.0) if e["kind"] == "request" and e["claim"] == hero["new"])
    h_ok = tr.claim_times(h_new)[0]
    say = {"layer": "other height", "around": "around the wind", "divert": "to another sub-station", "back": "back"}

    def marks(f: Frame) -> dict:
        return {d: A for d in told if done_at.get(d, np.inf) > f.t} if f.t >= t0 else {}

    def area(f: Frame, alpha: float) -> None:
        f.view.area(box, V, 0.34 * alpha, 4.0)

    def told_paint(film: Film, f: Frame) -> None:
        paint_stations(f, 0.6)
        if f.t >= t0:
            area(f, f.fade(3.0, 0.8))
        paint_traffic(f, marks(f))

    def card(f: Frame, alpha: float = 1.0) -> None:
        f.hud.notice_card(32, 120, "Weather notice", [
            ("wind", f"{w.wind_mps:.0f} m/s"), ("from", f"{clock(t1)} to {clock(t2)}"),
            ("where", f"{(box[3] - box[0]) / 1000:.1f} × {(box[4] - box[1]) / 1000:.1f} km, up to {box[5]:.0f} m"),
            ("closed to", " and ".join(f"{c} ({limits[c]:.0f} m/s)" for c in closed)), ("paths through it", number(len(told)))], alpha)
        f.shown |= {"paths_through": len(told)}

    def told_text(film: Film, f: Frame) -> None:
        if f.t >= t0:
            card(f, f.fade(3.0, 0.4))
            f.hud.legend(W - 32, H - 32, [("fill", VIOLET, "wind area"), ("disc", WARN, "path goes through it")], f.fade(3.4, 0.4))

    def one(film: Film, f: Frame) -> None:
        area(f, 1.0 - 0.45 * f.fade(3.0, 1.5))
        a = f.fade(3.6, 0.8)
        changed = f.t >= h_ok
        paint_lines(f, [h_old], 5.0, (0.7 if changed else 0.95) * a, PALE if changed else A)
        if changed:
            paint_route(f, h_new, h_rgb, 0.95, radius_m=tube_radius(f))
        elif f.s > 9.0:
            paint_route(f, h_new, PALE, 0.9, 5.0, f.fade(9.0, 1.6))
        paint_traffic(f, marks(f) | ({h: h_rgb} if changed else {}))

    def one_text(film: Film, f: Frame) -> None:
        card(f, 1.0 - f.fade(4.3, 0.4))
        first = f.fade(4.8, 0.4, 7.9)
        if first > 0:
            f.hud.call_panel(32, 120, f"Spatial OS → drone {tr.serials[h]}", "SIG_WEATHER",
                             [("wind", f"{w.wind_mps:.0f} m/s"), ("your limit", f"{limits[CLASS[int(tr.cls[h])]]:.0f} m/s"),
                              ("closed", f"{clock(t1)} to {clock(t2)}"), ("your path", "goes through it")],
                             progress=(f.s - 4.8) / 1.6, alpha=first, color=VIOLET)
        if f.s > 8.4:
            p = tr.route_points(h_new)
            f.hud.call_panel(32, 120, f"drone {tr.serials[h]} → Spatial OS", "claim(new path)",
                             [("way", say[hero["way"]]), ("height", f"{max(q[2] for q in p):.0f} m"),
                              ("air blocks", number(asked["n"])), ("lands", clock(tr.claim_times(h_new)[2]))],
                             status=("GRANTED", GREEN), reply=[("old path", "given back")],
                             progress=min((f.s - 8.6) / 1.2, 1.0) * 4.0 / 6.0 + ease((f.s - 11.2) / 0.8) * 2.0 / 6.0, alpha=f.fade(8.4, 0.4), color=h_hue)
        at = drone_px(f, h)
        if at:
            f.hud.label(at, [str(tr.serials[h]), "new path" if f.t >= h_ok else "path goes through the wind"],
                        h_hue if f.t >= h_ok else WARN, f.fade(3.6, 0.5))
        f.hud.legend(W - 32, H - 32, [("fill", VIOLET, "wind area"), ("line", WARN, "path through the wind"), ("line", h_hue, "new path")], f.fade(3.8, 0.4))

    def new_paths(film: Film, f: Frame) -> None:
        area(f, 1.0)
        a = f.fade(0.2, 0.6)
        old, new = [], []
        for e in amended:
            t = e["t"] * tr.tick_s
            if t <= f.t < tr.claim_times(tr.claim_row(e["new"]))[2]:
                if e["old"]:                              # 0: the old claim was already over
                    old.append(tr.claim_row(e["old"]))
                new.append(tr.claim_row(e["new"]))
        if old:
            paint_lines(f, old, 2.0, 0.6 * a, PALE)
        if new:
            paint_lines(f, new, 4.0, 0.95 * a)
        paint_traffic(f, marks(f))

    def counted(f: Frame) -> dict:
        n = tr.counters(f.t)["all"]
        return {way: n[f"amended_{way}"] for way in ("around", "layer", "divert", "back")}

    def new_text(film: Film, f: Frame) -> None:
        n = counted(f)
        f.shown |= {f"amended.{key}": v for key, v in n.items()}
        a = f.fade(0.3, 0.5)
        f.hud.numbers(32, 120, [("paths changed", sum(n.values()), INK), *(
            (say[way], n[way], VIOLET) for way in ("around", "layer", "divert", "back") if way in used)], a)
        shown = 0
        for e in amended:
            t = e["t"] * tr.tick_s
            if 0.0 <= f.t - t < 12.0 and shown < 5 and e["drone"] in told:
                at = drone_px(f, e["drone"])
                if at:
                    f.hud.label(at, [say[e["way"]]], HUE[int(tr.cls[e["drone"]])], a, size=24)
                    shown += 1
        f.hud.legend(W - 32, H - 32, [("line", BLUE, "new path, small"), ("line", ORANGE, "new path, big"),
                                      ("line", (150, 158, 172), "old path"), ("disc", WARN, "still to change")], a)

    used = {e["way"] for e in amended}

    def inside(trace: FleetTrace, t: float) -> tuple[int, int]:
        """(flying, standing on a roof or pad) drones in the wind area."""
        drones, pos, _ = trace.at(t)
        in_box = ((pos >= box[:3]) & (pos <= box[3:])).all(axis=1)
        d = drones[in_box]
        up = np.array([airborne(trace, int(x), t) for x in d], bool)
        return int(np.count_nonzero(up)), int(len(d) - np.count_nonzero(up))

    def calm(film: Film, f: Frame) -> None:
        area(f, 1.0)
        paint_traffic(f)

    def calm_text(film: Film, f: Frame) -> None:
        up, down = inside(tr, f.t)
        bad = off_now(folder, f.t)
        f.shown |= {"in_area_flying": up, "in_area_standing": down, "off_path": bad}
        f.hud.numbers(32, 120, [("fly in the wind area", up, VIOLET), ("wait on a roof or pad there", down, INK),
                                ("off their path, whole city", bad, GREEN if bad == 0 else REFUSED)])
        f.hud.legend(W - 32, H - 32, [("fill", VIOLET, f"wind {w.wind_mps:.0f} m/s, since {clock(t1)}")])

    def arrive(film: Film, f: Frame) -> None:
        (new_paths if f.t < t1 else calm)(film, f)

    def arrive_text(film: Film, f: Frame) -> None:
        (new_text if f.t < t1 else calm_text)(film, f)

    def off_now(where: Path, t: float) -> int:
        return sum(any(a <= t < b for a, b in spans) for spans in off_track(where).values())

    def lost(film: Film, f: Frame) -> None:
        area(f, 1.0)
        bad = {d: R for d, spans in off_track(film.runs / blind).items() if any(a <= f.t < b for a, b in spans)}
        paint_traffic(f, bad)

    def lost_text(film: Film, f: Frame) -> None:
        up, down = inside(tb, f.t)
        bad = off_now(film.runs / blind, f.t)
        f.shown |= {"in_area_flying": up, "in_area_standing": down, "off_path": bad}
        f.hud.banner("The same wind, but no notice is sent", REFUSED)
        f.hud.numbers(32, 120, [("fly in the wind area", up, VIOLET), ("wait on a roof or pad there", down, INK),
                                ("off their path, whole city", bad, REFUSED)])
        f.hud.legend(W - 32, H - 32, [("fill", VIOLET, f"wind {w.wind_mps:.0f} m/s, since {clock(t1)}"), ("disc", REFUSED, "blown off its path")])

    def city(film: Film, f: Frame) -> None:
        if f.t < t2:
            area(f, 1.0)
        paint_stations(f, 0.8 * f.fade(2.0, 1.0))
        paint_traffic(f)

    def city_text(film: Film, f: Frame) -> None:
        a = f.fade(3.2, 0.6)
        n = tr.counters(f.t)
        changed = sum(counted(f).values())
        with_, without = (film.trace(name).metrics["metrics"] for name in (run, blind))
        f.shown |= {"paths_changed": changed, "delivered": n["small"]["delivered"], "intrusions": with_["intrusions"],
                    "intrusions_blind": without["intrusions"], "collisions": with_["collisions"], "collisions_blind": without["collisions"]}
        f.hud.numbers(32, 500, [("paths changed", changed, VIOLET), ("parcels delivered", n["small"]["delivered"], BLUE),
                                ("crashes in the whole run", with_["collisions"], GREEN),
                                ("crashes without the notice", without["collisions"], REFUSED),
                                ("pairs too close", with_["intrusions"], GREEN),
                                ("pairs too close without it", without["intrusions"], REFUSED)], a)

    return [
        title(4, run),
        Shot(4, "4.2 the notice", 11.0, run, TOP, [(0.0, t0 - 6.0), (3.0, t0), (11.0, t0 + 0.5)], told_paint, told_text),
        Shot(4, "4.3 one drone changes its path", 17.0, run, TOP,
             [(0.0, t0 + 0.5), (11.0, h_ok - 0.02), (11.2, h_ok), (17.0, h_ok + 40.0)], one, one_text,
             to=near, move=(0.2, 4.6), size=0.8),
        Shot(4, "4.4 all changed paths, the wind arrives", 14.0, run, pose, [(0.0, t0 + 20.0), (7.0, t1 - 2.0), (14.0, t1 + 36.0)],
             arrive, arrive_text),
        Shot(4, "4.5 the same wind without a notice", 9.0, blind, pose, [(0.0, t1 - 4.0), (9.0, t1 + 41.0)], lost, lost_text),
        Shot(4, "4.6 the city", 13.0, run, pose, [(0.0, t1 + 36.0), (4.0, t1 + 76.0), (12.0, end), (13.0, end)], city, city_text, to=TOP, move=(0.0, 4.6)),
    ]


@lru_cache(maxsize=None)
def _flights(folder: Path) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    up: dict[int, tuple[list, list]] = {}
    with open(folder / "fleet.jsonl") as f:
        for line in f:
            if '"departed"' in line or '"landed"' in line:
                e = json.loads(line)
                if e["kind"] in ("departed", "landed"):
                    up.setdefault(e["drone"], ([], []))[e["kind"] == "landed"].append(e["t"])
    return {d: (np.array(a), np.array(b)) for d, (a, b) in up.items()}


def airborne(tr: FleetTrace, drone: int, t: float) -> bool:
    a, b = _flights(tr.folder).get(drone, (np.empty(0), np.empty(0)))
    tick = t / tr.tick_s
    return bool(np.count_nonzero(a <= tick) > np.count_nonzero(b <= tick))


# ---- 5 end card ------------------------------------------------------------------------------------------------------
def key_numbers(runs: Path) -> list[dict]:
    """The four numbers of the end card with the file and the field each one comes from."""
    m = {name: json.loads((runs / name / "metrics.json").read_text()) for name in ("register", "delivery", "wind", "wind_blind")}
    registered = m["register"]["fleet"]["registered"]
    delivery, high = m["delivery"], m["wind"]
    minutes = config(runs / "delivery").scenario.measure_s / 60.0
    hours = delivery["metrics"]["flight_hours"] + high["metrics"]["flight_hours"]
    close = delivery["metrics"]["intrusions"] + high["metrics"]["intrusions"]
    changed = sum(high["fleet"]["weather"]["amended"].values())
    return [
        {"value": sum(registered.values()), "label": "drones registered", "source": "runs/film/register/metrics.json: fleet.registered (small + big)"},
        {"value": delivery["fleet"]["parcels_delivered"], "label": f"parcels delivered\nin {minutes:.0f} minutes",
         "source": "runs/film/delivery/metrics.json: fleet.parcels_delivered; config.yaml: scenario.measure_s"},
        {"value": changed, "label": "paths changed in the air\nfor high wind", "source": "runs/film/wind/metrics.json: fleet.weather.amended (sum)"},
        {"value": close, "label": f"pairs of drones too close\nin {hours:,.0f} flight hours",
         "source": "runs/film/delivery and runs/film/wind, metrics.json: metrics.intrusions, metrics.flight_hours (sums)"},
    ]


def end_card(film: Film) -> list[Shot]:
    cells = key_numbers(film.runs)

    def write(film: Film, f: Frame) -> None:
        f.hud.end_card([(number(c["value"]), c["label"], hue) for c, hue in zip(cells, (BLUE, ORANGE, VIOLET, GREEN))],
                       "Spatial OS over New York", alpha=f.fade(0.1, 0.5))
        f.shown |= {c["label"].replace("\n", " "): c["value"] for c in cells}

    return [Shot(0, "5 end card", 8.0, "delivery", TOP, [(0.0, 0.0), (8.0, 0.0)], nothing, write, show_clock=False)]


def build(film: Film) -> list[Shot]:
    return [*overview(film), *registration(film), *asking(film), *deliveries(film), *wind(film), *end_card(film)]
