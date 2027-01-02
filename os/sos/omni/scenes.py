"""The scenes of the film (os/film/STORYBOARD.md): one function that draws into the 3D view and one that writes the cards, per
shot. Which UAV and which second a shot shows is looked up in the recorded run by the rules below."""
from __future__ import annotations

import colorsys
import json
from functools import lru_cache
from pathlib import Path

import numpy as np

from sos.omni.data import A as FIRST_CELL
from sos.omni.data import CELL_M, FID, FIRST, QUEUED, B as END_CELL, UavRun
from sos.omni.shots import ORIGIN, Pose, Shot, from_eye
from sos.omni.twin_look import twin_picture
from tools.demo_video.camera_path import ease
from tools.demo_video.hud import BLUE, GREEN, GREY, INK, REFUSED, VIOLET, WARN, CARD, Card, DayHud, rgb01
from tools.demo_video.render import H, W

RUNS = Path("os/runs/film")
WITHOUT, WITH = "poc_B", "os_fifo"
WHITE = (255, 255, 255)
C_UAV, C_RADAR, C_LOSS, C_WAIT, C_FREE, C_CAMERA = (rgb01(c) for c in (BLUE, VIOLET, REFUSED, (214, 138, 0), GREEN, (20, 150, 90)))
C_TRACK = np.array([0.45, 0.86, 1.0], np.float32)
M = 20                                     # margin of the cards


# ---- cards ----------------------------------------------------------------------------------------------------------
LOOP = (("Real world", "UAVs, people, weather"), ("Sampler", "radar, reports, cameras"), ("Spatial OS", "digital twin inside"), ("Grants", "cells for each UAV"))


def strip(hud: DayHud, active: float, alpha: float = 1.0) -> None:
    """The loop as four boxes; `active`: number of the lit one, a fraction while the light moves on."""
    w, h, gap = 330, 104, 56
    total = 4 * w + 3 * gap
    card = Card(total + 48, h + 44, 20)
    for i, (head, sub) in enumerate(LOOP):
        lit = float(np.clip(1.0 - abs(active - i), 0.0, 1.0))
        x = 24 + i * (w + gap)
        mix = lambda a, b: tuple(int(p + (q - p) * lit) for p, q in zip(a, b))
        card.rect(x, 22, x + w, 22 + h, 14, fill=mix((240, 243, 248), BLUE), outline=mix((196, 204, 216), BLUE), width=2)
        card.text(x + w / 2, 58, head, 34, 700, mix(INK, WHITE), "mm")
        card.text(x + w / 2, 98, sub, 24, 500, mix(GREY, (222, 234, 255)), "mm")
        if i < 3:
            _arrow(card, x + w + 8, 74, x + w + gap - 8)
    hud._put(card, W / 2 - card.w / 2, H - card.h - 24, alpha)


def _arrow(card: Card, x0: float, y: float, x1: float) -> None:
    card.line(x0, y, x1 - 8, y, fill=GREY, width=5)
    m = 28
    card.d.polygon([(x1 + m, y + m), (x1 - 16 + m, y - 11 + m), (x1 - 16 + m, y + 11 + m)], fill=GREY)


def counters(hud: DayHud, title: str, color, rows, x=M, y=M, alpha: float = 1.0, width: int = 560) -> None:
    """A card with a coloured head and one large number per row: rows [(label, number or text, colour)]."""
    card = Card(width, 92 + 84 * len(rows), 18)
    card.rect(0, 0, width, 70, 18, fill=color)
    card.rect(0, 40, width, 70, 0, fill=color)
    card.text(26, 35, title, 32, 700, WHITE, "lm")
    for i, (label, value, hue) in enumerate(rows):
        yy = 122 + 84 * i
        card.text(26, yy, label, 28, 500, INK, "lm")
        card.text(width - 26, yy, f"{value:,}" if isinstance(value, (int, np.integer)) else value, 52, 700, hue, "rm")
        if i:
            card.line(26, yy - 42, width - 26, yy - 42)
    hud._put(card, x, y, alpha)


def speed_tag(hud: DayHud, f) -> None:
    card = Card(300, 60, 14)
    card.text(22, 30, "UAVs at", 24, 500, GREY, "lm")
    card.text(278, 30, f"{f.shot.speed:g}× speed", 28, 700, BLUE, "rm")
    hud._put(card, W - M - 300, M, 1.0)


# ---- marks ----------------------------------------------------------------------------------------------------------
def hue_of(fid: int) -> np.ndarray:
    """A colour per UAV from cyan to magenta; red, amber and green are states."""
    return np.array(colorsys.hls_to_rgb(0.52 + 0.34 * ((fid * 0.618034) % 1.0), 0.52, 0.86), np.float32)


def size_of(f, pos, metres: float = 9.0, least: float = 3.0, most: float = 9.0) -> np.ndarray:
    far = np.linalg.norm(pos - f.pose.eye(), axis=1)
    return np.clip(metres / (far * f.view.per_px), least, most)


def paint_uavs(f, color=C_UAV, alpha: float = 1.0) -> int:
    _, pos, _ = f.run.at(f.t)
    f.view.dots(pos, color, size_of(f, pos), outline="white", alpha=alpha)
    return len(pos)


AHEAD_S = 15                               # reserved cells are drawn this many seconds ahead of their UAV: all at once hide the city
CRUISE = 39                                # first cruise layer of nyc_s1k_high is 40; below it UAVs climb and descend


