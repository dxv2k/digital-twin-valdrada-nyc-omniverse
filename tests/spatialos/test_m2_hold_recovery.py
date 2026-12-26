"""A hold whose claim became irregular can be replaced or given back (kernel regression found while integrating M2)."""
from spatialos.config import grid_of, kernel_params, load_config
from spatialos.kernel import calls as C
from spatialos.kernel.calls import ActorState, ClaimState
from spatialos.kernel.kernel import Kernel

CFG = load_config()
GRID, PARAMS = grid_of(CFG), kernel_params(CFG)
HERE, THERE = GRID.center(10, 10, 4), GRID.center(20, 20, 5)


def contingent_hold():
    """A holding actor that is outside its hold volume until the claim is CONTINGENT."""
    k = Kernel(GRID, None, PARAMS, keep_events=True)
    a = k.syscall(0, C.SYS_CONNECT, k.init_credentials)[0]

    def tick(pos, n=1):
        for _ in range(n):
            k.syscall(a, C.SYS_REPORT, C.REPORT_SELF, (*pos, 0.0, 0.0, 0.0, k.now))
            k.tick()

    tick(HERE)
    cd = k.syscall(a, C.SYS_HOLD)[0]
    tick(HERE)
    tick(THERE, PARAMS.conform_grace + 1)
    old = k.claim_id_of(a, cd)
    assert k.claim_state(old) is ClaimState.CONTINGENT
    return k, a, cd, old, tick


def test_hold_again_replaces_a_contingent_hold():
    k, a, _, old, tick = contingent_hold()
    cd = k.syscall(a, C.SYS_HOLD)[0]
    assert cd >= 0 and k.actor_state(a) is ActorState.HOLDING
    assert k.claim_state(old) is ClaimState.CLEARED
    volumes = k.syscall(a, C.SYS_READ, cd)[0][1]
    assert volumes[:, :3].tolist() == [[20, 20, 5]]
    tick(THERE, 2 * PARAMS.conform_grace)
    assert k.claim_state(k.claim_id_of(a, cd)) is ClaimState.ACTIVATED
    assert k.claims_of(a) == [k.claim_id_of(a, cd)]


def test_releasing_a_contingent_hold_ends_the_holding_state():
    k, a, cd, old, tick = contingent_hold()
    assert k.syscall(a, C.SYS_RELEASE, cd)[0] == 0
    assert k.actor_state(a) is ActorState.FLYING
    assert k.claim_state(old) is ClaimState.CONTINGENT          # still not free: 4.4
    assert k.syscall(a, C.SYS_HOLD)[0] >= 0
    assert k.claim_state(old) is ClaimState.CLEARED
