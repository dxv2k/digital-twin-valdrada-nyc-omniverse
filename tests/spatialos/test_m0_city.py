"""M0: synthetic city, static_occupancy.npz round trip and pad placement (DESIGN.md W6)."""
import numpy as np
import pytest

from spatialos.config import grid_of, load_config, rng_stream
from spatialos.grid import load_static_occupancy, save_static_occupancy
from spatialos.world.city import generate_city, load_or_generate_city, place_pads


def _city(scenario="s_small", seed=1, overrides=None):
    cfg = load_config(scenario, overrides)
    grid = grid_of(cfg)
    return cfg, grid, generate_city(cfg, grid, rng_stream(seed, "city"))


@pytest.mark.parametrize("scenario", ["s_small", "s1k"])
def test_coverage_and_heights(scenario):
    cfg, grid, static = _city(scenario)
    assert static.dtype == bool and static.shape == grid.shape
    assert abs(static[:, :, 0].mean() - cfg.city.coverage) <= 0.02
    layers = static.sum(axis=2)
    lowest = int(np.ceil(cfg.city.height_min_m / grid.sz))
    highest = int(np.ceil(cfg.city.height_max_m / grid.sz))
    assert layers[layers > 0].min() >= lowest and layers.max() <= highest
    # buildings stand on the ground: no static voxel above a free one
    assert not np.any(static[:, :, 1:] & ~static[:, :, :-1])


@pytest.mark.parametrize("height,layers", [(35.0, 4), (40.0, 4), (41.0, 5)])
def test_building_makes_voxels_static_up_to_the_layer_containing_its_top(height, layers):
    _, _, static = _city(overrides={"city": {"height_min_m": height, "height_max_m": height}})
    counts = static.sum(axis=2)
    assert set(np.unique(counts)) == {0, layers}


def test_city_is_deterministic_per_seed():
    a = _city(seed=3)[2]
    assert np.array_equal(a, _city(seed=3)[2])
    assert not np.array_equal(a, _city(seed=4)[2])


def test_load_or_generate_uses_the_configured_file(tmp_path):
    cfg, grid, static = _city(seed=5)
    path = tmp_path / "static_occupancy.npz"
    save_static_occupancy(path, static, grid)
    occ, origin, voxel_size = load_static_occupancy(path, grid)
    assert np.array_equal(occ, static)
    assert origin.tolist() == [0.0, 0.0, 0.0] and voxel_size.tolist() == list(grid.voxel_size)

    cfg.city.static_occupancy = str(path)
    loaded = load_or_generate_city(cfg, grid, rng_stream(99, "city"))
    assert np.array_equal(loaded, static)
    cfg.city.static_occupancy = None
    assert not np.array_equal(load_or_generate_city(cfg, grid, rng_stream(99, "city")), static)


@pytest.mark.parametrize("scenario,seed", [("s_small", s) for s in range(1, 11)] + [("s1k", 1), ("s10k", 1)])
def test_pads_on_free_voxel_centres_and_separated(scenario, seed):
    cfg, grid, static = _city(scenario, seed)
    pads = place_pads(cfg, grid, static, rng_stream(seed, "pads"))
    assert pads.shape == (cfg.scenario.n_pads, 3)
    assert np.all(pads[:, 2] == 0.0)
    idx = grid.voxels_of(pads)
    assert np.array_equal(grid.centers(idx)[:, :2], pads[:, :2])
    assert grid.in_bounds_mask(idx).all()
    assert not static[idx[:, 0], idx[:, 1], 0].any()
    xy = pads[:, :2]
    for i in range(len(xy) - 1):
        assert np.min(np.sum((xy[i + 1:] - xy[i]) ** 2, axis=1)) >= cfg.scenario.pad_min_sep_m ** 2


def test_pads_deterministic_and_too_many_pads_raise():
    cfg, grid, static = _city()
    a = place_pads(cfg, grid, static, rng_stream(1, "pads"))
    assert np.array_equal(a, place_pads(cfg, grid, static, rng_stream(1, "pads")))
    cfg.scenario.n_pads = 1000
    with pytest.raises(ValueError):
        place_pads(cfg, grid, static, rng_stream(1, "pads"))