@lru_cache(maxsize=4)
def _soon(run: UavRun, second: int) -> tuple[np.ndarray, np.ndarray, int]:
    """The cells UAVs in the air hold for the next AHEAD_S seconds: (cells, colours), and how many are reserved in all."""
    cells, colors, every = [], [], 0
    for i in run.held(second).tolist():
        v = run.cells[run.claims[i, FIRST_CELL]:run.claims[i, END_CELL]]
        v = v[v[:, 4] > second]
        every += len(v)
        v = v[v[:, 3] <= second + AHEAD_S, :3]
        cells.append(v)
        colors.append(np.broadcast_to(hue_of(int(run.claims[i, FID])), (len(v), 3)))
    if not every:
        return np.empty((0, 3), int), np.empty((0, 3), np.float32), 0
    return np.concatenate(cells), np.concatenate(colors), every


def paint_reservations(f, alpha: float = 0.6) -> int:
    """Flat cells at the cruise heights, a line for a climb; returns the cells reserved in all."""
    cells, colors, every = _soon(f.run, int(f.t))
    high = cells[:, 2] > CRUISE
    f.view.footprints(cells[high], CELL_M, colors[high], alpha)
    for_climb, tint = (cells[~high] + (0.5, 0.5, 0.0)) * CELL_M, colors[~high]
    f.view.lines(np.stack([for_climb, for_climb + (0, 0, CELL_M[2])], axis=1).astype(np.float32), np.column_stack([tint, np.full(len(tint), 0.8 * alpha)]), 4.0)
    return every


# ---- 1 title --------------------------------------------------------------------------------------------------------
def title_paint(f) -> None:
    paint_uavs(f)


def title_write(f) -> None:
    f.hud.title_card("New York City, one shared space", "Spatial OS", "An operating system for the city's air and streets, built after AIOS", alpha=f.fade(0.2, 0.5, f.shot.seconds - 0.7))


# ---- 2 the sampler --------------------------------------------------------------------------------------------------
def sample_paint(f) -> None:
    _cones(f, alpha=f.fade(1.0))
    paint_uavs(f)
    hits = f.run.detections(f.t)
    age = f.t - np.floor(f.t)                                   # the radar samples of this time step light up and fade
    f.view.rings(hits, C_RADAR, size_of(f, hits, 15.0, 6.0, 15.0) * (0.8 + 0.5 * ease(age / 0.5)), alpha=f.fade(1.0) * (1.0 - 0.75 * age))


def sample_write(f) -> None:
    n = {"radar": len(f.run.detections(f.t)), "reports": len(f.run.at(f.t)[0])}
    f.shown |= n
    counters(f.hud, "Sampler, this time step", VIOLET, [("radar samples", n["radar"], VIOLET), ("UAV position reports", n["reports"], BLUE)], alpha=f.fade(0.8))
    strip(f.hud, ease((f.s - 2.0) / 1.2), f.fade(0.3))
    f.hud.legend(W - M, M + 140, [("disc", BLUE, "UAV"), ("ring", VIOLET, "radar sample"), ("disc", GREEN, "camera")], alpha=f.fade(0.8))


# ---- 3 the twin -----------------------------------------------------------------------------------------------------
def front(f) -> int:
    """The pixel column the line between the real world (left) and the twin (right) stands at."""
    return int(round(W * (1.0 - 0.5 * ease((f.s - 0.6) / 2.4) - 0.5 * ease((f.s - 5.0) / 2.2))))


def twin_back(f, rgb, depth) -> np.ndarray:
    x = front(f)
    out = np.array(rgb)
    if x < W:
        out[:, x:] = twin_picture(depth, f.pose)[:, x:]
    return out


def twin_paint(f) -> None:
    x = front(f)
    _, pos, _ = f.run.at(f.t)
    if x > 0:
        f.view.fbo.scissor = 0, 0, x, H
        f.view.dots(pos, C_UAV, size_of(f, pos), outline="white")
    if x < W:
        f.view.fbo.scissor = x, 0, W - x, H
        paint_reservations(f, 0.55)
        f.view.dots(pos, C_TRACK, size_of(f, pos), outline="dark")
    f.view.fbo.scissor = None


def twin_write(f) -> None:
    x = front(f)
    if 0 < x < W:
        f.hud.d.rectangle((x - 3, 0, x + 3, H), fill=(255, 255, 255, 255))
    n = {"tracked": len(f.run.at(f.t)[0]), "cells": _soon(f.run, int(f.t))[2]}
    f.shown |= n
    show = f.fade(2.0)
    counters(f.hud, "Digital twin, inside the OS", BLUE, [("UAVs tracked", n["tracked"], BLUE), ("cells reserved", n["cells"], BLUE)], x=W - M - 560, alpha=show)
    strip(f.hud, 1.0 + ease((f.s - 0.6) / 1.2))


# ---- 5, 6 without and with the OS -----------------------------------------------------------------------------------
LOSS_S = 1.6                               # seconds of film a loss of separation stays marked


def without_paint(f) -> None:
    paint_uavs(f)
    new = f.run.losses_between(f.t - LOSS_S * f.shot.speed, f.t)
    age = (f.t - f.run.losses[new, 2]) / (LOSS_S * f.shot.speed)
    where = f.run.loss_pos[new]
    if len(new):
        f.view.dots(where, C_LOSS, size_of(f, where, 20.0, 9.0, 14.0), outline="white", alpha=(1.0 - age ** 3))
        for radius, strength in ((24.0, 1.0), (36.0, 0.8)):
            f.view.marks(where.astype(np.float32), np.column_stack([np.broadcast_to(C_LOSS, (len(new), 3)), strength * (1.0 - age)]), radius * (0.7 + 0.6 * age), 1.0, on_top=True)


