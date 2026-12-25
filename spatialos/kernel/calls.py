"""The kernel's binary interface: call numbers (spec 5), claim flags, report kinds, states, event kinds.

Everything an actor program, the library, the runner or the evaluator needs to talk about the kernel
without importing its implementation.
"""
from enum import IntEnum

# ---- call numbers (spec 5). Any other number returns -ENOSYS.
SYS_CONNECT = 1
SYS_END = 2
SYS_COLLECT = 3
SYS_MY_ID = 4
SYS_CLAIM = 5
SYS_RELEASE = 6
SYS_CHECK = 7
SYS_QUERY = 8
SYS_READ = 9
SYS_REPORT = 10
SYS_FLUSH = 11
SYS_GEOFENCE = 12
SYS_HOLD = 13
SYS_SIGNAL = 14
SYS_ON_SIGNAL = 15
SYS_ALARM = 16
SYS_TIME = 17
SYS_USAGE = 18
NR_CALLS = 18

CALL_NAMES = {
    1: "connect", 2: "end", 3: "collect", 4: "my_id", 5: "claim", 6: "release", 7: "check", 8: "query",
    9: "read", 10: "report", 11: "flush", 12: "geofence", 13: "hold", 14: "signal", 15: "on_signal",
    16: "alarm", 17: "time", 18: "usage",
}

# ---- claim flags (spec 4.2). `claim(target, flags)`.
CLAIM_EMERGENCY = 0x01    # served first, may take space from ordinary claims
CLAIM_HOLD = 0x02         # set by the kernel on a claim created by hold(); -EINVAL if a caller passes it
CLAIM_SHARED = 0x04       # mode SHARED: stub, claim() returns -ENOSYS
CLAIM_KEEPOUT = 0x08      # kernel only: keep-out around an unknown track (owned by init)
CLAIM_CONTINGENCY = 0x10  # kernel only: contingency volume of a CONTINGENT claim (owned by init)
CLAIM_NOFLY = 0x20        # kernel only: a /city/zones no-fly zone inserted at boot (owned by init)
CLAIM_USER_FLAGS = CLAIM_EMERGENCY | CLAIM_SHARED   # the only bits a caller may pass

# ---- report kinds (spec 5, call 10)
REPORT_SELF = 1           # payload (x, y, z, vx, vy, vz, tick): own position [m], velocity [m/s], tick
REPORT_DETECTION = 2      # payload: iterable of (x, y, z) objects the actor's own sensors saw

# ---- names (spec 4.6)
NAME_PADS = "/city/pads/"
NAME_ZONES = "/city/zones/"
NAME_SENSORS = "/city/sensors/"
NAME_TRACKS = "/city/tracks"


class ActorState(IntEnum):
    FREE = 0
    FLYING = 1
    HOLDING = 2
    COMMITTED = 3
    DOWN = 4
    LOST = 5


class ClaimState(IntEnum):
    FREE = 0
    REQUESTED = 1
    ACCEPTED = 2
    ACTIVATED = 3
    NONCONFORMING = 4
    CONTINGENT = 5
    ENDED = 6
    CLEARED = 7


# ---- track tuple returned by read('/city/tracks', region): one tuple per track
#   (track_id, actor_id, x, y, z, vx, vy, vz, last_tick)
# actor_id is 0 for an unknown (unassociated) track. Position and velocity are those at `last_tick`.
TRK_ID, TRK_ACTOR, TRK_X, TRK_Y, TRK_Z, TRK_VX, TRK_VY, TRK_VZ, TRK_TICK = range(9)

# ---- event log kinds (spec 6 step 10). One JSON object per line: {"t", "kind", "actor", "claim", "detail"}.
# See docs/spatialos/DESIGN.md "Event log" for the detail fields of each kind.
EV_ACTOR_CONNECT = "actor_connect"
EV_ACTOR_STATE = "actor_state"
EV_ACTOR_END = "actor_end"
EV_ACTOR_REAPED = "actor_reaped"
EV_CLAIM_REQUEST = "claim_request"
EV_CLAIM_DECISION = "claim_decision"
EV_CLAIM_STATE = "claim_state"
EV_CLAIM_RELEASE = "claim_release"
EV_HOLD = "hold"
EV_SIGNAL = "signal"
EV_TRACK_NEW = "track_new"
EV_TRACK_DROP = "track_drop"
EV_KEEPOUT = "keepout"
EV_UNCOVERED_RELEASE = "uncovered_release"
EV_TABLE_FULL = "table_full"
