"""What the picture shows of the kernel (spec M5): drones coloured by actor state, and the claimed voxels nearest to the
camera. Reads the kernel's tables, never writes. The selection is plain numpy; drawing is `bridge.Instancer`."""
from __future__ import annotations

import numpy as np

from spatialos.kernel.calls import CLAIM_CONTINGENCY, CLAIM_KEEPOUT, ActorState, ClaimState

# drone colours, indexed by `drone_colors`
FLYING, HOLDING, COMMITTED, LOST, UNKNOWN = range(5)
DRONE_RGB = ((0.55, 0.85, 1.0), (1.0, 0.62, 0.05), (0.35, 1.0, 0.55), (1.0, 0.10, 0.08), (1.0, 0.0, 0.8))
_COLOR_OF = {ActorState.FLYING: FLYING, ActorState.HOLDING: HOLDING, ActorState.COMMITTED: COMMITTED,
             ActorState.LOST: LOST, ActorState.DOWN: LOST}

# voxel colours, indexed by `claimed_voxels`
VALID_NOW, VALID_LATER, CLOSED = range(3)
VOXEL_RGB = ((0.10, 0.85, 1.0), (0.15, 0.40, 1.0), (1.0, 0.12, 0.08))
_KERNEL_VOLUME = CLAIM_CONTINGENCY | CLAIM_KEEPOUT


def drone_colors(kernel, actors: dict, ids: np.ndarray) -> np.ndarray:
    """Colour index of every drone of the world: by the state of its actor, UNKNOWN for an object without one."""
    out = np.full(len(ids), UNKNOWN, dtype=np.int32)
    for i, fid in enumerate(ids.tolist()):
        actor = actors.get(fid)
        if actor is not None:
            out[i] = _COLOR_OF.get(kernel.actor_state(actor.lib.id), UNKNOWN)
    return out


def claimed_voxels(kernel, grid, eye, limit: int) -> tuple[np.ndarray, np.ndarray]:
    """(centres (N, 3) metres, colour index (N,)) of at most `limit` claimed voxels, nearest to `eye` first. A voxel
    with several intervals is drawn once: closed by the kernel before valid now before valid later."""
    parts = []
    for claim in kernel.claims.by_id.values():
        if claim.state is ClaimState.REQUESTED:
            continue
        v = kernel.space.volumes_of(claim.id)
        if not len(v):
            continue
        closed = claim.flags & _KERNEL_VOLUME or claim.state is ClaimState.CONTINGENT
        kind = np.where((v[:, 3] <= kernel.now) & (v[:, 4] > kernel.now), VALID_NOW, VALID_LATER)
        parts.append(np.column_stack([grid.vids(v), np.full(len(v), CLOSED) if closed else kind]))
    if not parts:
        return np.empty((0, 3)), np.empty(0, dtype=np.int32)
    rows = np.concatenate(parts)
    rank = np.array([1, 2, 0])[rows[:, 1]]
    rows = rows[np.lexsort((rank, rows[:, 0]))]
    rows = rows[np.concatenate(([True], rows[1:, 0] != rows[:-1, 0]))]
    centers = grid.centers(grid.unvids(rows[:, 0]))
    near = np.argsort(((centers - np.asarray(eye, dtype=np.float64)) ** 2).sum(axis=1), kind="stable")[:limit]
    return centers[near], rows[near, 1].astype(np.int32)