def _both(f, extra) -> None:
    n = {"losses": len(f.run.losses_between(f.shot.t0, f.t)), "airborne": f.run.step(f.t)["airborne"]}
    f.shown |= n
    bad = n["losses"] > 0
    rows = [("losses of separation", n["losses"], REFUSED if bad else GREEN), ("UAVs in the air", n["airborne"], INK), *extra]
    counters(f.hud, "Without the OS" if f.shot.run == WITHOUT else "With Spatial OS", REFUSED if f.shot.run == WITHOUT else BLUE, rows, width=600)
    speed_tag(f.hud, f)


def without_write(f) -> None:
    _both(f, [])
    f.hud.legend(W - M, H - M, [("disc", BLUE, "UAV"), ("ring", REFUSED, "closer than 10 m, 5 m in height")])


def with_paint(f) -> None:
    paint_reservations(f, 0.5)
    paint_uavs(f)


def with_write(f) -> None:
    waiting = len(f.run.on_pad(f.t))
    f.shown["waiting"] = waiting
    _both(f, [("UAVs waiting on their pads", waiting, WARN)])
    f.hud.legend(W - M, H - M, [("disc", BLUE, "UAV"), ("fill", VIOLET, f"cells reserved, next {AHEAD_S} s")])


# ---- 4, 7 one UAV asks ------------------------------------------------------------------------------------------------
# UAVs of the run that waited a few steps (GRANT) and about a minute (WAIT) in the queue, on pads with a free view.
GRANT, WAIT = 2856, 2940
GRANT_T0, GRANT_SPEED, GRANT_VIEW = 1229.6, 1.5, (Pose((670, 1810, 1.5), 36, 172, 7, 22), Pose((672, 1810, 13), 90, 184, 7, 34))          # a pier on the Hudson
WAIT_T0, WAIT_SPEED, WAIT_VIEW = 1266.0, 7.0, (Pose((3100, 3400, 215), 1330, 84, 13), Pose((3100, 3400, 215), 1180, 91, 13))       # Central Park, looking south


def claim_of(run: UavRun, fid: int) -> int:
    return int(np.nonzero(run.claims[:, FID] == fid)[0][0])


@lru_cache(maxsize=None)
def blocked(run: UavRun, claim: int, step: int) -> tuple[np.ndarray, tuple[int, ...]]:
    """If the route of `claim` started at `step`: its cells (N, 3) that other reservations of that step hold, and their rows."""
    c = run.claims
    v = run.cells[c[claim, FIRST_CELL]:c[claim, END_CELL]].astype(np.int64)
    key = lambda q: (q[:, 0] * 4096 + q[:, 1]) * 64 + q[:, 2]
    shift = step - v[:, 3].min()
    want = key(v)
    order = np.argsort(want)
    want, v = want[order], v[order]
    cells, rows = [], []
    for j in run.held(step * run.meta["tick_s"]).tolist():
        if j == claim:
            continue
        q = run.cells[c[j, FIRST_CELL]:c[j, END_CELL]].astype(np.int64)
        k = key(q)
        at = np.minimum(np.searchsorted(want, k), len(want) - 1)
        hit = (want[at] == k) & (q[:, 3] < v[at, 4] + shift) & (v[at, 3] + shift < q[:, 4])
        if hit.any():
            cells.append(q[hit, :3])
            rows.append(j)
    return np.unique(np.concatenate(cells), axis=0) if cells else np.empty((0, 3), np.int64), tuple(rows)


def _ask(f, fid: int, asked_s: float) -> dict:
    """The card of the system call: what the UAV asks for, and what the OS answers at this second of the run."""
    run = f.run
    c = claim_of(run, fid)
    route = run.flights[run.row_of[fid]]
    granted, queued = int(run.claims[c, FIRST]), int(run.claims[c, QUEUED])
    asked = granted - queued
    now = int(f.t)
    cells, rows = blocked(run, c, max(min(now, granted - 1), asked))
    said = {"uav": fid, "km": round(float(np.hypot(*(route[9:11] - route[6:8]))) / 1000, 1), "route_cells": int(run.claims[c, END_CELL] - run.claims[c, FIRST_CELL]), "asked": asked, "granted": granted, "queued": queued,
            "in_queue_now": max(min(now, granted) - asked, 0), "taken_now": len(cells), "held_by": len(rows)}
    f.shown |= said
    if f.t < granted:
        status, answer = ("IN THE QUEUE", WARN), [("waiting", steps(said["in_queue_now"])), ("because", f"{len(cells)} cells taken" if len(cells) else "decided next step")]
    else:
        status, answer = ("GRANTED", GREEN), [("waited", steps(queued)), ("cells", "all free, all its own")]
    f.hud.call_panel(M, M, f"UAV {fid} → Spatial OS", "reserve(route)", [("distance", f"{said['km']} km"), ("cells", f"{said['route_cells']:,}")],
                     status, answer, progress=5.0 * ease((f.s - asked_s) / 1.6), alpha=f.fade(asked_s - 0.5), color=BLUE, width=680)
    return said


def steps(n: int) -> str:
    return f"{n} time step" + ("" if n == 1 else "s")


def _route(f, fid: int, color, alpha: float, grow: float = 1.0) -> None:
    cells, now = f.run.cells_of(claim_of(f.run, fid), f.t)
    n = int(np.ceil(np.clip(grow, 0, 1) * len(cells)))
    if n and alpha > 0:
        f.view.claim(cells[:n], CELL_M, color, now[:n], alpha, through=0.3)


