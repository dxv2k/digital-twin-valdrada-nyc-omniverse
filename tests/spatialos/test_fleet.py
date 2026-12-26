"""Two-tier delivery (DESIGN 10.6) end to end on a small made-up city."""
import json

import numpy as np
import pytest

from spatialos.config import grid_of, load_config
from spatialos.fleet.sim import FleetSim
from spatialos.fleet.stations import ARRIVAL, BIG, SUBSTATION, WAREHOUSE

TICKS = 700
BOX = [800.0, 0.0, 0.0, 2000.0, 2000.0, 430.0]          # the eastern part, up to the third layer of the big drones


@pytest.fixture(scope="module")
def city(tmp_path_factory):
    """2 x 2 km: rows of flat-roofed houses of 9 to 49 m on a 200 m grid of streets."""
    nx = ny = 100
    top = np.zeros((nx, ny), dtype=np.float32)
    for bx in range(0, nx, 10):
        for by in range(0, ny, 10):
            top[bx + 6:bx + 10, by + 6:by + 10] = 10.0 * (1 + (bx // 10 + 3 * (by // 10)) % 5) - 1.0
    occ = np.arange(48) * 10.0 < top[:, :, None]
    path = tmp_path_factory.mktemp("city") / "city.npz"
    np.savez(path, occ=occ, top_m=top, pad_ok=top == 0.0, land=np.ones((nx, ny), bool),
             origin=np.zeros(3), voxel_size=np.array([20.0, 20.0, 10.0]))
    return str(path)


def make(city, out=None, **fleet):
    return FleetSim(load_config("film_delivery", {
        "grid": {"world_size_m": [2000.0, 2000.0, 480.0]},
        "city": {"static_occupancy": city},
        "scenario": {"name": "test_fleet", "measure_s": TICKS},
        "fleet": {
            "warehouses": {"n": 1, "min_sep_m": 500.0, "big": 4, "bays": 1},
            "substations": {"n": 4, "min_sep_m": 500.0, "small": 8, "bays": 3, "stock": 4},
            "classes": {"small": {"charge_s": 60}, "big": {"payload": 8, "charge_s": 60}},
            "orders": 40, "register_per_tick": 5, "station_keep_off": None, **fleet},
    }), out)


def events(sim, kind):
    return [e for e in sim.desk.log_rows if e["kind"] == kind]


def assert_safe(metrics):
    assert (metrics["intrusions"], metrics["collisions"], metrics["nonconformance_count"]) == (0, 0, 0)


@pytest.fixture(scope="module")
def calm(city, tmp_path_factory):
    out = tmp_path_factory.mktemp("calm")
    sim = make(city, out)
    return sim, sim.run(), out


def test_stations_have_the_pads_and_houses_of_the_contract(calm):
    lay = calm[0].layout
    grid = calm[0].grid
    assert lay.kind.tolist() == [WAREHOUSE] + [SUBSTATION] * 4
    cells = [tuple(c) for c in grid.voxels_of(np.concatenate([lay.pads, lay.houses])).tolist()]
    assert len(set(cells)) == len(cells) == 5 * 15 + 40                      # nobody shares a column
    assert not any(calm[0].static[c] for c in cells)
    assert all(calm[0].static[ix, iy, iz - 1] for ix, iy, iz in cells[75:])  # a house is a roof
    subs = lay.stations[lay.kind == SUBSTATION]
    gaps = np.hypot(*(subs[:, None] - subs[None])[:, :, :2].transpose(2, 0, 1))[~np.eye(4, dtype=bool)]
    assert gaps.min() >= 500.0
    roles = [np.bincount(lay.pad_role[lay.pad_station == s], minlength=3).tolist() for s in range(5)]
    assert roles[0] == [15, 0, 0] and all(r[BIG] == 2 and abs(r[ARRIVAL] - r[1]) <= 1 for r in roles[1:])


def test_every_parcel_arrives_over_both_tiers_without_an_intrusion(calm):
    sim, result, _ = calm
    fleet = result["fleet"]
    assert_safe(result["metrics"])
    assert fleet["registered"] == {"small": 32, "big": 4}
    assert sorted(e["house"] for e in events(sim, "delivered")) == list(range(40))
    # 16 parcels were in stock; the others came by big drone
    assert fleet["parcels"]["big"] >= 24 and fleet["deliveries"]["big"] * 8 == fleet["parcels"]["big"]
    assert 16 + fleet["parcels"]["big"] == 40 + sum(sim.desk.stock)
    # three bays for eight drones: some had to queue, and everybody was charged in turn
    assert any(e["place"] > 0 for e in events(sim, "dock"))
    assert len(events(sim, "charging")) == len(events(sim, "dock"))
    assert result["metrics"]["holds"] == 0


def test_trace_and_log_agree(calm):
    sim, _, out = calm
    z = np.load(out / "trace.npz")
    log = [json.loads(line) for line in (out / "fleet.jsonl").read_text().splitlines()]
    granted = [e for e in log if e["kind"] == "granted"]
    assert z["claims"][:, 0].tolist() == [e["claim"] for e in granted]
    assert (z["claims"][:, 3] > z["claims"][:, 2]).all()                     # all cleared
    assert z["off"][-1] == len(z["pos"]) == len(z["drone"])
    # a parcel is handed over on the roof, by the drone of the entry
    k = {round(float(t), 1): i for i, t in enumerate(z["t"])}
    for e in [e for e in log if e["kind"] == "delivered"][:10]:
        a, b = z["off"][k[float(e["t"])]:][:2]
        at = z["pos"][a:b][z["drone"][a:b] == e["drone"]][0]
        assert np.abs(at - z["houses"][e["house"], :3]).max() < 10.0
    last = {int(s): int(n) for _, s, n, _, _ in z["stock"]}
    assert [last[s] for s in range(5)] == sim.desk.stock


def test_same_seed_same_run(city, calm):
    again = make(city)
    result = again.run()
    assert result["metrics"] == calm[1]["metrics"] and result["fleet"] == calm[1]["fleet"]
    assert again.desk.log_rows == calm[0].desk.log_rows


def test_weather_notice_empties_the_box(city):
    t0, t1 = 150, 400
    sim = make(city, weather={"box_m": BOX, "notice_s": 90, "start_s": t0, "end_s": t1, "wind_mps": 18.0,
                              "sigma_mps": 2.0, "tau_s": 8.0, "heading_deg": 60.0, "notify": True})
    landing = {(int(x // 20), int(y // 20)): z for x, y, z in sim.pads.tolist()}
    inside = set()
    for _ in range(TICKS + 100):
        sim.step_tick()
        if t0 < sim.kernel.now < t1:
            ids, pos, _ = sim.world.true_states()
            for num, (x, y, z) in zip(ids.tolist(), pos.tolist()):
                over = z - landing.get((int(x // 20), int(y // 20)), -np.inf)
                if BOX[0] <= x < BOX[3] and z < BOX[5] and over > sim.grid.sz:
                    inside.add((num, sim.kernel.now))
    result = sim.finish()
    weather = result["fleet"]["weather"]
    assert weather["notified"] > 0 and sum(weather["amended"].values()) + sum(weather["waits"].values()) > 0
    assert not inside
    assert_safe(result["metrics"])
    assert len(events(sim, "delivered")) == 40                               # they waited, and came
