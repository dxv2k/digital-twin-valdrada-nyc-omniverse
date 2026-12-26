"""M0: config loading and grid maths (spec section 12, M0)."""
import numpy as np
import pytest

from spatialos.config import grid_of, kernel_params, limits_of, load_config, rng_stream
from spatialos.grid import (Grid, Volume4D, as_volume_array, as_volume_list, heading_deg,
                            load_static_occupancy, save_static_occupancy)
from spatialos.kernel import limits


@pytest.mark.parametrize("scenario,shape", [
    ("s_small", (50, 50, 12)), ("s1k", (200, 200, 12)), ("s10k", (500, 500, 12)),
])
def test_scenario_grids(scenario, shape):
    cfg = load_config(scenario)
    g = grid_of(cfg)
    assert g.shape == shape
    assert g.nz == 12 and g.size_m[2] == 120.0
    assert cfg.scenario.name == scenario


def test_voxel_position_conversions_are_exact_inverses_on_voxel_centres():
    g = grid_of(load_config("s10k"))
    rng = np.random.default_rng(0)
    idx = np.stack([rng.integers(0, g.nx, 5000), rng.integers(0, g.ny, 5000), rng.integers(0, g.nz, 5000)], axis=1)
    # vectorised: index -> centre -> index, and index -> vid -> index
    assert np.array_equal(g.voxels_of(g.centers(idx)), idx)
    assert np.array_equal(g.unvids(g.vids(idx)), idx)
    # centre -> index -> centre is exact too
    c = g.centers(idx)
    assert np.array_equal(g.centers(g.voxels_of(c)), c)
    # scalar forms agree with the vectorised ones
    for ix, iy, iz in idx[:200].tolist():
        assert g.voxel_of(*g.center(ix, iy, iz)) == (ix, iy, iz)
        vid = g.vid(ix, iy, iz)
        assert vid == (ix * g.ny + iy) * g.nz + iz
        assert g.unvid(vid) == (ix, iy, iz)


def test_every_voxel_round_trips_small_grid():
    g = grid_of(load_config("s_small"))
    ix, iy, iz = np.meshgrid(np.arange(g.nx), np.arange(g.ny), np.arange(g.nz), indexing="ij")
    idx = np.stack([ix.ravel(), iy.ravel(), iz.ravel()], axis=1)
    vids = g.vids(idx)
    assert np.array_equal(np.sort(vids), np.arange(g.n_voxels))     # packing is a bijection
    assert np.array_equal(g.voxels_of(g.centers(idx)), idx)
    assert g.in_bounds_mask(idx).all()
    assert not g.in_bounds(g.nx, 0, 0) and not g.in_bounds(0, -1, 0) and g.in_bounds(0, 0, g.nz - 1)


def test_heading_sectors_map_to_cruise_layers():
    g = grid_of(load_config())
    assert heading_deg((0, 0), (0, 10)) == pytest.approx(0.0)       # north
    assert heading_deg((0, 0), (10, 0)) == pytest.approx(90.0)      # east
    assert heading_deg((0, 0), (0, -10)) == pytest.approx(180.0)
    assert heading_deg((0, 0), (-10, 0)) == pytest.approx(270.0)
    assert [g.cruise_layer_for_heading(h) for h in (0, 45, 89.9, 90, 179, 180, 269, 270, 359.9, 360)] == \
        [4, 4, 4, 6, 6, 8, 8, 10, 10, 4]


def test_config_merge_and_overrides():
    cfg = load_config("s1k", ["kernel.scheduler=fcfs", "world.wind_sigma=0", "faults.rogue.rate_per_hour=2.5"])
    assert cfg.kernel.scheduler == "fcfs"
    assert cfg.world.wind_sigma == 0
    assert cfg.faults.rogue.rate_per_hour == 2.5
    assert cfg.scenario.airborne_target == 1000 and cfg.scenario.n_pads == 400
    assert cfg.kernel.link_timeout == 5                     # untouched default survives the merge
    assert load_config("s1k", {"seed": 7}).seed == 7
    with pytest.raises(AttributeError):
        cfg.kernel.no_such_key


def test_spec_defaults_are_in_the_config_file():
    cfg = load_config()
    p = kernel_params(cfg)
    assert (p.tick_s, p.link_timeout, p.conform_grace, p.clear_ticks, p.uncovered_timeout) == (1.0, 5, 5, 10, 120)
    assert (p.reap_ttl, p.assoc_gate_m, p.track_ttl, p.hold_ttl) == (60, 15.0, 5, 30)
    assert (p.claims_per_tick, p.claim_budget_s, p.priority, p.counter) == (2000, 0.5, 15, 15)
    assert (p.contingency_r0_m, p.contingency_r_max_m, p.v_max) == (20.0, 300.0, 20.0)
    assert (cfg.lib.cruise_speed, cfg.lib.column_speed, cfg.lib.r_buf_m, cfg.lib.t_buf) == (15.0, 3.0, 8.0, 5)
    assert (cfg.separation.d_h_m, cfg.separation.d_v_m, cfg.separation.collision_m) == (10.0, 5.0, 1.5)
    assert cfg.actor.max_ground_delay == 600
    assert (cfg.scenario.warmup_s, cfg.scenario.measure_s) == (600, 1800)


def test_limits_defaults_and_override():
    lim = limits_of(load_config())
    assert (lim.nr_actors, lim.nr_open, lim.nr_claims, lim.max_volumes_per_claim) == (16384, 20, 65536, 4096)
    assert (lim.max_horizon, lim.nr_names, lim.nr_tracks) == (3600, 8192, 32768)
    assert limits.INIT == 1
    assert limits_of(load_config(overrides={"limits": {"nr_actors": 8}})).nr_actors == 8


def test_volume_array_forms_are_equivalent():
    vols = [Volume4D(1, 2, 3, 10, 20), (4, 5, 6, 0, 1)]
    arr = as_volume_array(vols)
    assert arr.shape == (2, 5) and arr.dtype == np.int32
    assert as_volume_list(arr) == [Volume4D(1, 2, 3, 10, 20), Volume4D(4, 5, 6, 0, 1)]
    assert as_volume_array(arr) is arr or np.array_equal(as_volume_array(arr), arr)
    assert as_volume_array([]).shape == (0, 5)
    for bad in ([(1, 2, 3, 4)], [(1.5, 2, 3, 4, 5)], np.zeros((2, 4), dtype=np.int32), np.zeros((2, 5))):
        with pytest.raises(ValueError):
            as_volume_array(bad)


def test_static_occupancy_npz_round_trip(tmp_path):
    g = grid_of(load_config("s_small"))
    occ = rng_stream(3, "city").random(g.shape) < 0.2
    path = tmp_path / "static_occupancy.npz"
    save_static_occupancy(path, occ, g)
    with np.load(path) as f:
        assert set(f.files) == {"occ", "origin", "voxel_size"}
    occ2, origin, voxel = load_static_occupancy(path, g)
    assert np.array_equal(occ2, occ) and occ2.dtype == bool
    assert origin.tolist() == [0.0, 0.0, 0.0] and voxel.tolist() == [20.0, 20.0, 10.0]
    with pytest.raises(ValueError):
        load_static_occupancy(path, Grid(10, 10, 12, 20.0, 20.0, 10.0))


def test_rng_streams_are_reproducible_and_independent():
    a = rng_stream(1, "wind").random(4)
    assert np.array_equal(a, rng_stream(1, "wind").random(4))
    assert not np.array_equal(a, rng_stream(1, "radar").random(4))
    assert not np.array_equal(a, rng_stream(2, "wind").random(4))
