"""Shared cells: who may be together in a cell, and that the failure monitor knows them."""
import json

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import sos.core
from sos import Query, SpatialOS
from sos.run import load_os_config, make_run

CELLS = st.tuples(st.integers(0, 2), st.integers(0, 1), st.just(5), st.integers(1, 10), st.integers(1, 6), st.booleans())


def holders_of(os):
    """{(cell, step): [(claim, shares it), ...]}"""
    out = {}
    table = os.space.table
    for tab in [table._tab] + [p._tab for p in table.planes]:
        for vid, lst in tab.items():
            assert all(x[1] <= y[0] for x, y in zip(lst, lst[1:]))
            for t0, t1, cid in lst:
                for t in range(t0, t1):
                    who = out.setdefault((vid, t), [])
                    if all(c != cid for c, _ in who):    # who takes a cell by force has it in every plane
                        who.append((cid, vid in table.level.get(cid, ())))
    return out


@settings(max_examples=200, deadline=None)
@given(st.lists(st.one_of(st.tuples(st.integers(0, 5), st.lists(CELLS, min_size=1, max_size=5)), st.integers(1, 4),
                          st.tuples(st.just("release"), st.integers(0, 9))), max_size=30), st.integers(2, 3))
def test_a_cell_is_shared_only_by_vendors_that_all_pass_through(ops, holders):
    real, sos.core.level_rows = sos.core.level_rows, lambda route, rows: route      # the mask itself stands for a route
    try:
        os = SpatialOS(load_os_config("s_small", ["os.shared_cells.enabled=true", "os.grant_ahead_steps=null",
                                                  f"os.shared_cells.max_holders={holders}"]))
        agents = [os.connect(vendor=1 + i % 3) for i in range(6)]
        by_id = os.kernel.claims.by_id

        def fits(w, shift, have):
            """Step by step, what the search has to find out at once."""
            mask = dict.fromkeys(w.vids[w.level].tolist()) if w.level is not None and len(w.claim.owner.claims) == 1 else {}
            vendor = os.vendors[w.claim.owner.id]
            planes = [os.space.table] + os.space.table.planes
            for (vid, t0, t1), level in zip(w.cells, w.level if w.level is not None else [False] * len(w.vids)):
                there = {x for t in range(t0 + shift, t1 + shift) for x in have.get((vid, t), ())
                         if by_id[x[0]].owner is not w.claim.owner}
                if not there:
                    continue
                if not (vid in mask and level) or any(not s or os.vendors[by_id[c].owner.id] == vendor for c, s in there):
                    return False
                if all(any(a < t1 + shift and b > t0 + shift for a, b, _ in p._tab.get(vid, ())) for p in planes):
                    return False
            return True

        admit = os.space.admit

        def checked(w):
            have, first = holders_of(os), max(0, os.now - w.t0)
            want = next((s for s in range(first, w.latest - w.start + 1) if fits(w, s, have)), None)
            out = admit(w)
            assert (out is None or out[0] < 0) if want is None else (out[0] == 0 and out[3] == want)
            return out

        os.space.admit = checked
        for o in ops + [2]:
            if isinstance(o, int):
                for _ in range(o):
                    for a in agents:
                        os.kernel.syscall(a, 17)
                    os.step()
                    for (vid, t), who in holders_of(os).items():
                        vendors = [os.vendors[by_id[c].owner.id] for c, _ in who]
                        assert len(who) == 1 or (len(who) <= holders and all(s for _, s in who)
                                                 and len(set(vendors)) == len(vendors))
            elif o[0] == "release":
                held = [c for c in by_id.values() if c.cd >= 0]
                if o[1] < len(held):
                    os.call(Query("space", "release", {"rid": held[o[1]].id}, held[o[1]].owner.id))
            else:
                i, cells = o
                unique = {c[:3]: c for c in cells}.values()                  # a route has one row per cell
                rows = np.array([[x, y, z, os.now + t, os.now + t + d] for x, y, z, t, d, _ in unique], dtype=np.int32)
                os.space.reserve(Query("space", "reserve", {
                    "volumes": rows, "route": np.array([c[5] for c in unique]), "latest_start": os.now + 30}, agents[i]))
    finally:
        sos.core.level_rows = real


def test_more_trips_and_the_monitor_sees_nobody_out_of_place(tmp_path):
    few = ["scenario.airborne_target=40", "scenario.warmup_s=0", "scenario.measure_s=600"]
    alone = make_run("s_small", "fifo", 1, None, tmp_path / "a", few).run()
    run = make_run("s_small", "fifo", 1, None, tmp_path / "b", [*few, "os.shared_cells.enabled=true"])
    r = run.run()
    assert r["metrics"]["flights_completed"] > alone["metrics"]["flights_completed"]
    assert r["os"]["granted_sharing"] > 10 and "granted_sharing" in alone["os"]
    assert r["metrics"]["nonconformance_count"] == r["metrics"]["holds"] == r["metrics"]["collisions_static"] == 0
    assert any(json.loads(x).get("shared_cells") for x in open(tmp_path / "b" / "syscalls.jsonl"))


def test_not_with_a_policy_that_grants_by_itself():
    with pytest.raises(ValueError):
        SpatialOS(load_os_config("s_small", ["os.policy=rr_slice", "os.shared_cells.enabled=true"]))


def test_not_with_the_memory_manager():
    from sos.managers.memory import MemoryManager
    from sos.managers.storage import StorageManager

    os = SpatialOS(load_os_config("s_small", ["os.shared_cells.enabled=true"]))
    with pytest.raises(ValueError):
        MemoryManager(os, StorageManager(), quota=1000)
    os.step()