def _granted(f, fid: int) -> float:
    """0 before the grant, 1 half a second of film after it."""
    return ease((f.t - f.run.claims[claim_of(f.run, fid), FIRST]) / (0.5 * f.shot.speed))


def _mark(f, fid: int, text, color) -> None:
    p = f.run.one(fid, f.t)
    if p is not None:
        xy, _ = f.view.project(p)
        f.hud.label(tuple(xy[0]), text, color, dx=170, dy=-70, size=28)


def _ask_paint(f, fid: int, ring: float) -> None:
    ok = _granted(f, fid)
    color = C_WAIT * (1 - ok) + C_FREE * ok
    _route(f, fid, color, 1.0, ease((f.s - 0.6) / 1.6))
    p = f.run.one(fid, f.t)
    if p is not None:
        f.view.rings(p[None] + (0, 0, 0.3), color, ring)


def grant_paint(f) -> None:
    _ask_paint(f, GRANT, 26.0)


def grant_write(f) -> None:
    _ask(f, GRANT, 0.8)
    strip(f.hud, 2.0 + _granted(f, GRANT))


def wait_paint(f) -> None:
    c = claim_of(f.run, WAIT)
    if f.t < f.run.claims[c, FIRST]:
        _, rows = blocked(f.run, c, max(int(f.t), int(f.run.claims[c, FIRST] - f.run.claims[c, QUEUED])))
        for j in rows:                                                  # the reservations it waits for
            v, now = f.run.cells_of(j, f.t)
            f.view.claim(v, CELL_M, C_RADAR, now, 0.8 * f.fade(2.0), through=0.2)
    _ask_paint(f, WAIT, 20.0)
    paint_uavs(f)


def wait_write(f) -> None:
    said = _ask(f, WAIT, 0.8)
    if f.t < said["granted"]:
        _mark(f, WAIT, [" waits on its pad "], WARN)
    else:
        _mark(f, WAIT, [" starts "], GREEN)
    speed_tag(f.hud, f)
    f.hud.legend(W - M, H - M, [("fill", (214, 138, 0), "route it asks for"), ("fill", GREEN, "route reserved"), ("fill", VIOLET, "reservations in its way")])


# ---- 8 totals --------------------------------------------------------------------------------------------------------
FINAL = Path("os/runs/final")              # the runs of os/reports/uav.md
UAV_REPORT, CROWD_REPORT = Path("os/reports/uav.md"), Path("os/reports/attention.md")
CROWD_SUMMARY = Path("os/reports/attention/summary.json")
ARMS = (("nyc_s1k_high_B_1", "Without the OS", "no reservations"), ("nyc_s1k_high_D_1", "Refused, asks again", "gives up after 9 s"),
        ("nyc_s1k_high_D600_1", "Refused, asks again", "for 600 s"), ("nyc_s1k_high_fifo_1", "Spatial OS", "waits in the queue, 600 s"))


@lru_cache(maxsize=1)
def totals() -> list[dict]:
    """The four arms; the calls per trip are those of the report, checked against the runs."""
    printed = report_column(UAV_REPORT, "reservation calls per completed trip")
    out = []
    for name, head, sub in ARMS:
        m = json.loads((FINAL / name / "metrics.json").read_text())["metrics"]
        bench = json.loads((FINAL / name / "bench.json").read_text())
        arrived = sum(f[4] == "arrived" for f in bench["flights"])
        calls = bench["reserve_calls"] / arrived
        if calls and f"{calls:,.1f}" != printed[name]:
            raise SystemExit(f"{UAV_REPORT} has {printed[name]} calls per trip for {name}, its run {calls:.1f}")
        out.append({"run": name, "head": head, "sub": sub, "completed": m["flights_completed"], "losses": m["intrusions"], "calls": round(calls, 1), "calls_exact": calls,
                    "abandoned": sum(n for k, n in m["end_reasons"].items() if k not in ("arrived", "no_route"))})
    return out


def report_column(report: Path, column: str) -> dict[str, str]:
    """run name -> cell of `column`, from every table of the report that has the column and names one run per row."""
    out, head = {}, []
    for line in report.read_text().splitlines():
        row = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
        if not row:
            head = []
        elif not head:
            head = row
        elif column in head and head[-1] == "runs" and "," not in row[-1]:
            out[row[-1].strip("`")] = row[head.index(column)]
    return out


def totals_paint(f) -> None:
    paint_uavs(f, alpha=0.6)


