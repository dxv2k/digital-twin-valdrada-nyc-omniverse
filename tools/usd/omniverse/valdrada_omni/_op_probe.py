"""TEMPORARY experiment: the cost of each per-actor USD operation, measured as the app.update that follows it."""
from __future__ import annotations

import time

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom


def run(host, simulation_app, log, n_veh=200, n_walk=100):
    stage = host.capturer.stage
    pool, wpool = host.pool, host.walkers
    vw = host.writer
    veh = [s for s in pool._slots.values() if s.active and not s.box][:n_veh]
    walk = [s for s in (wpool._slots.values() if wpool is not None else ()) if s.active and not s.capsule][:n_walk]
    log(f"probe      : start, {len(veh)} vehicles, {len(walk)} walkers, active veh {pool.active_count}")

    def timed(label, fn):
        t0 = time.perf_counter()
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            fn()
        t1 = time.perf_counter()
        simulation_app.update()
        t2 = time.perf_counter()
        simulation_app.update()
        t3 = time.perf_counter()
        log(f"probe      : {label:<34} author {1000 * (t1 - t0):8.0f} ms  update {t2 - t1:7.2f} s  next update {t3 - t2:6.2f} s")

    timed("baseline", lambda: None)
    timed("baseline2", lambda: None)

    def veh_vis(on):
        def f():
            with Sdf.ChangeBlock():
                for s in veh:
                    p = stage.GetPrimAtPath(s.path)
                    (UsdGeom.Imageable(p).MakeVisible if on else UsdGeom.Imageable(p).MakeInvisible)()
        return f

    timed("veh hide (visibility)", veh_vis(False))
    timed("veh show (visibility)", veh_vis(True))

    def veh_lens():
        with Sdf.ChangeBlock():
            for s in veh:
                h = vw.usd._handles.get(s.path)
                vw.usd._show_lens(s.path, vw.usd._lens.get(h.kind) if h else None)
    timed("veh lens show (3 writes)", veh_lens)

    def veh_color():
        with Sdf.ChangeBlock():
            for s in veh:
                vw.set_displaycolor(s.path, list(s.paint) if s.paint else [1.0, 1.0, 1.0])
    timed("veh displayColor same", veh_color)

    def veh_color2():
        with Sdf.ChangeBlock():
            for s in veh:
                c = list(s.paint) if s.paint else [1.0, 1.0, 1.0]
                vw.set_displaycolor(s.path, [min(1.0, c[0] * 0.99), c[1], c[2]])
    timed("veh displayColor changed", veh_color2)

    def veh_bind():
        with Sdf.ChangeBlock():
            for s in veh:
                pool._bind_paint_material(s.path, s.kind, s.paint)
    timed("veh bind material", veh_bind)

    def veh_ident():
        for s in veh:
            pool._author_identity(s.path, int(s.actor_id), s.kind, s.cls, {})
    timed("veh identity (same values)", veh_ident)

    def veh_ident_cb():
        with Sdf.ChangeBlock():
            for s in veh:
                pool._author_identity(s.path, int(s.actor_id), s.kind, s.cls, {})
    timed("veh identity in ChangeBlock", veh_ident_cb)

    def veh_key():
        for s in veh:
            p = stage.GetPrimAtPath(s.path)
            p.GetAttribute("valdrada:key").Set(str(p.GetAttribute("valdrada:key").Get()) + "x")
            p.GetAttribute("semantic:ValdradaKey:params:semanticData").Set("probe" + s.path)
    timed("veh key + semanticData changed", veh_key)

    def veh_lamps(mask):
        def f():
            with Sdf.ChangeBlock():
                for s in veh:
                    vw.usd.set_lamps(s.path, mask)
        return f
    timed("veh lamps on", veh_lamps(0x03))
    timed("veh lamps off", veh_lamps(0x00))

    def veh_fabric():
        paths = [s.path for s in veh]
        pos = np.array([[s.pos[0] + 0.5, s.pos[1], s.pos[2]] if s.pos else [0, 0, 0] for s in veh])
        quat = np.array([s.quat if s.quat else (0, 0, 0, 1) for s in veh])
        vw.set_vehicle_poses(paths, pos, quat, np.zeros((len(veh), 4)), np.zeros((len(veh), 2)))
    timed("veh fabric pose write", veh_fabric)

    if walk:
        ww = wpool.writer

        def wal_vis(on):
            def f():
                with Sdf.ChangeBlock():
                    for s in walk:
                        p = stage.GetPrimAtPath(s.path)
                        (UsdGeom.Imageable(p).MakeVisible if on else UsdGeom.Imageable(p).MakeInvisible)()
            return f
        timed("walk hide (visibility)", wal_vis(False))
        timed("walk show (visibility)", wal_vis(True))

        def wal_ident():
            for s in walk:
                wpool._author_identity(s.path, int(s.actor_id))
        timed("walk identity (same values)", wal_ident)

        def wal_scale():
            ww.usd.set_walker_scales([s.path for s in walk], [(1.01, 1.01, 1.01)] * len(walk))
        timed("walk USD scale write", wal_scale)

        def wal_root():
            n = len(walk)
            pos = np.array([[s.pos[0] + 0.3 if s.pos else 0.3, s.pos[1] if s.pos else 0, s.pos[2] if s.pos else 0] for s in walk])
            quat = np.tile([0.0, 0.0, 0.0, 1.0], (n, 1))
            ww.usd.set_root_poses([s.path for s in walk], pos, quat)
        timed("walk USD root pose write", wal_root)

        def wal_skel():
            keys = [s.path for s in walk if s.path in ww._records and ww._records[s.path].rot is not None]
            rot = np.stack([ww._records[k].rot for k in keys])
            trans = np.stack([ww._records[k].trans for k in keys]) + 0.001
            ww.usd.set_skel(keys, rot, trans)
        timed("walk USD skel (Anim) write", wal_skel)

        def wal_fabric():
            keys = [s.path for s in walk if s.path in ww._handles]
            for k in keys:
                rec = ww._records[k]
                h = ww._handles[k]
                h.last_matrix = None
                ww._write_root(h, rec)
        timed("walk fabric root write", wal_fabric)

        def wal_create():
            for s in walk:
                ww.create_walker(s.path, s.body)
        timed("walk create_walker (reuse path)", wal_create)

    def veh_create():
        for s in veh:
            vw.create_vehicle(s.path, s.kind)
    timed("veh create_vehicle (reuse path)", veh_create)
    log("probe      : done")
