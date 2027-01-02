"""The whole-city tile set: which 512 m near tiles and 2,048 m far cells the renderer holds for a set of cameras.

Pure Python (standard library only; no Kit, no USD): the Kit side is a `TileAdapter` that toggles payloads (stream_usd.py),
so everything here is unit-testable with a fake adapter (check_stream_host.py).

Rules (docs: research file `omniverse-streaming-options.md` sections 4 and 6.2; the near ring is the core's own,
`core/world/streamer.mjs`: NEAR_R 1,000 m, UNLOAD_R 1,320 m, both plus 0.7 tile, measured to the tile centre):

* Cameras: every camera of the load set (`render.load.cameras`: the hub's view, the spectator when it is elsewhere and
  every listening sensor camera; the first camera, `centre`, for a core that does not send them). A tile is asked for
  when its centre is within `load_radius` (1,358.4 m) of a camera and its index lies in the +-1,000 m box round it
  (exactly `HeadlessStreamer.wanted`); it is kept while its centre is within `keep_radius` (1,678.4 m) of the nearest camera.
* Priority: distance to the nearest camera. Loads go nearest first, unloads farthest first.
* Caps: `max_tiles` 49 near tiles, `max_buildings` 8,000 and a semantic-uid budget, the last two summed from the
  export's per-tile meta (`meta/<key>.json`). Over a cap the farthest candidates are dropped and a load waits for room
  that an unload makes. The tiles within one tile of a camera (its 3x3 block, what `ready_around` and a capture's gate
  need) are exempt from the building and uid caps: the caps only trim the outer ring, so the total can pass them by what
  that block weighs (dense Midtown tiles reach 1,377 buildings). A block tile that `max_tiles` still cuts (more cameras
  than the cap holds) is pending, so `world.wait_until_loaded` does not return with a hole next to a camera, and it is logged.
* Throttle: one `step()` toggles at most `max_loads` payloads in (near tiles first, then far cells) and `max_unloads`
  out, in ONE adapter call (one `Usd.Stage.LoadAndUnload`); the host pumps one `app.update()` between steps. A far
  cell hidden by a near load rides along with that load (it is not counted).
* Near/far swap. With the export's far cells (`far_cells.json`: every 2,048 m far tile is one payload whose children are one
  cell per 512 m near tile) a far CELL is hidden exactly while its near tile is resident: a `visibility` opinion in the
  session layer, authored in the same chunk as the near load and cleared with the near unload; the far tile itself stays
  in while it is within `far_radius`. Without the mapping (or for a far tile it does not list) the whole far tile is
  shown only while fewer than `far_hide_min_near` of its near tiles are resident (default 1): the visible seam is that a
  far tile holding any near tile is gone as a whole, so the part of it beyond the near ring shows no city.
  `far_hide_min_near=0` never hides anything (far shells overlap the near buildings).
* Night: a night weather value sets the variant of every near tile (`<key>_night.usda`: emissive windows and lamp
  lights baked in); a resident tile of the other variant is reloaded in place. Far cells have one variant.
* Box (`StreamConfig.box`, kit_host --stream-box): the wanted set is fixed instead: every near tile touching the box and
  every far tile within `far_radius` of it, whatever the cameras do. The host loads it before the renderer says ready;
  after that nothing loads, nothing unloads and no capture waits.
* Unknown keys (not in the catalog, or whose prim the adapter refuses) are ignored and never retried.
* Pending (`render.loaded.pending`): near tiles/reloads and far loads/hides still to do. A tile that is out of the
  target set (past the keep radius, over a cap) is an unload, not a pending load.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Protocol, Sequence

TILE = 512.0
CELL = 128.0                        # the hub's load-set cells (cells are keyed `<cx>_<cz>`, 4 per tile side)
CELLS_PER_TILE = int(TILE / CELL)
FAR_TILE = 2048.0

NEAR_R = 1000.0                     # core/world/streamer.mjs NEAR_R / UNLOAD_R / the page's 0.7-tile margin
UNLOAD_R = NEAR_R + 320.0
MARGIN = 0.7 * TILE
LOAD_RADIUS = NEAR_R + MARGIN
KEEP_RADIUS = UNLOAD_R + MARGIN

FAR_LOAD_RADIUS = 8000.0            # the export's far ring (research 6.2); the browser's is 13 km
FAR_KEEP_MARGIN = 500.0
MAX_TILES = 49
MAX_FAR = 64
MAX_BUILDINGS = 8000
# Kit's semantic uid table (omni.syntheticdata, 65,533 entries, `Capturer.semantic_uid_count`) takes, per tile a render product
# draws, the tile's labelled prims PLUS one entry per instance of its labelled point-instancer prototypes (street furniture, trees):
# `uids.total + trees + furniture` of the export's meta, matched to 0.4 % on 4, 10, 21, 37 and 49 tiles of Midtown (the meta's own
# `uids.total` counts the carriers once and is 15-20 times too small; mean tile 859, p95 1,829, max 2,752). A far tile costs its 64.
# Nothing a payload unload does gives an entry back, so a product's table only fills; the host recreates the product (empty table)
# at TABLE_RECYCLE, and the resident set (re-entered by the new product) must fit under UID_BUDGET with room for a chunk's growth.
UID_BUDGET = 36000                  # fill of the resident tiles' entries (near + the far reserve): 29,500 below the limit for the actors, chunks and the guard lag
TABLE_RECYCLE = 44000               # recreate the render product at this table fill (measured: a gate burst grew the table 56k -> 63.8k between checks, and past 65,533 every plane fails)
MAX_LOADS = 2
MAX_UNLOADS = 4
FAR_LOADS = 8
NIGHT_ON = 0.6                      # env night value: the day variant below NIGHT_OFF, the night variant above NIGHT_ON
NIGHT_OFF = 0.4

DEFAULT_BUILDINGS = 400             # for a stage tile without meta (an export still running): above the 244 mean
DEFAULT_UIDS = 1100                 # for a tile without meta: above the 859 mean


# ---------------------------------------------------------------- keys
def parse_key(key) -> tuple[int, int] | None:
    """`"<tx>_<tz>"` (components may be negative) -> (tx, tz); None for anything else."""
    if not isinstance(key, str):
        return None
    head, sep, tail = key.rpartition("_")
    if not sep or not head:
        return None
    try:
        return int(head), int(tail)
    except ValueError:
        return None


def tile_key(tx: int, tz: int) -> str:
    return f"{tx}_{tz}"


def tile_centre(key: str) -> tuple[float, float]:
    tx, tz = parse_key(key)
    return tx * TILE + TILE / 2.0, tz * TILE + TILE / 2.0


def tile_of_cell(cell_key: str) -> str | None:
    """The 512 m tile of a 128 m load-set cell key: (floor(cx / 4), floor(cz / 4))."""
    parsed = parse_key(cell_key)
    if parsed is None:
        return None
    return tile_key(parsed[0] // CELLS_PER_TILE, parsed[1] // CELLS_PER_TILE)


def far_key_of(key: str, far_size: float = FAR_TILE) -> str:
    tx, tz = parse_key(key)
    per = int(far_size // TILE)
    return tile_key(tx // per, tz // per)


def far_rect(fkey: str, far_size: float = FAR_TILE) -> tuple[float, float, float, float]:
    fx, fz = parse_key(fkey)
    return fx * far_size, fz * far_size, (fx + 1) * far_size, (fz + 1) * far_size


def cameras_of(load) -> list[tuple[float, float]]:
    """(x, z) of every camera of a LoadSet: its `cameras` rows, else the first camera (`centre` = x, y, z)."""
    raw = getattr(load, "cameras", None)
    if raw:
        return [(float(c[0]), float(c[1])) for c in raw if len(c) >= 2]
    centre = tuple(getattr(load, "centre", ()) or ())
    if len(centre) >= 3:
        return [(float(centre[0]), float(centre[2]))]
    return []


# ---------------------------------------------------------------- catalog
@dataclass(frozen=True)
class TileInfo:
    buildings: int = DEFAULT_BUILDINGS
    uids: int = DEFAULT_UIDS


class TileCatalog:
    """What exists and what each tile costs: `near[key]` and `far[key]` -> TileInfo (buildings, semantic uids).

    `far_cells[near key] = far tile key` is the export's `far_cells.json` (a far tile's children, one per 512 m near
    tile); empty when the export has no cells, which selects the whole-far-tile swap rule.
    """

    def __init__(self, near: Mapping[str, TileInfo], far: Mapping[str, TileInfo] | None = None, *,
                 uid_budget: int | None = None, far_cells: Mapping[str, str] | None = None):
        self.near = {k: v for k, v in near.items() if parse_key(k) is not None}
        self.far = {k: v for k, v in (far or {}).items() if parse_key(k) is not None}
        self.uid_budget = uid_budget
        self.far_cells = {k: f for k, f in (far_cells or {}).items()
                          if parse_key(k) is not None and parse_key(f) is not None}
        self.cells_of_far: dict[str, list[str]] = {}
        for k, f in self.far_cells.items():
            self.cells_of_far.setdefault(f, []).append(k)

    @classmethod
    def from_export(cls, root: str | Path) -> "TileCatalog":
        """Read `<root>/meta/<key>.json` (near) and `far_<key>.json` (far) written by export/city_full_to_usd.py.

        A row counts only when its status is ok; a far tile with no triangles (fully under near tiles) is not shown.
        `districts.json` supplies `uidBudget` (a stage's labelled-prim budget: not the stream's, see UID_BUDGET) and `far_cells.json` (`cellToFarTile`) the far cells when present.
        """
        root = Path(root)
        near: dict[str, TileInfo] = {}
        far: dict[str, TileInfo] = {}
        meta = root / "meta"
        for path in sorted(meta.glob("*.json")) if meta.is_dir() else ():
            try:
                doc = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if doc.get("status") != "ok":
                continue
            uids = doc.get("uids")
            carriers = int(uids.get("total", 0)) if isinstance(uids, Mapping) else 0
            key = str(doc.get("key", ""))
            if doc.get("kind") == "far" or path.name.startswith("far_"):
                if int(doc.get("triangles") or 0) > 0:
                    far[key] = TileInfo(buildings=int(doc.get("buildings") or 0), uids=carriers)
            else:
                # the instances of the labelled instancers' prototypes each take an entry too (see UID_BUDGET above)
                near[key] = TileInfo(buildings=int(doc.get("buildings") or 0),
                                     uids=carriers + int(doc.get("trees") or 0) + int(doc.get("furniture") or 0))
        budget = None
        try:
            budget = int(json.loads((root / "districts.json").read_text()).get("uidBudget"))
        except (OSError, ValueError, TypeError):
            pass
        far_cells: dict[str, str] = {}
        try:
            doc = json.loads((root / "far_cells.json").read_text())
            far_cells = {str(k): str(v["farTile"]) for k, v in doc.get("cellToFarTile", {}).items()}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        return cls(near, far, uid_budget=budget, far_cells=far_cells)

    def restricted(self, near_keys: Iterable[str], far_keys: Iterable[str] = ()) -> "TileCatalog":
        """Only the keys the stage really has; a key with no meta gets the default weight (the export may still run)."""
        near = {k: self.near.get(k, TileInfo()) for k in near_keys if parse_key(k) is not None}
        far_keys = [k for k in far_keys if parse_key(k) is not None]
        far = {k: self.far.get(k, TileInfo(0, 4)) for k in far_keys}
        cells = {k: f for k, f in self.far_cells.items() if f in far and k in near}
        return TileCatalog(near, far, uid_budget=self.uid_budget, far_cells=cells)


# ---------------------------------------------------------------- adapter, config, results
@dataclass(frozen=True)
class Toggle:
    kind: str                # "near" | "far" | "cell" (a far cell's visibility; `load` True: shown)
    key: str
    load: bool               # True: payload in; False: payload out
    night: bool = False      # the variant of a near load


class TileAdapter(Protocol):
    def apply(self, toggles: Sequence[Toggle]) -> Sequence[Toggle]:
        """Do the toggles in ONE load/unload call; returns the ones that cannot be done (no such prim, no such file)."""


@dataclass
class StreamConfig:
    load_radius: float = LOAD_RADIUS
    keep_radius: float = KEEP_RADIUS
    load_box: float = NEAR_R               # a tile is asked for only if its index is in the +-load_box box round a camera
    far_radius: float = FAR_LOAD_RADIUS
    far_keep_margin: float = FAR_KEEP_MARGIN
    far_size: float = FAR_TILE
    max_tiles: int = MAX_TILES
    max_far: int = MAX_FAR
    max_buildings: int = MAX_BUILDINGS
    uid_budget: int | None = None          # None: UID_BUDGET
    max_loads: int = MAX_LOADS
    ready_block: bool = False              # pending counts only the cameras' 3x3 blocks: wait_until_loaded returns with them in, the outer ring follows
    far_loads: int = FAR_LOADS             # far tiles in per chunk when no near tile loads in it (they cost ~0.2 s each, a chunk's update ~2 s)
    max_unloads: int = MAX_UNLOADS
    far_hide_min_near: int = 1             # 0: never hide a far cell (overlap)
    box: tuple[float, float, float, float] | None = None       # x0, z0, x1, z1: a fixed set of tiles instead of rings
    night_on: float = NIGHT_ON
    night_off: float = NIGHT_OFF


@dataclass
class StepResult:
    near_loaded: list[str] = field(default_factory=list)
    near_reloaded: list[str] = field(default_factory=list)      # night/day variant swapped in place
    near_unloaded: list[str] = field(default_factory=list)
    far_loaded: list[str] = field(default_factory=list)
    far_unloaded: list[str] = field(default_factory=list)
    cells_hidden: list[str] = field(default_factory=list)       # near keys whose far cell went invisible (tile came in)
    cells_shown: list[str] = field(default_factory=list)        # ... and visible again (tile went out)
    failed: list[Toggle] = field(default_factory=list)

    @property
    def toggles(self) -> int:
        """Payload toggles only: the cell visibility edits are session-layer attribute writes, not load/unload work."""
        return (len(self.near_loaded) + len(self.near_reloaded) + len(self.near_unloaded)
                + len(self.far_loaded) + len(self.far_unloaded))

    def __bool__(self) -> bool:
        return bool(self.toggles or self.failed or self.cells_hidden or self.cells_shown)


@dataclass
class Pending:
    near: int = 0            # near tiles to load, or to reload for the weather's variant, or cut inside a camera's block
    far: int = 0             # far tiles to load or to hide, far cells whose visibility is still to change
    cells: int = 0           # cells of the load set whose tile is wanted but not in yet

    @property
    def levels(self) -> int:
        return self.near + self.far


@dataclass
class _Plan:
    order: list[str]                         # near target, nearest first, caps applied
    dist: dict[str, float]
    far_order: list[str]                     # far tiles to show, nearest first
    far_dist: dict[str, float]
    protected: set[str]                      # the known tiles of every camera's 3x3 block: exempt from the building/uid caps
    cut_ready: list[str]                     # protected tiles `max_tiles` still cuts: pending, never loaded


# ---------------------------------------------------------------- the manager
class TileStream:
    """Desired tile set -> throttled payload toggles through a `TileAdapter`; see the module docstring for the rules."""

    def __init__(self, catalog: TileCatalog, adapter: TileAdapter, config: StreamConfig | None = None, *, log=None):
        self.catalog = catalog
        self.adapter = adapter
        self.cfg = config or StreamConfig()
        self.log = log or (lambda msg: None)
        self.resident: dict[str, bool] = {}          # near key -> night variant it holds
        self.far_resident: set[str] = set()
        self.hidden: set[str] = set()                # near keys whose far cell is invisible
        self.dead: set[tuple[str, str]] = set()      # (kind, key) the adapter refused: ignored for good
        self.night = False
        self.steps = 0
        self.toggled = 0
        self._cams: list[tuple[float, float]] = []
        self._pins: list[tuple[float, float]] = []
        self._cut_noted: tuple = ()
        self._box_plan: tuple[int, _Plan] | None = None      # (number of refused tiles it was made with, plan)
        budget = self.cfg.uid_budget or UID_BUDGET       # never the catalog's (districts.json): that is a whole stage's labelled-prim budget
        far_uids = sorted((i.uids for i in catalog.far.values()), reverse=True)[:self.cfg.max_far]
        self._near_uid_budget = budget - sum(far_uids)       # the far tiles' labels are always reserved

    # ---- inputs -------------------------------------------------------------
    def observe(self, cameras: Iterable[Sequence[float]]) -> None:
        """The cameras of the newest load set (replaces the previous ones; a pin lasts until `unpin`)."""
        seen: dict[tuple[float, float], None] = {}
        for c in cameras:
            x, z = float(c[0]), float(c[1])
            if math.isfinite(x) and math.isfinite(z):
                seen[(x, z)] = None
        self._cams = list(seen)
        self._note_cut()

    def pin(self, cameras: Iterable[Sequence[float]]) -> None:
        """Cameras that must be served as well as the load set's (a capture's own camera), until `unpin`."""
        self._pins = [(float(c[0]), float(c[1])) for c in cameras
                      if math.isfinite(float(c[0])) and math.isfinite(float(c[1]))]
        self._note_cut()

    def unpin(self) -> None:
        self._pins = []

    def set_night(self, value: float | bool) -> bool:
        """The weather's night value (0..1); True when the variant flips (Schmitt trigger between night_off/night_on)."""
        v = float(value)
        night = self.night
        if not self.night and v >= self.cfg.night_on:
            night = True
        elif self.night and v < self.cfg.night_off:
            night = False
        flipped = night != self.night
        self.night = night
        return flipped

    # ---- planning -----------------------------------------------------------
    def _cameras(self) -> list[tuple[float, float]]:
        return self._cams + [p for p in self._pins if p not in self._cams]

    def _far_of(self, key: str) -> str:
        return far_key_of(key, self.cfg.far_size)

    def _block(self, x: float, z: float, radius: int = 1) -> list[str]:
        """The known, not refused tiles of the (2 radius + 1)^2 block round (x, z)."""
        tx, tz = math.floor(x / TILE), math.floor(z / TILE)
        out = []
        for dz in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                key = tile_key(tx + dx, tz + dz)
                if key in self.catalog.near and ("near", key) not in self.dead:
                    out.append(key)
        return out

    def _plan_box(self) -> _Plan:
        """The fixed set of `StreamConfig.box`, nearest to its middle first."""
        if self._box_plan is None or self._box_plan[0] != len(self.dead):
            x0, z0, x1, z1 = self.cfg.box
            cx, cz = (x0 + x1) / 2.0, (z0 + z1) / 2.0

            def gap(rect) -> float:
                return math.hypot(max(rect[0] - x1, 0.0, x0 - rect[2]), max(rect[1] - z1, 0.0, z0 - rect[3]))

            dist = {}
            for tx in range(math.floor(x0 / TILE), math.ceil(x1 / TILE)):
                for tz in range(math.floor(z0 / TILE), math.ceil(z1 / TILE)):
                    key = tile_key(tx, tz)
                    if key in self.catalog.near and ("near", key) not in self.dead:
                        dist[key] = math.hypot(tx * TILE + TILE / 2.0 - cx, tz * TILE + TILE / 2.0 - cz)
            far = {k: gap(far_rect(k, self.cfg.far_size)) for k in self.catalog.far if ("far", k) not in self.dead}
            far = {k: d for k, d in far.items() if self.cfg.far_radius > 0.0 and d <= self.cfg.far_radius}
            order = sorted(dist, key=lambda k: (dist[k], k))
            self._box_plan = len(self.dead), _Plan(order=order, dist=dist, far_order=sorted(far, key=lambda k: (far[k], k)),
                                                   far_dist=far, protected=set(order), cut_ready=[])
        return self._box_plan[1]

    def _plan(self) -> _Plan:
        if self.cfg.box is not None:
            return self._plan_box()
        cfg, cat = self.cfg, self.catalog
        cams = self._cameras()
        dist: dict[str, float] = {}
        wanted: set[str] = set()
        box = cfg.load_box
        for cx, cz in cams:
            tx0, tx1 = math.floor((cx - cfg.keep_radius) / TILE), math.floor((cx + cfg.keep_radius) / TILE)
            tz0, tz1 = math.floor((cz - cfg.keep_radius) / TILE), math.floor((cz + cfg.keep_radius) / TILE)
            # HeadlessStreamer.wanted: only the tiles whose index lies in the box of +-NEAR_R round the camera are asked
            # for, then those whose centre is within load_radius; the keep test is the distance alone
            bx0, bx1 = math.floor((cx - box) / TILE), math.floor((cx + box) / TILE)
            bz0, bz1 = math.floor((cz - box) / TILE), math.floor((cz + box) / TILE)
            for tz in range(tz0, tz1 + 1):
                for tx in range(tx0, tx1 + 1):
                    key = tile_key(tx, tz)
                    if key not in cat.near or ("near", key) in self.dead:
                        continue
                    d = math.hypot(tx * TILE + TILE / 2.0 - cx, tz * TILE + TILE / 2.0 - cz)
                    if d <= cfg.keep_radius and d < dist.get(key, math.inf):
                        dist[key] = d
                    if bx0 <= tx <= bx1 and bz0 <= tz <= bz1 and d <= cfg.load_radius:
                        wanted.add(key)
        # the 3x3 block of every camera: a capture needs it, so only max_tiles may cut it, never the building/uid caps
        protected = {k for cx, cz in cams for k in self._block(cx, cz) if k in dist}
        order: list[str] = []
        n = b = u = 0
        for key in sorted(protected, key=lambda k: (dist[k], k)):
            if n + 1 > cfg.max_tiles:
                break
            info = cat.near[key]
            order.append(key)
            n, b, u = n + 1, b + info.buildings, u + info.uids
        accepted = set(order)
        # then the load ring, plus the resident tiles inside the keep ring (hysteresis), nearest first, over the caps
        for key in sorted((k for k in dist if (k in wanted or k in self.resident) and k not in protected),
                          key=lambda k: (dist[k], k)):
            info = cat.near[key]
            if n + 1 > cfg.max_tiles or b + info.buildings > cfg.max_buildings or u + info.uids > self._near_uid_budget:
                break
            order.append(key)
            accepted.add(key)
            n, b, u = n + 1, b + info.buildings, u + info.uids
        order.sort(key=lambda k: (dist[k], k))
        cut_ready = sorted(k for k in protected if k not in accepted)

        n_target = Counter(self._far_of(k) for k in order)
        n_res = Counter(self._far_of(k) for k in self.resident)
        min_near = cfg.far_hide_min_near
        far_cand: list[tuple[float, str]] = []
        for fkey in cat.far:
            if ("far", fkey) in self.dead:
                continue
            x0, z0, x1, z1 = far_rect(fkey, cfg.far_size)
            d = min((math.hypot(max(x0 - cx, 0.0, cx - x1), max(z0 - cz, 0.0, cz - z1)) for cx, cz in cams), default=math.inf)
            resident = fkey in self.far_resident
            if d > cfg.far_radius + (cfg.far_keep_margin if resident else 0.0):
                continue
            if (fkey not in cat.cells_of_far and min_near > 0
                    and (n_res[fkey] >= min_near or (not resident and n_target[fkey] >= min_near))):
                continue          # no cells for this far tile: a near tile holding it keeps the whole far tile out
            far_cand.append((d, fkey))
        far_cand.sort()
        far_order = [k for _, k in far_cand[:cfg.max_far]]
        return _Plan(order=order, dist=dist, far_order=far_order, far_dist={k: d for d, k in far_cand},
                     protected=protected, cut_ready=cut_ready)

    def _note_cut(self) -> None:
        """Log (once per change) the tiles of a camera's block that max_tiles cuts: they stay pending."""
        cut = tuple(self._plan().cut_ready) if (self._cams or self._pins) else ()
        if cut != self._cut_noted:
            self._cut_noted = cut
            if cut:
                self.log(f"stream     : {len(cut)} tile(s) within one tile of a camera are cut by max_tiles "
                         f"{self.cfg.max_tiles} and stay pending: {list(cut)[:8]}")

    def _hidden_far(self, resident_near: Iterable[str]) -> list[str]:
        """Far tiles WITHOUT cells that are in but must be out because enough of their near tiles are in."""
        min_near = self.cfg.far_hide_min_near
        if min_near <= 0 or not self.far_resident:
            return []
        n_res = Counter(self._far_of(k) for k in resident_near)
        return sorted(f for f in self.far_resident if f not in self.catalog.cells_of_far and n_res[f] >= min_near)

    def _desired_hidden(self, resident_near: Iterable[str]) -> set[str]:
        """Near keys whose far cell must be invisible: exactly the resident ones the export has a cell for."""
        if self.cfg.far_hide_min_near <= 0:
            return set()
        return {k for k in resident_near if k in self.catalog.far_cells and ("cell", k) not in self.dead}

    # ---- state --------------------------------------------------------------
    def pending(self, cells: Iterable[str] = ()) -> Pending:
        """What is still to come in (the `levels_pending` / `cells_pending` of render.loaded)."""
        plan = self._plan()
        near_in = {k for k in plan.order if k in self.resident and self.resident[k] == self.night}
        wait = [k for k in plan.order if k not in near_in and (not self.cfg.ready_block or k in plan.protected)]
        far_wait = [f for f in plan.far_order if f not in self.far_resident]
        hidden = self._hidden_far(self.resident)
        want_hidden = self._desired_hidden(self.resident)
        cell_work = len(want_hidden - self.hidden) + len(self.hidden - want_hidden)
        waiting = set(wait) | set(plan.cut_ready)
        cells_pending = sum(1 for cell in cells if tile_of_cell(cell) in waiting)
        return Pending(near=len(wait) + len(plan.cut_ready), far=len(far_wait) + len(hidden) + cell_work, cells=cells_pending)

    def has_work(self) -> bool:
        """True while a `step()` would toggle something."""
        plan = self._plan()
        order = set(plan.order)
        if any(k not in order for k in self.resident):
            return True
        if any(k not in self.resident or self.resident[k] != self.night for k in plan.order):
            return True
        if any(f not in plan.far_order for f in self.far_resident):
            return True
        want_hidden = self._desired_hidden(self.resident)
        if want_hidden != self.hidden:
            return True
        return any(f not in self.far_resident for f in plan.far_order) or bool(self._hidden_far(self.resident))

    def ready_around(self, x: float, z: float, radius: int = 1) -> bool:
        """True when every known tile in the (2 radius + 1)^2 block round (x, z) is in with the right variant."""
        keys = self._block(x, z, radius) if self.cfg.box is None else self._plan().order
        return all(self.resident.get(key) == self.night for key in keys)

    def report(self, cells: Iterable[str] = ()) -> dict:
        p = self.pending(cells)
        return {"near": len(self.resident), "far": len(self.far_resident), "levels_pending": p.levels,
                "cells_pending": p.cells, "night": self.night, "steps": self.steps, "hidden_cells": len(self.hidden),
                "buildings": sum(self.catalog.near[k].buildings for k in self.resident),
                "uids": sum(self.catalog.near[k].uids for k in self.resident)}

    # ---- one chunk of work ----------------------------------------------------
    def step(self) -> StepResult:
        cfg, cat = self.cfg, self.catalog
        plan = self._plan()
        target = set(plan.order)
        res = StepResult()
        toggles: list[Toggle] = []

        # unloads: near tiles out of the target, farthest first; then far tiles out of the target
        gone = sorted((k for k in self.resident if k not in target), key=lambda k: -plan.dist.get(k, math.inf))
        stale_left = len(gone) - cfg.max_unloads if len(gone) > cfg.max_unloads else 0     # waiting beyond this chunk's unloads
        gone = gone[:cfg.max_unloads]
        far_target = set(plan.far_order)
        far_gone = sorted((f for f in self.far_resident if f not in far_target),
                          key=lambda f: -plan.far_dist.get(f, math.inf))[:max(0, cfg.max_unloads - len(gone))]
        for k in gone:
            toggles.append(Toggle("near", k, False))
        for f in far_gone:
            toggles.append(Toggle("far", f, False))
        after = {k: v for k, v in self.resident.items() if k not in gone}
        tiles = len(after)
        bld = sum(cat.near[k].buildings for k in after)
        uid = sum(cat.near[k].uids for k in after)

        # loads, nearest first: near tiles (new, or the other variant), then far tiles; at most max_loads
        budget = cfg.max_loads
        loads: list[str] = []
        reloads: list[str] = []
        for key in plan.order:
            if budget <= 0:
                break
            if key in after:
                if after[key] != self.night:
                    reloads.append(key)
                    budget -= 1
                continue
            info = cat.near[key]
            over_caps = bld + info.buildings > cfg.max_buildings or uid + info.uids > self._near_uid_budget
            # a camera's own block is exempt from the building/uid caps, but never while stale tiles still wait to go out:
            # the total passes the caps only by what the block itself weighs, not by tiles that are about to leave
            if tiles + 1 > cfg.max_tiles or (over_caps and (key not in plan.protected or stale_left > 0)):
                break                                         # room comes with a later unload
            loads.append(key)
            tiles, bld, uid = tiles + 1, bld + info.buildings, uid + info.uids
            budget -= 1
        far_budget = budget if (loads or reloads) else max(budget, cfg.far_loads)
        far_loads = [] if far_budget <= 0 else [f for f in plan.far_order if f not in self.far_resident][:far_budget]
        for key in reloads:
            toggles.append(Toggle("near", key, False))
            after.pop(key)
        for key in reloads + loads:
            toggles.append(Toggle("near", key, True, self.night))
            after[key] = self.night
        for f in far_loads:
            toggles.append(Toggle("far", f, True))
        # a far tile without cells that the new near tiles cover goes out in the same call
        hidden = [f for f in self._hidden_far(after) if f not in far_gone]
        for f in hidden:
            toggles.append(Toggle("far", f, False))
        # a far CELL is invisible exactly while its near tile is in: authored with the near load, cleared with the unload
        want_hidden = self._desired_hidden(after)
        to_hide = sorted(want_hidden - self.hidden)
        to_show = sorted(self.hidden - want_hidden)
        for k in to_hide:
            toggles.append(Toggle("cell", k, False))
        for k in to_show:
            toggles.append(Toggle("cell", k, True))

        if not toggles:
            return res
        failed = list(self.adapter.apply(toggles))
        bad = {(t.kind, t.key) for t in failed}
        res.failed = failed
        for t in toggles:
            if (t.kind, t.key) in bad:
                self.dead.add((t.kind, t.key))
        for k in gone:                                        # an unload that cannot be done leaves nothing in either
            self.resident.pop(k, None)
            res.near_unloaded.append(k)
        for k in reloads:
            if ("near", k) in bad:
                self.resident.pop(k, None)
            else:
                self.resident[k] = self.night
                res.near_reloaded.append(k)
        for k in loads:
            if ("near", k) not in bad:
                self.resident[k] = self.night
                res.near_loaded.append(k)
        for f in far_gone + hidden:
            self.far_resident.discard(f)
            res.far_unloaded.append(f)
        for f in far_loads:
            if ("far", f) not in bad:
                self.far_resident.add(f)
                res.far_loaded.append(f)
        for k in to_hide:
            if ("cell", k) not in bad:
                self.hidden.add(k)
                res.cells_hidden.append(k)
        for k in to_show:
            self.hidden.discard(k)
            res.cells_shown.append(k)
        self.steps += 1
        self.toggled += res.toggles
        return res

    def settle(self, max_steps: int = 10_000) -> list[StepResult]:
        """Step until nothing is left to do (tests, offline preload); the host steps once per `app.update()` instead."""
        out: list[StepResult] = []
        while self.has_work() and len(out) < max_steps:
            r = self.step()
            if not r:
                break
            out.append(r)
        return out