def totals_write(f) -> None:
    f.hud.wash(0.6 * f.fade(0.1))
    w, x0, lane = 1800, 500, 320
    card = Card(w, 790, 24)
    rows = totals()
    card.text(40, 54, "30 minutes over Manhattan, the same 4,123 trips asked for", 40, 700, INK, "lm")
    heads = (("losses of separation", "losses", REFUSED), ("trips completed", "completed", BLUE), ("trips abandoned", "abandoned", WARN), ("calls per trip", "calls", VIOLET))
    for k, (head, _, _) in enumerate(heads):
        card.text(x0 + k * lane, 128, head, 28, 600, GREY, "lm")
    for i, row in enumerate(rows):
        y = 220 + 140 * i
        ground = CARD
        if i == len(rows) - 1:
            ground = (232, 240, 254)
            card.rect(20, y - 62, w - 20, y + 70, 14, fill=ground)
        card.line(40, y - 66, w - 40, y - 66)
        card.text(40, y - 18, row["head"], 34, 700, BLUE if i == len(rows) - 1 else INK, "lm")
        card.text(40, y + 24, row["sub"], 28, 500, GREY, "lm")
        grow = ease((f.s - 0.5 - 0.25 * i) / 1.0)
        for k, (_, key, color) in enumerate(heads):
            x, most, v = x0 + k * lane, max(q[key] for q in rows), row[key]
            if v:
                card.rect(x, y + 12, x + max((lane - 50) * v / most * grow, 6), y + 34, 6, fill=color)
            ink, a = color if v else GREEN if key != "calls" else GREY, ease(2.5 * grow)
            card.text(x, y - 18, f"{v:,}" if v else "none" if key == "calls" else "0", 50, 700, tuple(int(p * a + q * (1 - a)) for p, q in zip(ink, ground)), "lm")
    card.text(40, 756, "Calls: reservation calls per completed trip. Demand: 1,000 UAVs in the air at a time.", 26, 500, GREY, "lm")
    f.shown |= {f"{q['run']}.{k}": q[k] for q in rows for k in ("completed", "losses", "abandoned", "calls")}
    f.hud._put(card, W / 2 - w / 2, 145, f.fade(0.2))


# ---- 9, 10 human attention -------------------------------------------------------------------------------------------
ATTENTION = Path("os/runs/attention/film.npz")
TRACKS = Path("os/runs/attention/film.atrk")
HEAT = np.array([(20, 60, 160), (30, 170, 200), (250, 210, 60), (240, 90, 30), (190, 10, 40)], float)
FULL = 0.20                                # people per m2 at the top of the colour scale
MAP_T0, MAP_T1 = 1.0, 10.0                 # seconds of the shot over which the twin's run passes


@lru_cache(maxsize=1)
def attention() -> dict:
    with np.load(ATTENTION, allow_pickle=True) as z:
        return {k: z[k] for k in z.files}


@lru_cache(maxsize=1)
def crowd_tracks():
    from spatialos.crowd.tracks import Tracks

    return Tracks(TRACKS)


def _grid(uv, z: float = 0.0) -> np.ndarray:
    """Street coordinates (N, 2) -> metres of the traffic grid (N, 3)."""
    from spatialos.crowd.frame import GROUND_M, to_enu

    xy = to_enu(np.asarray(uv, float).reshape(-1, 2))
    return np.column_stack([xy, np.full(len(xy), z + GROUND_M)]) - ORIGIN


def _cones(f, upto: float = np.inf, alpha: float = 1.0) -> int:
    """The views of the cameras that are on at second `upto` of the twin's run; returns how many."""
    n = 0
    for u, v, height, yaw, half, reach, on in attention()["cameras"][:, :7]:
        if on > upto:
            continue
        n += 1
        a = yaw + np.linspace(-half, half, 17)
        rim = np.column_stack([u + reach * np.cos(a), v + reach * np.sin(a)])
        foot, eye, edge = _grid((u, v), 0.3)[0], _grid((u, v), height)[0], _grid(rim, 0.3)
        tri = np.empty((16, 3, 7), np.float32)
        tri[:, 0, :3], tri[:, 1, :3], tri[:, 2, :3], tri[..., 3:6], tri[..., 6] = foot, edge[:-1], edge[1:], C_CAMERA, 0.30 * alpha
        f.view.fbo.depth_mask = False
        f.view._draw(f.view.face_prog, tri.reshape(-1, 7), "3f 4f", ("p", "col"), 4)
        f.view.fbo.depth_mask = True
        way = np.vstack([eye, edge, eye])
        lines = np.stack([way[:-1], way[1:]], axis=1).astype(np.float32)
        f.view.lines(lines, np.broadcast_to(np.array([*C_CAMERA, 0.95 * alpha], np.float32), (len(lines), 4)), 3.0)
        f.view.dots(eye[None], C_CAMERA, 9.0, outline="white", alpha=alpha, on_top=True)
    return n


def crowd_paint(f) -> None:
    f.shown["cameras"] = _cones(f, alpha=f.fade(1.0, 0.8))


def crowd_write(f) -> None:
    people = len(crowd_tracks().at(f.film.live(f)["crowd_s"]))
    f.shown["people"] = people
    counters(f.hud, "Human attention, One Times Square", GREEN, [("people, synthetic crowd", people, INK), ("cameras that count them", f.shown["cameras"], GREEN)], width=720)
    f.hud.legend(W - M, H - M, [("fill", tuple(int(255 * c) for c in C_CAMERA), "view of a camera")])


def _map_time(f) -> tuple[int, float]:
    """(row of the twin's run, its second) that the map shows."""
    t = attention()["t"]
    now = float(np.interp(f.s, (MAP_T0, MAP_T1), (t[0], t[-1])))
    return int(np.searchsorted(t, now, "right")) - 1, now


