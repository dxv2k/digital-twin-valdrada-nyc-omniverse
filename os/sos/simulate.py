"""The questions of kind "simulate", answered by the twin inside the OS."""
from __future__ import annotations

from spatialos.kernel.errno import EINVAL, ENOENT, ENOSYS

from sos.queries import Query, Response


class Simulate:
    """Mounted by default. Ops:
      estimate  {place, t, quantity}          -> (value, error); t in seconds, later than now: a forecast
      run       {questions: [{place, t, quantity}, ...]}  -> [(value, error), ...], all from the same state of the twin
    -ENOSYS without a twin (`os.twin`) and for every other op: `fork`, a second twin with changes, is not built.
    -ENOENT: the twin knows no such place or quantity."""

    def __init__(self, os) -> None:
        self._os = os

    def execute(self, query: Query, now: int) -> Response:
        twin = self._os.twin
        if twin is None or query.op not in ("estimate", "run"):
            return Response(-ENOSYS)
        try:
            asked = [query.args] if query.op == "estimate" else query.args["questions"]
            asked = [(q["place"], float(q["t"]), q["quantity"]) for q in asked]
        except (KeyError, TypeError, ValueError):
            return Response(-EINVAL, "a question is {place, t, quantity}")
        try:
            answers = [twin.estimate(tuple(place) if isinstance(place, list) else place, t, quantity)
                       for place, t, quantity in asked]
        except KeyError as e:
            return Response(-ENOENT, str(e))
        return Response(0, answers[0] if query.op == "estimate" else answers)
