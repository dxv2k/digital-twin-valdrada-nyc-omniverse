"""libspace on the real kernel (spec 8.1): plan_route by pad id, check_in, connect."""
import numpy as np

from spatialos.config import grid_of, kernel_params, load_config
from spatialos.grid import Volume4D, as_volume_array
from spatialos.kernel import errno as E
from spatialos.kernel.kernel import Kernel
from spatialos.kernel.signals import SIG_ALARM, SIG_HOLD
from spatialos.lib.libspace import LibSpace
from spatialos.lib.route import RoutePlanner
from spatialos.lib.transport import InProc


def make():
    cfg = load_config("s_small")
    grid = grid_of(cfg)
    static = np.zeros(grid.shape, dtype=bool)
    kernel = Kernel(grid, static, kernel_params(cfg), keep_events=True)
    kernel.add_pad(1, (110.0, 510.0, 0.0))
    kernel.add_pad(2, (890.0, 550.0, 0.0))
    planner = RoutePlanner(grid, static, cfg.lib)
    lib = LibSpace(InProc(kernel), planner=planner)
    assert lib.connect(kernel.init_credentials) > 1
    return cfg, grid, kernel, planner, lib


def test_plan_route_by_pad_id_gives_the_volumes_of_spec_8_1_and_the_kernel_accepts_them():
    cfg, grid, kernel, planner, lib = make()
    volumes = lib.plan_route(1, 2, t_depart=10)
    assert volumes and all(isinstance(v, Volume4D) for v in volumes)
    expected = planner.plan((110.0, 510.0, 0.0), (890.0, 550.0, 0.0), 10, now=kernel.now).volumes
    assert np.array_equal(as_volume_array(volumes), expected)
    voxels = {(v.ix, v.iy, v.iz) for v in volumes}
    cruise = grid.cruise_layer_for_heading(87.0)                 # east-north-east: sector 0-90
    assert {(5, 25, iz) for iz in range(cruise + 1)} <= voxels   # column over the origin pad
    assert {(44, 27, iz) for iz in range(cruise + 1)} <= voxels  # column over the destination pad
    assert max(v.iz for v in volumes) == cruise + 1              # the tube reaches into the layer above
    assert all(v.t1 - v.t0 >= 2 * cfg.lib.t_buf for v in volumes if v.t0 > kernel.now)

    cd = lib.claim(volumes)
    assert cd >= 0
    kernel.tick()
    assert lib.query(cd)["state"] == 2                           # ACCEPTED
    # the same space again, by another actor, is a conflict
    other = lib.spawn_child()
    assert other.check(volumes)[0] == -E.EBUSY

    assert lib.plan_route(1, 99, t_depart=10) == -E.ENOENT       # unknown pad


def test_check_in_runs_the_handler_of_each_pending_signal_once():
    cfg, grid, kernel, planner, lib = make()
    child = lib.spawn_child()
    seen = []
    child.on_signal(SIG_HOLD, True, seen.append)
    child.on_signal(SIG_ALARM, True, seen.append)
    assert lib.signal(child.id, SIG_HOLD) == 0                   # parent -> child is allowed
    child.alarm(1)
    kernel.tick()
    assert child.check_in() == kernel.now
    assert seen == [SIG_HOLD, SIG_ALARM]
    child.check_in()
    assert seen == [SIG_HOLD, SIG_ALARM]                         # cleared once returned