@lru_cache(maxsize=1)
def _map_cells(pose: Pose) -> tuple[np.ndarray, np.ndarray]:
    """Of every pixel of the map picture: its map cell (row, column), and whether it lies on the map."""
    from spatialos.crowd.frame import GROUND_M, to_street
    from tools.demo_video.gl import Camera

    cam = Camera.from_eye_target(pose.eye(), pose.target, pose.fov)
    back = np.linalg.inv(cam.matrix(W / H, 1.0, 5000.0))
    x, y = np.meshgrid((np.arange(W) + 0.5) / W * 2 - 1, 1 - (np.arange(H) + 0.5) / H * 2)
    ends = [np.stack([x, y, np.full_like(x, z), np.ones_like(x)], -1) @ back.T for z in (-1.0, 1.0)]
    a, b = (e[..., :3] / e[..., 3:] for e in ends)
    ground = GROUND_M - ORIGIN[2]
    at = a + (b - a) * ((ground - a[..., 2]) / (b[..., 2] - a[..., 2]))[..., None]
    uv = to_street(at[..., :2] + ORIGIN[:2])
    d = attention()
    i, j = (np.searchsorted(d[e], uv[..., k], "right") - 1 for k, e in enumerate(("edges_u", "edges_v")))
    inside = (i >= 0) & (j >= 0) & (i < len(d["edges_u"]) - 1) & (j < len(d["edges_v"]) - 1)
    return np.stack([np.clip(i, 0, len(d["edges_u"]) - 2), np.clip(j, 0, len(d["edges_v"]) - 2)]), inside


def _heat(rgb: np.ndarray, density: np.ndarray, pose: Pose, open_: np.ndarray) -> np.ndarray:
    (i, j), inside = _map_cells(pose)
    x = np.clip(np.nan_to_num(density[i, j]) / FULL, 0, 1)            # nan: nobody can walk there
    p = x * (len(HEAT) - 1)
    lo = np.minimum(p.astype(int), len(HEAT) - 2)
    color = HEAT[lo] + (p - lo)[..., None] * (HEAT[lo + 1] - HEAT[lo])
    a = (np.clip(x / 0.08, 0, 1) * 0.85 * open_ * inside)[..., None]
    return (rgb * (1 - a) + color * a).astype(np.uint8)


BAND = slice(345, 745)                     # the rows of the picture with the square; shown twice, the chart under them


def map_back(f, rgb, depth) -> np.ndarray:
    d = attention()
    k, _ = _map_time(f)
    open_ = depth > f.pose.dist - 3.0                                  # the ground, not roofs
    out = np.full_like(rgb, 250)
    out[:400] = _heat(rgb, d["truth"][k], f.pose, open_)[BAND]
    out[400:800] = _heat(twin_picture(depth, f.pose), d["twin"][k], f.pose, open_)[BAND]
    return out


def map_paint(f) -> None:
    pass


def map_write(f) -> None:
    d = attention()
    k, now = _map_time(f)
    hud = f.hud
    hud.d.rectangle((0, 397, W, 403), fill=(255, 255, 255, 255))
    on = int((d["cameras"][:, 6] <= now).sum())
    for y, head, sub, color in ((0, "Real world", "synthetic crowd, 10 m cells", INK), (400, "Digital twin", f"{len(d['stations'])} count stations, {on} cameras", BLUE)):
        card = Card(470, 100, 16)
        card.text(24, 34, head, 34, 700, color, "lm")
        card.text(24, 74, sub, 26, 500, GREY, "lm")
        hud._put(card, M, y + M, 1.0)
    scale = Card(330, 82, 14)
    for i in range(290):
        p = i / 290 * (len(HEAT) - 1)
        scale.rect(20 + i, 14, 21 + i, 36, 0, fill=tuple(int(a + p % 1 * (b - a)) for a, b in zip(HEAT[int(p)], HEAT[int(p) + 1])))
    scale.text(20, 58, "0", 24, 500, GREY, "lm")
    scale.text(310, 58, f"{FULL:g} people per m²", 24, 500, GREY, "rm")
    hud._put(scale, W - M - 330, M, 1.0)
    metric, t = d["metric"], d["t"]
    minute = (now - t[0]) / 60
    f.shown |= {"error": float(metric[k]), "cameras": on, "minute": minute}
    hud.text(60, 850, "Error where nobody measures", 36, 700, INK, "lm")
    hud.text(60, 940, f"{metric[k]:.0%}", 110, 700, BLUE, "lm")
    hud.text(330, 908, f"at the start {metric[0]:.0%}", 28, 500, GREY, "lm")
    hud.text(330, 946, f"median of {len(d['held_out'])} places", 28, 500, GREY, "lm")
    hud.text(330, 984, f"minute {minute:.0f} of {(t[-1] - t[0]) / 60:.0f}", 28, 500, GREY, "lm")
    x0, x1, y0, y1 = 760, W - 60, 850, 1036
    top = max(float(np.max(metric)) * 1.1, 0.01)
    place = lambda i: (x0 + (t[i] - t[0]) / (t[-1] - t[0]) * (x1 - x0), y1 - metric[i] / top * (y1 - y0))
    hud.d.line((x0, y1, x1, y1), fill=(150, 158, 172), width=3)
    first, last = d["cameras"][[0, -1], 6]
    if now >= first:                                                   # while the cameras are switched on, one after another
        a, b = (x0 + (c - t[0]) / (t[-1] - t[0]) * (x1 - x0) for c in (first, min(last, now)))
        hud.d.rectangle((a, y0, max(b, a + 2), y1), fill=(208, 236, 220, 255))
        hud.text(a + 8, y0 - 14, "cameras switch on", 24, 600, GREEN, "lm")
    way = [place(i) for i in range(k + 1)]
    if len(way) > 1:
        hud.d.line(way, fill=BLUE, width=7, joint="curve")
    x, y = way[-1]
    hud.d.ellipse((x - 11, y - 11, x + 11, y + 11), fill=BLUE)
    hud.text(x0, y1 + 24, "0 %", 22, 500, GREY, "lm")


