"""Spatial OS kernel proof of concept. Contract: docs/spatialos/poc-spec-v0.1.md, docs/spatialos/DESIGN.md."""
import os as _os

# One run = one CPU core (spec 12, M3: "real-time factor >= 1 on one CPU core"; the sweep runs 4 at once).
# numpy's BLAS/OpenMP pools would otherwise use several cores for no gain on these array sizes.
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    _os.environ.setdefault(_var, "1")
