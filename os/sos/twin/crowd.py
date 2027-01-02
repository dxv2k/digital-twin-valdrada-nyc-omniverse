"""The crowd in the twin: an ensemble of possible demands, corrected by samples of people.

State: trips per hour of every pair of gates, in log, M members. Before any sample the members are spread around a prior
without counts (`walk.even_prior`): how much each gate attracts, each pair, and the total are uncertain. `WalkModel` turns trips into what a sensor sees;
so the members also say how the flow at one place goes with the flow at another, and a sample corrects places nobody
measures (kriging, with the covariance of the routes instead of a function of the distance). People may also prefer other
ways than the model thinks: that is one more factor per sensor, drawn from how 24 other sets of routes change the flow over
the lines and the people in the views, so a camera beside a line says something about that line however people got there.

Update: ensemble square-root filter (Whitaker and Hamill 2002), one sensor at a time, on logarithms of counts: a flow
is a sum of trips, so its logarithm is nearly linear in the logarithms of the trips. Between samples the demand drifts back
to the prior with time constant TAU_S, and its error grows: that is also the forecast. People in a view now are not the mean of the hour: consecutive looks of a
camera see the same people, so a look counts for `every / time in view` of an independent one.

estimate(place, t, quantity), place in the street frame, metres:
  "line:<k>"        "people/h"    people per hour over a count line, both ways
  (u, v[, z])       "density"     people per m2, mean within RADIUS_M
  "camera:<name>"   "people"      people in the view of a watched camera
  (u, v, z)         "attention"   seconds of attention per hour of a wall patch registered with `watch_wall`
t before the last sample: from the kept states; after it: the forecast.
"""
from __future__ import annotations

from collections import deque

import numpy as np

from sos.sampler.sample import Sample
from sos.twin.walk import HEADINGS, WalkModel, centre
from spatialos.crowd.routes import VARIANTS

GATE_SD, PAIR_SD, TOTAL_SD = 0.8, 0.5, 0.2
LINE_SD, VIEW_SD = 0.2, 0.2     # what is left: the walking model on a line; and a camera's own error of scale
REGION_SD = 0.25                # of a region or a patch: routes and walking model together
ROUTE_MAX = 1.5                 # largest logarithm of the change by other routes that is believed
TAU_S = 2 * 3600.0
RADIUS_M = 6.0
KEEP, KEEP_EVERY_S = 24, 300.0


