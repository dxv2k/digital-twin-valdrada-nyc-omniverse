"""Renders the demo video from recorded traces. See docs/spatialos/demo-video.md.

    uv run --with moderngl==5.12.0 python -m tools.demo_video.render                 # out/demo/spatialos-demo.mp4
    uv run --with moderngl==5.12.0 python -m tools.demo_video.render --still 12.5 40 # single frames as png
"""
from __future__ import annotations

import argparse
import colorsys
import json
import subprocess
from pathlib import Path
from time import perf_counter

import numpy as np
from PIL import Image

from spatialos.config import grid_of, load_config
from spatialos.kernel.calls import ActorState
from tools.demo_video.data import GROUND_M, STEP_S, Trace, result_numbers
from tools.demo_video.gl import DISC, GLOW, RING, Camera, Renderer, Voxels, gpu_context
from tools.demo_video.hud import AMBER, CYAN, DIM, RED, WHITE, Hud, font

W, H, FPS = 1920, 1080, 30
GPU = "RTX 2070"
REPO = Path(__file__).resolve().parents[2]
DRONE_SCALE = 7.5                    # the glyph is 2 m across; drawn enlarged to be visible
T0 = 600.0                           # start of the measured window (scenario.warmup_s)
CENTER = (500.0, 500.0, 30.0)
FAULT_RUN = "s_small_D_lost_link_1"

rgb = lambda c: np.array(c, dtype=np.float32) / 255.0
C_DRONE, C_RED, C_AMBER, C_CYAN, C_PAD = rgb((226, 240, 255)), rgb(RED), rgb(AMBER), rgb(CYAN), rgb((120, 150, 190))


