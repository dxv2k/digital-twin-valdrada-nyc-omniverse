"""The claim table (spec 4.2)."""
from __future__ import annotations

from typing import Optional

import numpy as np

from spatialos.kernel.actors import Actor
from spatialos.kernel.calls import (CLAIM_CONTINGENCY, CLAIM_EMERGENCY, CLAIM_HOLD, CLAIM_KEEPOUT, CLAIM_NOFLY,
                                    ActorState, ClaimState)

PROTECTED_FLAGS = CLAIM_HOLD | CLAIM_EMERGENCY | CLAIM_KEEPOUT | CLAIM_CONTINGENCY | CLAIM_NOFLY
KERNEL_FLAGS = CLAIM_KEEPOUT | CLAIM_CONTINGENCY


class Claim:
    __slots__ = ("id", "owner", "flags", "state", "cd", "request", "request_tick", "seq", "t0",
                 "activated", "sticky", "since", "notified", "held", "frozen", "frozen_vids", "frozen_end", "renewed")

    def __init__(self, cid: int, owner: Actor, flags: int) -> None:
        self.id = cid
        self.owner = owner
        self.flags = flags
        self.state = ClaimState.FREE
        self.cd = -1                         # descriptor of the owner, -1 = none
        self.request: Optional[np.ndarray] = None   # requested volumes while REQUESTED
        self.request_tick = 0
        self.seq = 0                         # arrival order
        self.t0 = 0                          # first tick of the accepted volumes: "started" once now >= t0
        self.activated = False               # was ACTIVATED at some time
        self.sticky = False                  # NONCONFORMING by an ignored signal: position does not cure it (K7)
        self.since = 0                       # tick it became NONCONFORMING
        self.notified: set[int] = set()      # hold: claims whose owner was already told of the overlap
        # keep-out, contingency and frozen claims: claim id -> (owner sent SIG_HOLD, voxels it overlapped in)
        self.held: dict[int, tuple[Actor, set[int]]] = {}
        # NONCONFORMING and CONTINGENT: the volumes as they were when it was frozen, their voxel ids, and the
        # tick up to which each voxel is reserved now (conformance.renew)
        self.frozen: Optional[np.ndarray] = None
        self.frozen_vids: Optional[np.ndarray] = None
        self.frozen_end: Optional[np.ndarray] = None
        self.renewed = False                 # some reservation went beyond the original volumes

    def protected(self) -> bool:
        """K4: may not be cut by a kernel-made claim or an EMERGENCY request."""
        return self.special() or self.owner.state is ActorState.COMMITTED

    def special(self) -> bool:
        """Protected by its flags or its state, whatever its owner is doing."""
        return bool(self.flags & PROTECTED_FLAGS) or self.state is ClaimState.NONCONFORMING \
            or self.state is ClaimState.CONTINGENT


class ClaimTable:
    """At most `nr_claims - 1` claims at a time (slot 0 is unused). Claim ids are never reused, so an id in
    the event log names one claim for the whole run."""

    def __init__(self, nr_claims: int) -> None:
        self.by_id: dict[int, Claim] = {}
        self._cap = nr_claims - 1
        self.next_id = 1

    def __len__(self) -> int:
        return len(self.by_id)

    def full(self) -> bool:
        return len(self.by_id) >= self._cap

    def alloc(self, owner: Actor, flags: int) -> Optional[Claim]:
        if len(self.by_id) >= self._cap:
            return None
        c = Claim(self.next_id, owner, flags)
        self.next_id += 1
        self.by_id[c.id] = c
        owner.claims[c.id] = c
        return c

    def free(self, c: Claim) -> None:
        del self.by_id[c.id]
        del c.owner.claims[c.id]


class KernelProtected:
    """`protected` argument of SpaceTable.take for keep-out and contingency volumes (K4c)."""

    __slots__ = ("_by_id",)

    def __init__(self, claims: ClaimTable) -> None:
        self._by_id = claims.by_id

    def __contains__(self, cid: int) -> bool:
        return self._by_id[cid].protected()


class FrozenProtected:
    """`protected` argument of SpaceTable.take when a frozen claim of `owner` keeps its voxels: as K4c, but the
    keep-out and contingency volumes give way to it, and the owner's other claims keep what they have."""

    __slots__ = ("_by_id", "_owner")

    def __init__(self, claims: ClaimTable, owner: Actor) -> None:
        self._by_id = claims.by_id
        self._owner = owner

    def __contains__(self, cid: int) -> bool:
        c = self._by_id[cid]
        return c.owner is self._owner or (not c.flags & KERNEL_FLAGS and c.protected())


class Everything:
    """`protected` argument of SpaceTable.take: takes only what is free."""

    __slots__ = ()

    def __contains__(self, cid: int) -> bool:
        return True


class HoldProtected:
    """`protected` argument of SpaceTable.take for a hold volume of `holder` (K4d). The first volume takes
    from the holder's own claims; an extension leaves them alone (a new route claimed while HOLDING).

    `here`: for the voxel the holder is in. It cannot give way, so it takes that one from a COMMITTED owner too."""

    __slots__ = ("_by_id", "_holder", "_extension", "_here")

    def __init__(self, claims: ClaimTable, holder: Actor, extension: bool, here: bool) -> None:
        self._by_id = claims.by_id
        self._holder = holder
        self._extension = extension
        self._here = here

    def __contains__(self, cid: int) -> bool:
        c = self._by_id[cid]
        if c.owner is self._holder:
            return self._extension
        return not c.flags & KERNEL_FLAGS and (c.special() if self._here else c.protected())