class CrowdTwin:
    quantities = frozenset({"people/h", "people"})

    def __init__(self, model: WalkModel, members: int = 256, seed: int = 0) -> None:
        self.model, self.members = model, members
        rng = np.random.default_rng([seed, 5])
        K, M, G = len(model.pairs), members, model.gates
        o, d = model.pairs.T
        x = GATE_SD * (rng.standard_normal((G, M))[o] + rng.standard_normal((G, M))[d]) + PAIR_SD * rng.standard_normal((K, M)) + TOTAL_SD * rng.standard_normal(M)
        x -= x.mean(1, keepdims=True)
        L = model.passes.shape[1]
        self.names = [f"line:{k}" for k in range(L)]                      # of the sensors, rows of `rest` and `rows`
        self.rows = [model.passes[:, k] for k in range(L)]
        self.stay = [0.0] * L                                             # seconds somebody is in view
        self.routes = rng.integers(len(model.other_lines), size=(M, VARIANTS))
        rest = self._by_routes(model.passes, model.other_lines) + LINE_SD * rng.standard_normal((L, M))
        self.prior_mean = (np.log(model.prior) - 0.5 * (x**2).mean(1)).astype(np.float32)        # so that the mean of the trips is the prior
        self.prior_dev = x.astype(np.float32)
        self.mean = self.prior_mean.copy()
        self.dev = self.prior_dev.copy()                                  # (K, M) members minus mean
        self.rest_mean = rest.mean(1)
        self.rest_dev = rest - rest.mean(1, keepdims=True)
        self.rng = rng
        self.t: float | None = None
        self.last: dict[int, float] = {}                                  # per sensor: time of the last sample
        self.sum: dict[int, tuple[int, float]] = {}                       # per sensor: number and sum of the values
        self.kept: deque = deque(maxlen=KEEP)
        self.walls: dict[tuple, np.ndarray] = {}
        self._cells: dict[tuple, np.ndarray] = {}

    def _by_routes(self, rows: np.ndarray, other: np.ndarray) -> np.ndarray:
        """rows (K, n) of the model, other (R, n) the same with the prior trips on other routes -> (n, M) logarithm of the
        change if the people of a member spread over `VARIANTS` of the other ways."""
        y = other[self.routes].mean(1).T
        return np.clip(np.log((y + 1e-9) / ((self.model.prior @ rows)[:, None] + 1e-9)), -ROUTE_MAX, ROUTE_MAX)

    # ---- what it is told about the sensors and the walls
    def watch(self, view, known: tuple | None = None) -> None:
        """Registers a camera (`sos.sampler.crowd.View`): its samples mean nothing without its geometry.
        known: `see(view)`, if it was worked out before."""
        name = f"camera:{view.name}"
        if name in self.names:
            return
        row, other = self.model.see(view.cells()) if known is None else known
        there = row * 3600 > 0.5                                # pairs whose way leads through the view
        self.names.append(name)
        self.rows.append(row)
        self.stay.append(float((row * self.model.prior).sum() * 3600 / max((self.model.prior * there).sum(), 1e-9)))
        new = self._by_routes(row[:, None], other[:, None]) + VIEW_SD * self.rng.standard_normal((1, self.members))
        self.rest_mean = np.append(self.rest_mean, new.mean())
        self.rest_dev = np.concatenate([self.rest_dev, new - new.mean()])

    def best_views(self, seen: list[tuple], n: int) -> list[int]:
        """Which n of some possible cameras, `see(view)` of each, leave the count lines least uncertain by the twin's own
        error: greedy, each one given those before. Uses what is known now, and no sample of these cameras."""
        trips = self.trips()
        rows, other = (np.column_stack(x) for x in zip(*seen))
        y = np.log(rows.T @ trips + 1e-9) + self._by_routes(rows, other)
        x = np.log(self.model.passes.T @ trips) + self.rest_dev[: self.model.passes.shape[1]]
        y -= y.mean(1, keepdims=True); x -= x.mean(1, keepdims=True)
        chosen: list[int] = []
        for _ in range(n):
            var = (y**2).mean(1) + VIEW_SD**2
            gain = ((x @ y.T / self.members) ** 2).sum(0) / var
            gain[chosen] = -1
            k = int(np.argmax(gain))
            chosen.append(k)
            less = 1 / (1 + VIEW_SD / var[k] ** 0.5) / var[k] / self.members
            one = y[k].copy()
            x -= np.outer(x @ one * less, one)
            y -= np.outer(y @ one * less, one)
        return chosen

    def watch_wall(self, patches: np.ndarray, rows: np.ndarray) -> None:
        """patches (P, 3) u, v, metres above the sidewalk; rows (K, P) seconds of attention per trip."""
        for p, r in zip(patches, rows.T):
            self.walls[tuple(np.round(p, 2).tolist())] = r

    # ---- samples in
    def assimilate(self, samples: list[Sample]) -> None:
        """One correction, at the time of the newest sample; several looks of one sensor count as their mean."""
        if not samples:
            return
        groups: dict[int, list[Sample]] = {}
        for s in samples:
            groups.setdefault(self.names.index(s.place), []).append(s)
        t = max(s.t for s in samples)
        self._forecast(t)
        self._correct(t, groups)
        if not self.kept or t - self.kept[-1][0] >= KEEP_EVERY_S:
            self.kept.append((t, self.mean, self.dev, self.rest_mean, self.rest_dev))         # replaced, never changed in place

    def _ahead(self, dt: float, rng) -> tuple[np.ndarray, np.ndarray]:
        """Mean and deviations dt seconds later: an autoregressive step back to the prior. What is new since is drawn from the
        prior members themselves, shuffled, so it has their covariance."""
        keep = np.float32(np.exp(-dt / TAU_S))
        new = self.prior_dev[:, rng.permutation(self.members)]
        return self.prior_mean + keep * (self.mean - self.prior_mean), keep * self.dev + np.sqrt(1 - keep**2) * new

    def _forecast(self, t: float) -> None:
        if self.t is not None and t > self.t:
            self.mean, self.dev = self._ahead(t - self.t, self.rng)
        self.t = t if self.t is None else max(t, self.t)

    def _correct(self, t: float, groups: dict[int, list[Sample]]) -> None:
        which = list(groups)
        H = np.column_stack([self.rows[c] for c in which])
        seen = H.T @ np.exp(self.mean[:, None] + self.dev)                # (sensors, members)
        y = np.log(seen + 1e-12) + self.rest_mean[which, None] + self.rest_dev[which]
        at, turn = np.zeros(self.members), np.eye(self.members)
        for q, c in enumerate(which):
            v = np.array([s.value for s in groups[c]]); e = np.array([s.error for s in groups[c]])
            value, error = v.mean(), np.sqrt((e**2).sum()) / len(e)
            unit = error**2 / max(value, error, 1e-9)                     # value that stands for one counted person
            n, total = self.sum.get(c, (0, 0.0))
            self.sum[c] = n, total = n + 1, total + value
            usual = total / n + unit / 2                                  # the error follows the usual count, not this one:
            z = np.log(value + unit / 2)                                  # else high counts would weigh more than low ones
            var = unit / usual
            if self.stay[c]:                                              # the people there now against the mean number
                var += max(1.0, self.stay[c] / max(t - self.last.get(c, -np.inf), 1e-3)) / max(usual, 1.0)
            self.last[c] = t
            mean = y[q].mean()
            dy = y[q] - mean
            hph = dy @ dy / (self.members - 1)
            gain = 1.0 / (hph + var) / (self.members - 1)
            less = 1.0 / (1.0 + np.sqrt(var / (hph + var)))
            innovation = z - mean
            at += turn @ dy * (gain * innovation)                         # in the space of the members: the state once, at the end
            turn -= np.outer(turn @ dy, dy) * (gain * less)
            k = (y - y.mean(1, keepdims=True)) @ dy * gain                # the sensors still to come see the corrected members
            k[: q + 1] = 0.0
            y += k[:, None] * innovation - np.outer(k * less, dy)
        self.mean = self.mean + self.dev @ at.astype(np.float32)
        self.dev = self.dev @ turn.astype(np.float32)
        self.rest_mean = self.rest_mean + self.rest_dev @ at
        self.rest_dev = self.rest_dev @ turn

    # ---- estimates out
    def _at(self, t: float | None):
        now = (self.mean, self.dev, self.rest_mean, self.rest_dev)
        if t is None or self.t is None or t == self.t:
            return now
        if t > self.t:
            return *self._ahead(t - self.t, np.random.default_rng(0)), self.rest_mean, self.rest_dev
        known = [*self.kept, (self.t, *now)]
        later = next(k for k, s in enumerate(known) if s[0] >= t)
        if later == 0:
            return known[0][1:]
        (t0, *a), (t1, *b) = known[later - 1], known[later]
        f = np.float32((t - t0) / (t1 - t0))
        n = len(a[2])                                                     # cameras may have been added since
        return a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]), a[2] + f * (b[2][:n] - a[2]), a[3] + f * (b[3][:n] - a[3])

    def trips(self, t: float | None = None) -> np.ndarray:
        """(K, M) trips per hour of every member."""
        mean, dev, *_ = self._at(t)
        return np.exp(mean[:, None] + dev)

    def lines(self, t: float | None = None) -> tuple[np.ndarray, np.ndarray]:
        """People per hour over all count lines, and 1 sigma."""
        mean, dev, rest_mean, rest_dev = self._at(t)
        n = self.model.passes.shape[1]
        y = np.log(self.model.passes.T @ np.exp(mean[:, None] + dev)) + rest_mean[:n, None] + rest_dev[:n]
        value = np.exp(y.mean(1))
        return value, value * y.std(1)

    def region(self, rows: np.ndarray, t: float | None = None) -> tuple[np.ndarray, np.ndarray]:
        """rows (K, n): any n linear quantities of the trips -> (n,) values and 1 sigma."""
        y = np.log(rows.T @ self.trips(t) + 1e-12)
        value = np.exp(y.mean(1))
        return value, value * np.hypot(y.std(1), REGION_SD)

    def estimate(self, place, t: float, quantity: str) -> tuple[float, float]:
        if isinstance(place, str):
            if place not in self.names or quantity != ("people/h" if place.startswith("line:") else "people"):
                raise KeyError((place, quantity))
            c = self.names.index(place)
            mean, dev, rest_mean, rest_dev = self._at(t)
            rest = rest_mean[c] + rest_dev[c] if c < len(rest_mean) else 0.0
            y = np.log(self.rows[c] @ np.exp(mean[:, None] + dev) + 1e-12) + rest
            value = float(np.exp(y.mean()))
            return value, value * float(y.std())
        if quantity == "attention":
            row = self.walls[tuple(np.round(place, 2).tolist())]
        elif quantity == "density":
            row = self._density_row(tuple(place[:2]))
        else:
            raise KeyError(quantity)
        value, error = self.region(row[:, None], t)
        return float(value[0]), float(error[0])

    def _density_row(self, uv: tuple) -> np.ndarray:
        if uv not in self._cells:
            d = np.hypot(*(centre(np.arange(len(self.model.walkable))) - uv).T)
            mask = (d <= RADIUS_M) & (self.model.walkable > 0)
            if not mask.any():
                raise KeyError(uv)                                        # nobody can walk there
            self._cells[uv] = self.model.presence(mask) / self.model.walkable[mask].sum()
        return self._cells[uv]

    def density_rows(self, labels: np.ndarray, n: int) -> np.ndarray:
        """(K, n) people per m2 in the n regions, `labels` (cells,) the region of each cell or -1; for maps."""
        from scipy import sparse

        cell = np.flatnonzero((labels >= 0) & (self.model.walkable > 0))
        area = np.bincount(labels[cell], self.model.walkable[cell], n)
        to = sparse.csr_matrix((1 / area[labels[cell]] / 3600, (cell, labels[cell])), shape=(len(labels), n))
        by_heading = sparse.kron(to, np.ones((HEADINGS, 1)), format="csr")
        return np.asarray((self.model.dwell @ by_heading).todense(), np.float32)

    def demand(self) -> np.ndarray:
        """(G, G) mean trips per hour: gives a running crowd simulation the corrected demand."""
        out = np.zeros((self.model.gates, self.model.gates))
        out[self.model.pairs[:, 0], self.model.pairs[:, 1]] = self.trips().mean(1)
        return out

    def correct(self, crowd) -> None:
        """Makes the arrivals of a running `spatialos.crowd.sim.Crowd` follow the corrected demand."""
        crowd.rate = self.demand() / 3600.0