def smooth(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def tube_color(fid: int) -> np.ndarray:
    """Cool hues only (green to violet): red and amber are states."""
    hue = 0.36 + 0.44 * ((fid * 0.618034) % 1.0)
    return np.array(colorsys.hls_to_rgb(hue, 0.66, 0.80), dtype=np.float32)


def rgba(color, alpha, n: int) -> np.ndarray:
    out = np.empty((n, 4), dtype=np.float32)
    out[:, :3] = color
    out[:, 3] = alpha
    return out


def circle(x, y, z, r, n=40) -> np.ndarray:
    a = np.linspace(0, 2 * np.pi, n + 1)
    p = np.column_stack([x + r * np.cos(a), y + r * np.sin(a), np.full(n + 1, z)])
    return np.stack([p[:-1], p[1:]], axis=1)


class View:
    """Draws one run at one time into one renderer."""

    def __init__(self, renderer: Renderer, trace: Trace, voxel) -> None:
        self.r, self.tr, self.voxel = renderer, trace, voxel
        self.pad_rings = np.concatenate([circle(x, y, 0.8, 8.0) for x, y, _ in trace.pads])
        self._cache: tuple[int, list] = (-1, [])

    def tubes(self, tick: int, airborne: set[int], dim: float) -> tuple[list, np.ndarray]:
        """[(quads, normals, colours)], outline segments with colours, for the claims of the drones in the air."""
        if self._cache[0] != tick:
            own, closed = self.tr.tubes(tick)
            self._cache = tick, [(fid, Voxels(all_, self.voxel), now) for fid, (all_, now) in own.items()] + [
                (0, Voxels(closed, self.voxel), closed)]
        faces, edges = [], []
        for fid, vox, now in self._cache[1]:
            if not len(vox.quads) or (fid and fid not in airborne):
                continue
            color = tube_color(fid) if fid else C_RED
            col = rgba(color, 0.13 if not fid else 0.055 * dim, len(vox.quads))
            if fid:                              # the part that is valid at this moment is denser
                col[now[tuple(vox.cell.T)], 3] = 0.22 * dim
            faces.append((vox.quads, vox.normals, col))
            edges.append((vox.edges, rgba(color, 0.55 if not fid else 0.34 * dim, len(vox.edges))))
        return faces, edges

    def draw(self, t: float, cam: Camera, claims: bool, trail_s: float = 5.0, dim: float = 1.0,
             lost: int = 0, flash_s: float = 1.2) -> dict:
        r, tr = self.r, self.tr
        pos = tr.at(t)
        here = ~np.isnan(pos[:, 0])
        up = here & (pos[:, 2] >= GROUND_M)
        airborne = set(tr.fids[up].tolist())
        state = tr.state(t) if claims else {}
        own, closed = tr.tubes(int(t)) if claims else ({}, None)
        r.begin(cam)
        r.lines(self.pad_rings, rgba(C_PAD, 0.75, len(self.pad_rings)), 1.6)

        colors = np.tile(C_DRONE, (len(pos), 1))
        waiting, refused_now = [], []
        last_refusal = {}
        for tick, fid in tr.refused:
            if tick <= t:
                last_refusal[fid] = tick
        for i in np.nonzero(here)[0]:
            fid = int(tr.fids[i])
            if fid == lost:
                colors[i] = C_RED
            elif up[i]:
                if claims:
                    colors[i] = 0.45 * C_DRONE + 0.55 * tube_color(fid)
                if state.get(fid) == ActorState.HOLDING:
                    colors[i] = C_AMBER
            else:
                waiting.append(fid)
                if claims and fid not in own and fid in last_refusal:
                    colors[i] = C_AMBER
                    refused_now.append(i)

        # shadow line to the ground, so that the height can be read
        p = pos[up]
        if len(p):
            stems = np.stack([p, p * (1, 1, 0) + (0, 0, 0.5)], axis=1)
            c = np.empty((len(p), 2, 4), dtype=np.float32)
            c[:, :, :3] = colors[up][:, None]
            c[:, 0, 3], c[:, 1, 3] = 0.30, 0.10
            r.lines(stems, c, 1.0)
            r.marks(stems[:, 1], rgba((0.0, 0.0, 0.0), 0.45, len(p)), 5.0, DISC)

        if claims:
            faces, edges = self.tubes(int(t), airborne, dim)
            if faces:
                r.faces(*(np.concatenate(x) for x in zip(*faces)))
                r.lines(np.concatenate([e for e, _ in edges]), np.concatenate([c for _, c in edges]), 1.2)

        trail = tr.trails(t, trail_s)[:, up]
        if trail.shape[1]:
            seg = np.stack([trail[:-1], trail[1:]], axis=2).reshape(-1, 2, 3)
            ok = ~np.isnan(seg).any(axis=(1, 2))
            n = trail.shape[0] - 1
            fade = np.linspace(0.0, 0.85, n + 1) ** 1.5
            c = np.empty((n, trail.shape[1], 2, 4), dtype=np.float32)
            c[..., :3] = colors[up][None, :, None]
            c[:, :, 0, 3], c[:, :, 1, 3] = fade[:-1, None], fade[1:, None]
            r.lines(seg[ok], c.reshape(-1, 2, 4)[ok], 2.4)

        if refused_now:
            r.marks(pos[refused_now] + (0, 0, 1), rgba(C_AMBER, 0.55, len(refused_now)), 26, GLOW)
        r.marks(p, rgba(colors[up], 0.35, len(p)) if len(p) else p, 20, GLOW)
        vel = tr.at(t + 0.2) - tr.at(t - 0.2)
        yaw = np.arctan2(vel[:, 1], vel[:, 0])
        yaw = np.where(np.isnan(yaw), 0.0, yaw)
        lift = pos + (0, 0, 1.5)
        r.drones(lift[here], yaw[here], colors[here], np.where(up[here], DRONE_SCALE, DRONE_SCALE * 0.8))

        self._flashes(t, flash_s)
        return {"airborne": len(airborne), "waiting": waiting, "state": state, "own": own, "pos": pos}

    def _flashes(self, t: float, flash_s: float) -> None:
        """Red ring on every pair inside the separation, fading for `flash_s` after it; collisions brighter."""
        tr, r = self.tr, self.r
        for rows, collision in ((tr.intrusions, False), (tr.collisions, True)):
            start, end = rows[:, 2] * STEP_S, rows[:, 3] * STEP_S
            for a, b, k0, k1 in rows[(start <= t) & (end + flash_s >= t) & (start >= tr.t0 - 1e-9)].tolist():
                s, e = k0 * STEP_S, k1 * STEP_S
                at = [q for q in (tr.position(a, min(t, e)), tr.position(b, min(t, e))) if q is not None]
                if not at:
                    continue
                at = np.mean(at, axis=0)[None]
                fade = 1.0 if t <= e else 1.0 - (t - e) / flash_s
                grow = min((t - s) / flash_s, 1.0)
                if collision:
                    r.marks(at, rgba(C_RED, 0.95 * fade, 1), 46, GLOW, True)
                    r.marks(at, rgba((1.0, 0.92, 0.85), 0.9 * fade, 1), 9, DISC, True)
                else:
                    r.marks(at, rgba(C_RED, 0.55 * fade, 1), 40, GLOW, True)
                    r.marks(at, rgba(C_RED, fade, 1), 17 + 15 * grow, RING, True)


class Film:
    """The seven scenes. A film of another scenario (nyc.py) changes the names, the windows and the cameras."""
    scenario = "s_small"
    headline, tagline = "Spatial OS kernel PoC", "drones share city airspace through claims"
    title_light = 0.30                           # brightness of the picture behind the title
    fault_run = FAULT_RUN
    play_from = T0                               # simulation time at which the scenes with and without claims begin
    fault_window = (1178.0, 1230.0)              # simulation time of the lost-link scene

    def __init__(self, traces: Path, runs: Path) -> None:
        name = self.scenario
        cfg = load_config(runs / f"{name}_D_1" / "config.yaml")
        self.grid = grid_of(cfg)
        self.voxel = self.grid.voxel_size
        self.pair_rule = f"pair within {cfg.separation.d_h_m:.0f} m × {cfg.separation.d_v_m:.0f} m"
        self.measured = f"whole run, {cfg.scenario.measure_s:,} s"
        self.numbers = self.read_numbers(runs)
        self.n = {k: v["value"] for k, v in self.numbers.items()}
        self.b = Trace(traces / f"{name}_B_1", T0, self.play_from + 162.0)
        self.d = Trace(traces / f"{name}_D_1", T0, self.play_from + 162.0)
        self.f = Trace(traces / self.fault_run, *self.fault_window)
        self.lost_at, self.lost_fid = self.f.faults[0].tolist()
        full, half = self.renderers()
        self.full = {k: View(full, t, self.voxel) for k, t in (("b", self.b), ("d", self.d), ("f", self.f))}
        self.half = {k: View(half, t, self.voxel) for k, t in (("b", self.b), ("d", self.d))}
        self.scenes = [("title", 3.0, self.title), ("city", 8.0, self.city), ("without", 20.0, self.without),
                       ("with", 20.0, self.with_claims), ("side", 16.0, self.side), ("fault", 25.0, self.fault),
                       ("end", 6.0, self.end)]
        self.duration = sum(s[1] for s in self.scenes)
        self.log: dict = {}                       # what the last frame showed, for checking against the files

    def read_numbers(self, runs: Path) -> dict:
        return result_numbers(REPO, runs)

    def renderers(self) -> list:
        """One for the whole frame, one for half of it."""
        ctx = gpu_context(GPU)
        return [Renderer(ctx, self.d.static, self.voxel, w, H) for w in (W, W // 2)]

    def frame(self, time_s: float) -> np.ndarray:
        start = 0.0
        for name, length, draw in self.scenes:
            if time_s < start + length or name == "end":
                s = time_s - start
                self.log = {"video_s": round(time_s, 3), "scene": name}
                out = draw(s, length)
                fade = min(smooth((s + 1 / FPS) / 0.35), 1.0 if name == "end" else smooth((length - s) / 0.35))
                return out if fade >= 1.0 else (out * (0.04 + 0.96 * fade)).astype(np.uint8)
            start += length
        raise AssertionError

    # ---- cameras
    def cam_title(self, s: float) -> Camera:
        return Camera(CENTER, -80 + 1.5 * s, 30, 1750, W / H)

    def cam_city(self, w: float) -> Camera:
        return Camera((500, 500, 40), -112 + 44 * w, 33 + 8 * w, 2250, W / H, shift=(-0.07, 0.05))

    def camera(self, s: float) -> Camera:
        return Camera(CENTER, -68.0 + 0.45 * s, 41.0, 2320.0, W / H, shift=(0.0, 0.07))

    def cam_side(self, s: float) -> Camera:
        return Camera(CENTER, -68.0 + 0.45 * s, 48.0, 3400.0, (W // 2) / H, shift=(0.0, 0.05))

    def cam_fault(self, s: float, t: float) -> Camera:
        w = smooth((t - 1200) / 12)
        return Camera((740 - 60 * w, 400 - 10 * w, 50), -75 + 0.4 * s, 40, 1250 + 420 * w, W / H, shift=(-0.06, 0.02))

    # ---- 1
    def title(self, s, length) -> np.ndarray:
        r = self.full["d"].r
        r.begin(self.cam_title(s))
        h = Hud((r.end() * self.title_light).astype(np.uint8))
        h.text(W / 2, H / 2 - 58, self.headline, 92, 700, WHITE, "mm")
        h.text(W / 2, H / 2 + 46, self.tagline, 46, 500, CYAN, "mm")
        return h.array()

    # ---- 2
    def city(self, s, length) -> np.ndarray:
        view, g = self.full["d"], self.grid
        r = view.r
        cam = self.cam_city(smooth(s / length))
        r.begin(cam)
        r.lines(view.pad_rings, rgba(C_CYAN, 0.95, len(view.pad_rings)), 2.4)
        sx, sy, _ = g.size_m
        names = ("0–90°", "90–180°", "180–270°", "270–360°")
        labels = []
        clear = max(cam.project((sx, y, g.size_m[2]), W, H)[0] for y in (0, sy)) + 74      # right of the outlines
        for i, iz in enumerate(g.cruise_layers):
            a = smooth((s - 1.6 - 0.7 * i) / 0.6)
            if a <= 0:
                continue
            z = g.layer_center_z(iz)
            color = tube_color(i * 3 + 1)
            q = np.array([[(0, 0, z), (sx, 0, z), (sx, sy, z), (0, sy, z)]], dtype=np.float32)
            r.faces(q, np.array([(0.0, 0.0, 1.0)]), rgba(color, 0.055 * a, 1))
            r.lines(np.stack([q[0], np.roll(q[0], -1, axis=0)], axis=1), rgba(color, 0.95 * a, 4), 2.4)
            labels.append((cam.project((sx, 0, z), W, H), f"{z:.0f} m   heading {names[i]}", color, a))
        h = Hud(r.end())
        h.title(48, 44, "The city", f"{self.scenario} · {sx:,.0f} × {sy:,.0f} m · {len(self.d.pads)} pads")
        for i, ((x, y), text, color, a) in enumerate(labels):
            ly = 560 - 46 * i
            c = tuple(int(255 * v) for v in color)
            tx = min(clear, W - 48 - font(24, 600).getlength(text))
            h.d.line((x, y, tx - 24, ly, tx - 8, ly), fill=(*c, int(230 * a)), width=2)
            h.text(tx, ly, text, 24, 600, c, "lm", a)
        h.legend(W - 48, H - 44, [("ring", CYAN, "pad"), ("fill", (110, 200, 220), "cruise layer")])
        return h.array()

    # ---- 3
    def header(self, h: Hud, head, sub, t, speed) -> None:
        h.title(48, 44, head, sub)
        h.clock(W - 48, 44, t, speed)
        h.block((0, 0, 700, 160), (W - 380, 0, W, 116))

    def without(self, s, length) -> np.ndarray:
        t, tr, view = self.play_from + 2.0 * s, self.b, self.full["b"]
        cam = self.camera(s)
        info = view.draw(t, cam, False)
        h = Hud(view.r.end())
        self.header(h, "Without claims", f"condition B · {self.scenario} · seed 1", t, "2×")
        for a, b, k0, _ in tr.collisions[(tr.collisions[:, 2] >= T0 * 10)].tolist():
            age = t - k0 * STEP_S
            if 0 <= age < 2.4 and (p := tr.position(a, min(t, k0 * STEP_S + 0.5))) is not None:
                h.callout(cam.project(p, W, H), ["collision"], RED, 1.0 - max(age - 1.6, 0) / 0.8)
        n_i, n_c = tr.count(tr.intrusions, t), tr.count(tr.collisions, t)
        h.cards(48, H - 172, [("intrusions", str(n_i), RED), ("collisions", str(n_c), RED),
                              ("given up", str(tr.given_up(t)), WHITE), ("airborne", str(info["airborne"]), WHITE)])
        h.legend(W - 48, H - 44, [("ring", RED, self.pair_rule), ("none", DIM, "drones enlarged")])
        self.log |= {"t": t, "intrusions": n_i, "collisions": n_c, "given_up": tr.given_up(t), "airborne": info["airborne"]}
        return h.array()

    # ---- 4
    def refusal_labels(self, h: Hud, cam: Camera, t: float) -> None:
        tr = self.d
        by_fid: dict[int, list[int]] = {}
        for tick, fid in tr.refused:
            if tick <= t:
                by_fid.setdefault(fid, []).append(tick)
        ended = {int(f[0]): f[4] for f, why in zip(tr.flights, tr.reasons) if why == "max_ground_delay"}
        own, _ = tr.tubes(int(t))
        for fid, ticks in by_fid.items():
            pad = tr.pads[int(tr.flights[int(np.nonzero(tr.flights[:, 0] == fid)[0][0]), 6])]
            at = cam.project(pad, W, H)
            end = ended.get(fid)
            if end is not None and end <= t:
                if t - end < 2.4:
                    h.callout(at, ["gives up"], WHITE, 1.0 - max(t - end - 1.4, 0))
            elif fid not in own and t - ticks[-1] < 3.0:
                h.callout(at, [f"refused ×{len(ticks)}"], AMBER)

    def with_claims(self, s, length) -> np.ndarray:
        t, tr, view = self.play_from + 2.0 * s, self.d, self.full["d"]
        cam = self.camera(s)
        info = view.draw(t, cam, True)
        h = Hud(view.r.end())
        self.header(h, "With claims", f"condition D · {self.scenario} · seed 1", t, "2×")
        self.refusal_labels(h, cam, t)
        n_i, n_c = tr.count(tr.intrusions, t), tr.count(tr.collisions, t)
        h.cards(48, H - 172, [("intrusions", str(n_i), CYAN), ("collisions", str(n_c), CYAN),
                              ("given up", str(tr.given_up(t)), AMBER), ("airborne", str(info["airborne"]), WHITE),
                              ("on pads", str(len(info["waiting"])), WHITE)])
        h.legend(W - 48, H - 44, [("fill", CYAN, "claimed tube"), ("disc", AMBER, "refused, on pad"),
                                  ("none", DIM, "drones enlarged")])
        self.log |= {"t": t, "intrusions": n_i, "collisions": n_c, "given_up": tr.given_up(t),
                     "airborne": info["airborne"], "waiting": len(info["waiting"])}
        return h.array()

    # ---- 5
    def side(self, s, length) -> np.ndarray:
        run = 12.0
        t = self.play_from + 40.0 + 10.0 * min(s, run)
        cam = self.cam_side(s)
        total = smooth((s - run - 0.2) / 0.4)
        halves = []
        for key, tr, head, sub in (("b", self.b, "Without claims", "condition B"), ("d", self.d, "With claims", "condition D")):
            view = self.half[key]
            info = view.draw(t, cam, key == "d", trail_s=8.0, dim=0.8, flash_s=4.0)
            h = Hud(view.r.end())
            h.title(48, 44, head, sub, right=key == "d")
            n_i, n_c, n_g = tr.count(tr.intrusions, t), tr.count(tr.collisions, t), tr.given_up(t)
            hot = RED if key == "b" else CYAN
            h.cards(48, H - 172, [("intrusions", str(n_i), hot), ("collisions", str(n_c), hot),
                                  ("given up", str(n_g), WHITE if key == "b" else AMBER),
                                  ("airborne", str(info["airborne"]), WHITE)], 216)
            self.log[key] = {"intrusions": n_i, "collisions": n_c, "given_up": n_g, "airborne": info["airborne"]}
            if total > 0:
                m = {k: self.n[f"{self.scenario}_{key.upper()}_1_{k}"]
                     for k in ("intrusions", "collisions", "flights_rejected", "flights_completed")}
                h.d.rectangle((0, 0, W // 2, H), fill=(6, 10, 18, int(150 * total)))
                h.panel(120, 300, 840, 720, (9, 14, 24, int(240 * total)))
                h.text(480, 346, self.measured, 30, 600, DIM, "mm", total)
                for i, (label, value, color) in enumerate((
                        ("intrusions", m["intrusions"], hot), ("collisions", m["collisions"], hot),
                        ("flights given up", m["flights_rejected"], WHITE if key == "b" else AMBER),
                        ("flights completed", m["flights_completed"], WHITE))):
                    y = 420 + 78 * i
                    h.text(180, y, label, 34, 500, WHITE, "lm", total)
                    h.text(780, y, f"{value:,}", 50, 700, color, "rm", total)
            halves.append(h.array())
        out = np.concatenate(halves, axis=1)
        h = Hud(out)
        h.d.line((W / 2, 0, W / 2, H), fill=(140, 160, 190, 255), width=3)
        h.clock(W / 2 + 150, 44, t, "10×")
        self.log["t"] = t
        return h.array()

    # ---- 6
    def fault(self, s, length) -> np.ndarray:
        tr, view, fid, off = self.f, self.full["f"], self.lost_fid, self.lost_at
        t = tr.t0 + 2.0 * s
        cam = self.cam_fault(s, t)
        lost = fid if t >= off else 0
        info = view.draw(t, cam, True, dim=0.55, lost=lost)
        region = tr.contingency_of(fid, t)
        if region:
            ring = circle(region[0], region[1], 1.5, region[2], 96)
            view.r.lines(ring, rgba(C_RED, 0.95, len(ring)), 3.0)
        h = Hud(view.r.end())
        self.header(h, "Fault: lost link", f"condition D · {self.scenario} · seed 1", t, "2×")
        self.fault_log(h, t)
        state = info["state"]
        at = tr.position(fid, t)
        kernel_state = state.get(fid)
        if at is not None:
            if kernel_state == ActorState.LOST:
                label, color = ["LOST", "claim CONTINGENT"], RED
            elif t >= off:
                label, color = ["link lost, silent"], RED
            else:
                label, color = [f"flight {fid}"], WHITE
            if region:
                label.append(f"volume R = {region[2]:.0f} m")
            h.callout(cam.project(at, W, H), label, color, size=25, dx=230, dy=45)
        signalled = {}
        for tick, f, name, cause in tr.signals:
            if name == "SIG_HOLD" and cause == "contingency" and off <= tick <= t:
                signalled[f] = tick
        for f, tick in signalled.items():
            p = tr.position(f, t)
            if f == fid or p is None or p[2] < GROUND_M:
                continue
            holding = state.get(f) == ActorState.HOLDING
            if holding or t - tick < 3.0:
                h.callout(cam.project(p, W, H), (["SIG_HOLD"] if t - tick < 3.0 else []) + (["HOLDING"] if holding else []),
                          AMBER)
        n_i, n_c = tr.count(tr.intrusions, t), tr.count(tr.collisions, t)
        holding = [f for f, st in state.items() if st == ActorState.HOLDING]
        h.cards(48, H - 172, [("intrusions", str(n_i), CYAN), ("collisions", str(n_c), CYAN),
                              ("holding", str(len(holding)), AMBER), ("airborne", str(info["airborne"]), WHITE)])
        h.legend(W - 48, H - 44, [("fill", RED, "contingency volume"), ("disc", AMBER, "holding, or refused on pad"),
                                  ("fill", CYAN, "claimed tube")])
        self.log |= {"t": t, "intrusions": n_i, "collisions": n_c, "holding": holding, "airborne": info["airborne"],
                     "lost_state": None if kernel_state is None else kernel_state.name,
                     "radius": None if region is None else region[2], "signalled": signalled}
        return h.array()

    def fault_log(self, h: Hud, t: float) -> None:
        """Kernel events so far, newest last."""
        tr, fid = self.f, self.lost_fid
        rows = [(self.lost_at, f"flight {fid}: link lost", RED)]
        lost = next(k for k, f, st in tr.transitions if f == fid and st == ActorState.LOST)
        rows.append((lost, f"flight {fid}: LOST, CONTINGENT", RED))
        c = tr.contingency[tr.contingency[:, 1] == fid]
        rows.append((int(c[c[:, 4] > c[0, 4], 0].min()), "volume grows", RED))
        rows.append((int(c[c[:, 4] >= c[:, 4].max(), 0].min()), f"volume at {c[:, 4].max():.0f} m", RED))
        rows += [(k, f"flight {f}: HOLDING", AMBER) for k, f, st in tr.transitions
                 if st == ActorState.HOLDING and k >= lost]
        rows = [r for r in sorted(rows, key=lambda r: r[0]) if r[0] <= t][-10:]
        if not rows:
            return
        x, y = W - 48 - 450, 136
        h.panel(x, y, W - 48, y + 24 + 36 * len(rows))
        for i, (tick, text, color) in enumerate(rows):
            h.text(x + 22, y + 30 + 36 * i, str(tick), 23, 500, DIM, "lm")
            h.text(x + 92, y + 30 + 36 * i, text, 23, 600, color, "lm")
        h.block((x, y, W, y + 24 + 36 * len(rows)))

    # ---- 7
    def end_cells(self) -> tuple:
        """(label, [(text, colour)], line below) of the four cells of the end card."""
        n = self.n
        share = " / ".join(f"{n[k + '_given_up_pct']:.0f}" for k in ("s_small", "s1k", "s10k"))
        return (
            ("Intrusions, s1k", [(f"{n['s1k_B_intrusions']:,.0f}", RED), ("→", DIM), (f"{n['s1k_D_intrusions']:,.0f}", CYAN)],
             f"without → with claims · airborne {n['s1k_B_airborne']:,.0f} → {n['s1k_D_airborne']:,.0f}"),
            ("Flights given up with claims", [(f"{share} %", AMBER)],
             "s_small / s1k / s10k"),
            ("Real-time factor, s10k", [(f"{n['s10k_rtf']:.1f}×", WHITE)], "condition E · one CPU core"),
            ("Tests", [(f"{n['tests_passed']} pass", WHITE)], "uv run pytest"),
        )

    def end(self, s, length) -> np.ndarray:
        h = Hud(np.full((H, W, 3), (8, 12, 20), dtype=np.uint8))
        h.text(W / 2, 128, "What the PoC measured", 60, 700, WHITE, "mm")
        cw, ch, gap = 820, 340, 40
        x0, y0 = (W - 2 * cw - gap) / 2, 236
        for i, (label, parts, sub) in enumerate(self.end_cells()):
            a = smooth((s - 0.15 * i) / 0.4)
            x, y = x0 + (i % 2) * (cw + gap), y0 + (i // 2) * (ch + gap)
            h.panel(x, y, x + cw, y + ch, (20, 29, 45, int(255 * a)), 18)
            h.text(x + cw / 2, y + 68, label, 34, 600, DIM, "mm", a)
            widths = [font(100, 700).getlength(p) for p, _ in parts]
            at = x + cw / 2 - (sum(widths) + 28 * (len(parts) - 1)) / 2
            for (p, color), w in zip(parts, widths):
                h.text(at, y + 172, p, 100, 700, color, "lm", a)
                at += w + 28
            h.text(x + cw / 2, y + 278, sub, 28, 500, WHITE, "mm", a)
        return h.array()


def encoder(path: Path) -> subprocess.Popen:
    return subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-threads", "2", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264",
         "-threads", "2", "-preset", "medium", "-crf", "18", "-colorspace", "bt709", "-color_primaries", "bt709",
         "-color_trc", "bt709", "-movflags", "+faststart", str(path)], stdin=subprocess.PIPE)


def write_video(film: Film, out: Path) -> None:
    n, begin = round(film.duration * FPS), perf_counter()
    enc = encoder(out)
    with open(out.parent / "frames.jsonl", "w") as log:           # the numbers shown on every frame
        for i in range(n):
            enc.stdin.write(film.frame(i / FPS).tobytes())
            log.write(json.dumps(film.log, default=str) + "\n")
            if i % 300 == 0:
                print(f"frame {i}/{n}  {perf_counter() - begin:.0f} s", flush=True)
    enc.stdin.close()
    if enc.wait():
        raise SystemExit("ffmpeg failed")
    print(out, f"{n} frames, {perf_counter() - begin:.0f} s")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--traces", type=Path, default=REPO / "out/demo/trace")
    p.add_argument("--runs", type=Path, default=REPO / "runs/main")
    p.add_argument("--out", type=Path, default=REPO / "out/demo/spatialos-demo.mp4")
    p.add_argument("--still", type=float, nargs="+", help="video times [s]: write png frames instead of the video")
    args = p.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    film = Film(args.traces, args.runs)
    (args.out.parent / "numbers.json").write_text(json.dumps(film.numbers, indent=1, ensure_ascii=False) + "\n")
    if args.still:
        for t in args.still:
            Image.fromarray(film.frame(t)).save(args.out.parent / f"preview_{t:06.2f}.png")
            print(json.dumps(film.log, default=str))
        return
    write_video(film, args.out)


if __name__ == "__main__":
    main()