# ---- 11 end ----------------------------------------------------------------------------------------------------------
def ending() -> list[dict]:
    """The numbers of the last card: value as shown, lines under it, and the files it comes from."""
    plain, _, patient, ours = totals()
    summary = json.loads(CROWD_SUMMARY.read_text())
    error = {k: f"{summary['held_out_error'][k][0]:.0%}" for k in ("0,0", "0,10")}
    report = CROWD_REPORT.read_text()
    if any(v not in report for v in error.values()):
        raise SystemExit(f"{CROWD_REPORT} and {CROWD_SUMMARY} differ")
    times = patient["calls_exact"] / ours["calls_exact"]
    of = lambda q: f"{FINAL / q['run']}/metrics.json"
    return [
        {"value": f"{ours['losses']:,}", "lines": ("losses of separation", f"{plain['losses']:,} without the OS"), "color": GREEN, "source": f"{of(ours)} and {of(plain)}: metrics.intrusions; {UAV_REPORT}"},
        {"value": f"{ours['completed']:,}", "lines": ("trips completed; asking", f"again for 600 s: {patient['completed']:,}"), "color": BLUE,
         "source": f"{of(ours)} and {of(patient)}: metrics.flights_completed; {UAV_REPORT}"},
        {"value": f">{100 * int(times // 100)}×", "lines": ("fewer reservation calls per trip", f"{ours['calls']} instead of {patient['calls']:,}"), "color": VIOLET,
         "source": f"{UAV_REPORT}, 'reservation calls per completed trip', rows {ours['run']} and {patient['run']}; exact ratio {times:.0f}, from reserve_calls / arrived flights in their bench.json"},
        {"value": error["0,10"], "lines": ("error where nobody measures;", f"{error['0,0']} without any sample"), "color": (20, 130, 130),
         "source": f"{CROWD_SUMMARY}: held_out_error 0,10 (10 cameras, no count station) and 0,0 (no samples), median; {summary['trials']} trials, {len(summary['worlds'])} synthetic crowds; {CROWD_REPORT}"},
    ]


def end_paint(f) -> None:
    paint_uavs(f)


def end_write(f) -> None:
    cells = ending()
    f.shown |= {f"end.{i}": c["value"] for i, c in enumerate(cells)}
    show, hud = f.fade(0.3), f.hud
    hud.wash(0.72 * show)
    head = Card(1060, 104, 20)
    head.text(530, 52, "Spatial OS, measured in simulation", 52, 700, INK, "mm")
    hud._put(head, W / 2 - 530, 250, show)
    w, gap = 446, 24
    for i, c in enumerate(cells):
        card = Card(w, 290, 20)
        card.rect(w / 2 - 40, 30, w / 2 + 40, 38, 4, fill=c["color"])
        card.text(w / 2, 124, c["value"], 92, 700, c["color"], "mm")
        for k, line in enumerate(c["lines"]):
            card.text(w / 2, 208 + 38 * k, line, 27, 500, INK, "mm")
        hud._put(card, W / 2 - (4 * w + 3 * gap) / 2 + i * (w + gap), 400, show)
    crowds = len(json.loads(CROWD_SUMMARY.read_text())["worlds"])
    note = Card(1460, 64, 14)
    note.text(730, 32, f"UAVs: one run each, seed 1. People: median of {crowds} synthetic crowds, 10 cameras. Pictures: NVIDIA Omniverse.", 26, 500, GREY, "mm")
    hud._put(note, W / 2 - 730, 736, f.fade(0.6))


# ---- where every number on the screen comes from ---------------------------------------------------------------------
_TRACE = "{runs}/{run}/trace.npz, at the second run_s of the frame: "
SOURCES = {
    "radar": _TRACE + "detections of the last finished step (radar, radar_off)", "reports": _TRACE + "UAVs in the world, each reports once per step (pos_fid)",
    "tracked": _TRACE + "UAVs in the world (pos_fid)", "cells": _TRACE + "cells of the reservations that are not past yet (claims, cells)",
    "losses": _TRACE + "losses that began since the shot's first second (losses)", "airborne": _TRACE + "steps, column airborne", "waiting": _TRACE + "flights asked for and not departed (flights)",
    "km": _TRACE + "origin to destination, straight (flights)", "route_cells": _TRACE + "rows of its reservation (claims, cells)",
    "uav": _TRACE + "number of the UAV (claims)", "asked": _TRACE + "step granted minus steps in the queue (claims)", "granted": _TRACE + "step granted (claims)",
    "queued": _TRACE + "steps in the queue (claims)", "in_queue_now": _TRACE + "steps since it asked (claims)", "taken_now": _TRACE + "cells of its route that others hold if it started now (claims, cells)",
    "held_by": _TRACE + "reservations that hold them (claims, cells)", "people": f"{TRACKS}: people at the track second in live.jsonl", "cameras": f"{ATTENTION}: cameras that are on",
    "error": f"{ATTENTION}: metric", "minute": f"{ATTENTION}: t",
}


def numbers(rows: list[dict]) -> list[dict]:
    """`rows`: the numbers shown on every frame (frames.jsonl). One entry per number and shot, with first and last value."""
    out = []
    by_shot: dict[str, list] = {}
    for r in rows:
        by_shot.setdefault(r["shot"], []).append(r)
    d = attention()
    for shot, label, value, source in (
            ("sample", "length of a time step", "1 s", f"{RUNS / WITH}/config.yaml: time.tick_s"),
            ("twin, with", "cells drawn ahead of a UAV", f"{AHEAD_S} s", "sos/omni/scenes.py: AHEAD_S, a choice of the film"),
            ("without", "closer than 10 m, 5 m in height", "10 m, 5 m", f"{RUNS / WITHOUT}/config.yaml: separation.d_h_m, d_v_m"),
            ("without, with", "UAVs at", "6×", "sos/omni/scenes.py: SHOTS, speed"), ("wait", "UAVs at", "7×", "sos/omni/scenes.py: SHOTS, speed"),
            ("totals", "30 minutes", "1800 s", f"{RUNS / WITH}/config.yaml: scenario.measure_s"),
            ("totals", "asks again for, waits for", "600 s", f"{UAV_REPORT}, how to read the numbers; {RUNS / WITH}/config.yaml: os.max_wait_steps"),
            ("totals", "trips asked for", "4,123", f"{UAV_REPORT}, 'trips asked'; {FINAL}/nyc_s1k_high_*/metrics.json: metrics.flights_spawned"),
            ("totals", "1,000 UAVs in the air at a time", "1000", f"{RUNS / WITH}/config.yaml: scenario.airborne_target"),
            ("end", "median of synthetic crowds", len(json.loads(CROWD_SUMMARY.read_text())["worlds"]), f"{CROWD_SUMMARY}: worlds"),
            ("map", "at the start", f"{d['metric'][0]:.0%}", f"{ATTENTION}: metric, first second"), ("map", "count stations", len(d["stations"]), f"{ATTENTION}: stations"),
            ("map", "median of places", len(d["held_out"]), f"{ATTENTION}: held_out"), ("map", "cells", "10 m", f"{ATTENTION}: edges_u, edges_v"),
            ("map", "top of the colour scale", f"{FULL:g} people per m²", "sos/omni/scenes.py: FULL, a choice of the film")):
        out.append({"shot": shot, "number": label, "first": value, "last": value, "source": source})
    final = {f"end.{i}": c for i, c in enumerate(ending())}
    for shot, frames in by_shot.items():
        for key in dict.fromkeys(k for r in frames for k in r["shown"]):
            seen = [(r["video_s"], r["shown"][key]) for r in frames if key in r["shown"]]
            if key in final:
                source, extra = final[key]["source"], {"label": ", ".join(final[key]["lines"])}
            elif "." in key:
                run, what = key.split(".")
                field = {"completed": "metrics.flights_completed", "losses": "metrics.intrusions", "abandoned": "metrics.end_reasons without arrived and no_route", "calls": ""}[what]
                source = f"{FINAL / run}/metrics.json: {field}; {UAV_REPORT}" if field else f"{UAV_REPORT}, 'reservation calls per completed trip'; {FINAL / run}/bench.json: reserve_calls / arrived flights"
                extra = {}
            else:
                source, extra = SOURCES[key].format(runs=RUNS, run=frames[0]["run"]), {}
            out.append({"shot": shot, "number": key, "from_s": seen[0][0], "first": seen[0][1], "to_s": seen[-1][0], "last": seen[-1][1], "source": source, **extra})
    return out


# ---- the shots --------------------------------------------------------------------------------------------------------
_A, _B, _C, _D = (Pose((1950, 2250, 150), 3000, -96, 36), Pose((1990, 2120, 250), 2250, -101, 37), Pose((1995, 2060, 300), 1800, -106, 39),
                  Pose((1995, 2011, 300), 1500, -111, 41))
_OVER = Pose((2000, 2050, 250), 2300, -72, 44), Pose((2000, 2050, 250), 2150, -62, 44)
_HIGH = Pose((2000, 2100, 100), 3700, -94, 52), Pose((2000, 2100, 100), 3350, -90, 52)
_CROWD = from_eye((507, 486, 24), (511, 392, 0), 46), from_eye((507, 474, 20), (511, 384, 0), 46)
_MAP = from_eye((500, 400, 620), (505, 400, 0), 24)
T_LOOP, T_BOTH = 1210.0, 1215.0
SHOTS = [
    Shot("title", 4.5, _A, _B, run=WITH, t0=T_LOOP, people=200),
    Shot("sample", 8, _B, _C, run=WITH, t0=T_LOOP + 4.5),
    Shot("twin", 9, _C, _D, run=WITH, t0=T_LOOP + 12.5),
    Shot("grant", 9, *GRANT_VIEW, run=WITH, t0=GRANT_T0, speed=GRANT_SPEED),
    Shot("without", 9, *_OVER, run=WITHOUT, t0=T_BOTH, speed=6),
    Shot("with", 9, *_OVER, run=WITH, t0=T_BOTH, speed=6, picture_of="without"),
    Shot("wait", 12, *WAIT_VIEW, run=WITH, t0=WAIT_T0, speed=WAIT_SPEED),
    Shot("totals", 7, *_HIGH, run=WITH, t0=1300.0, picture_of="end"),
    Shot("crowd", 9, *_CROWD, crowd=True, crowd_t0=40.0),
    Shot("map", 12, _MAP, _MAP, crowd=True, crowd_t0=90.0, still=True),
    Shot("end", 7, *_HIGH, run=WITH, t0=1300.0),
]
DRAW = {"title": (title_paint, title_write), "sample": (sample_paint, sample_write), "twin": (twin_paint, twin_write),
        "without": (without_paint, without_write), "with": (with_paint, with_write),
        "grant": (grant_paint, grant_write), "wait": (wait_paint, wait_write), "totals": (totals_paint, totals_write),
        "crowd": (crowd_paint, crowd_write), "map": (map_paint, map_write), "end": (end_paint, end_write)}
BACK = {"twin": twin_back, "map": map_back}
