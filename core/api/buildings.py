# map.get_buildings: the building metadata query served from data/data/buildings_meta shards.

from __future__ import annotations

from collections import OrderedDict
import json
import math
from pathlib import Path
import re
from typing import Any, Callable

BUILDINGS_METHOD = "map.get_buildings"
MAX_PATTERN = 128
MAX_SHARDS = 256
MAX_QUERY_TILES = 64
_TILE_M = 512.0
_KEYS = frozenset((
    "use", "landuse", "bldgclass", "name", "address", "text",
    "id", "ids", "bin", "bbl", "tile", "center", "radius",
    "contains", "limit", "footprint",
))
_TILE_RE = re.compile(r"^-?\d+_-?\d+$")
_ID_RE = re.compile(r"^-?\d+_-?\d+:\d+$")
_CLASS_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]?$")
_DIGITS_RE = re.compile(r"^\d+$")
_LU_NUM_RE = re.compile(r"^\d{1,2}$")
_SHARD_FILE_RE = re.compile(r"^-?\d+_-?\d+\.json$")


class ApiError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def fail(code: str, message: str) -> ApiError:
    return ApiError(code, message)


def bad(message: str) -> ApiError:
    return ApiError("bad_request", message)


def wildcard_match(pattern: str, text: str) -> bool:
    p = 0
    t = 0
    star = -1
    mark = 0
    pn = len(pattern)
    tn = len(text)
    while t < tn:
        if p < pn and (pattern[p] == "?" or pattern[p] == text[t]):
            p += 1
            t += 1
        elif p < pn and pattern[p] == "*":
            star = p
            p += 1
            mark = t
        elif star >= 0:
            p = star + 1
            mark += 1
            t = mark
        else:
            return False
    while p < pn and pattern[p] == "*":
        p += 1
    return p == pn


wildcardMatch = wildcard_match


def _match_star_only(parts: tuple[str, ...], start_star: bool, end_star: bool, min_len: int, h: str) -> bool:
    if len(h) < min_len:
        return False
    pos = 0
    end = len(h)
    idx0 = 0
    if not start_star:
        p0 = parts[0]
        if not h.startswith(p0):
            return False
        pos = len(p0)
        idx0 = 1
    last_i = len(parts) - 1
    if not end_star and last_i >= idx0:
        pk = parts[last_i]
        if not h.endswith(pk, pos):
            return False
        end -= len(pk)
        last_i -= 1
    for i in range(idx0, last_i + 1):
        seg = parts[i]
        if not seg:
            continue
        pos = h.find(seg, pos, end)
        if pos < 0:
            return False
        pos += len(seg)
    return True


def text_matcher(p: Any, what: str) -> Callable[[str], bool]:
    if not isinstance(p, str) or not p.strip():
        raise bad(f"{what} must be a non-empty string")
    if len(p) > MAX_PATTERN:
        raise bad(f"{what} is longer than {MAX_PATTERN} characters")
    q = p.strip().lower()
    if "*" in q or "?" in q:
        w = re.sub(r"\*+", "*", q)
        min_len = len(w.replace("*", ""))
        if "?" not in w:
            parts = tuple(w.split("*"))
            ss = w.startswith("*")
            es = w.endswith("*")
            return lambda h, parts=parts, ss=ss, es=es, min_len=min_len: _match_star_only(parts, ss, es, min_len, h)
        lits = tuple(dict.fromkeys(s for s in w.split("*") if s and "?" not in s))
        if lits:
            return lambda h: len(h) >= min_len and all(s in h for s in lits) and wildcard_match(w, h)
        return lambda h: len(h) >= min_len and wildcard_match(w, h)
    return lambda h: q in h


textMatcher = text_matcher


def list_arg(v: Any, what: str) -> list[Any]:
    if not isinstance(v, list):
        return [v]
    if not v:
        raise bad(f"{what} must not be an empty list")
    return v


def any_of(v: Any, what: str, make: Callable[[Any, str], Callable[[str], bool]]) -> Callable[[str], bool]:
    ms = [make(x, what) for x in list_arg(v, what)]
    return lambda h: any(m(h) for m in ms)


anyOf = any_of


def finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def point(p: Any, what: str) -> tuple[float, float]:
    if not isinstance(p, dict) or not finite(p.get("x")) or not finite(p.get("y")):
        raise bad(f"{what} must be {{x, y}} with numeric x and y")
    return (float(p["x"]), float(p["y"]))


def _strings(v: Any, what: str, ok_re: re.Pattern[str]) -> list[str]:
    out = []
    for x in list_arg(v, what):
        if not isinstance(x, str) or not ok_re.match(x.strip()):
            raise bad(f"{what} has an invalid value {json.dumps(x)}")
        out.append(x.strip())
    return out


def _digits(v: Any, what: str) -> str:
    if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
        return str(v)
    if isinstance(v, str) and _DIGITS_RE.match(v.strip()):
        return v.strip()
    raise bad(f"{what} must be a digit string or a non-negative integer")


def rings_distance(rings: list[list[float]], px: float, py: float) -> float:
    inside = False
    best = math.inf
    for ring in rings:
        n = len(ring) // 2
        if n == 0:
            continue
        j = n - 1
        for i in range(n):
            xi = ring[2 * i]
            yi = ring[2 * i + 1]
            xj = ring[2 * j]
            yj = ring[2 * j + 1]
            if (yi > py) != (yj > py) and px < ((xj - xi) * (py - yi)) / (yj - yi) + xi:
                inside = not inside
            dx = xj - xi
            dy = yj - yi
            l2 = dx * dx + dy * dy
            t = max(0.0, min(1.0, ((px - xi) * dx + (py - yi) * dy) / l2)) if l2 > 0.0 else 0.0
            d = math.hypot(px - (xi + t * dx), py - (yi + t * dy))
            if d < best:
                best = d
            j = i
    return 0.0 if inside else best


def _pairs(ring: list[float]) -> list[list[float]]:
    return [[ring[i], ring[i + 1]] for i in range(0, len(ring), 2)]


def _tile_key_sort(k: str) -> tuple[int, int]:
    a, b = k.split("_")
    return (int(a), int(b))


def load_building_index(dir_path: str | Path) -> dict[str, Any]:
    d = Path(dir_path)
    file = d / "index.json"
    if not file.exists():
        raise fail(
            "no_building_metadata",
            f"building metadata is not installed ({file} is missing): fetch it with ./fetch buildings or build it with metadata/build_building_meta.py",
        )
    doc = json.loads(file.read_text(encoding="utf-8"))
    return {
        "dir": d,
        "version": doc["version"],
        "sources": doc.get("sources"),
        "fields": {k: i for i, k in enumerate(doc["fields"])},
        "classes": doc["classes"],
        "landuse": doc.get("landuse") or {},
        "tiles": doc["tiles"],
        "total": doc["totals"]["buildings"],
    }


loadBuildingIndex = load_building_index


def _read_shard(idx: dict[str, Any], tile: str) -> list[dict[str, Any]]:
    file = idx["dir"] / f"{tile}.json"
    if not file.exists():
        raise fail(
            "no_building_metadata",
            f"building metadata for tile {tile} is not installed ({file} is missing): fetch it with ./fetch buildings or build it with metadata/build_building_meta.py",
        )
    doc = json.loads(file.read_text(encoding="utf-8"))
    f = idx["fields"]
    classes = idx["classes"]
    lu_map = idx["landuse"]
    f_bldgclass = f["bldgclass"]
    f_landuse = f["landuse"]
    f_ring = f["ring"]
    f_holes = f["holes"]
    f_bbox = f["bbox"]
    f_baseY = f["baseY"]
    f_height = f["height"]
    f_index = f["index"]
    f_name = f["name"]
    f_name_src = f["name_src"]
    f_bin = f["bin"]
    f_bbl = f["bbl"]
    f_address = f["address"]
    f_year = f["year"]
    f_floors = f["floors"]
    f_x = f["x"]
    f_y = f["y"]
    f_area = f["area"]
    f_match = f["match"]
    f_pluto_join = f["pluto_join"]

    out: list[dict[str, Any]] = []
    for r in doc["rows"]:
        cls = r[f_bldgclass]
        info = classes.get(cls) or {"description": "", "use": ""}
        lu = r[f_landuse]
        ring = r[f_ring]
        holes = r[f_holes] or []
        minx, miny, maxx, maxy = r[f_bbox]
        base = r[f_baseY]
        h = r[f_height]
        yr = r[f_year]
        b = {
            "id": f"{tile}:{r[f_index]}",
            "tile": tile,
            "index": r[f_index],
            "name": r[f_name] or None,
            "name_source": r[f_name_src] or None,
            "bldgclass": cls or None,
            "class_description": info.get("description") or None,
            "landuse": lu or None,
            "landuse_label": lu_map.get(lu) or None,
            "use": info.get("use") or None,
            "bin": r[f_bin] or None,
            "bbl": r[f_bbl] or None,
            "address": r[f_address] or None,
            "year": yr if (yr is not None and yr > 0) else None,
            "floors": r[f_floors],
            "height": h,
            "base_height": base,
            "location": {"x": r[f_x], "y": r[f_y], "z": base},
            "bounding_box": {
                "location": {"x": (minx + maxx) / 2.0, "y": (miny + maxy) / 2.0, "z": base + h / 2.0},
                "extent": {"x": (maxx - minx) / 2.0, "y": (maxy - miny) / 2.0, "z": h / 2.0},
            },
            "area": r[f_area],
            "match": r[f_match] or None,
            "pluto_join": r[f_pluto_join] or None,
        }
        use_s = (b["use"] or "").lower()
        cdesc_s = (b["class_description"] or "").lower()
        name_s = (b["name"] or "").lower()
        addr_s = (b["address"] or "").lower()
        cls_s = (b["bldgclass"] or "").lower()
        out.append({
            "b": b,
            "rings": [ring, *holes],
            "minx": minx,
            "miny": miny,
            "maxx": maxx,
            "maxy": maxy,
            "hUse": use_s,
            "hLanduse": (b["landuse_label"] or "").lower(),
            "hName": name_s,
            "hAddr": addr_s,
            "hText": (use_s, cdesc_s, name_s, addr_s, cls_s),
            "cls": (cls or "").upper(),
            "lu": lu or "",
        })
    return out


class BuildingStore:
    def __init__(self, dir_path: str | Path, loaded: Callable[[], Any] | None = None, max_shards: int = MAX_SHARDS) -> None:
        self._idx = load_building_index(dir_path)
        self._shards: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._loaded = loaded or (lambda: ())
        self._max_shards = max_shards
        self.version = self._idx["version"]
        self.sources = self._idx["sources"]
        self.total = self._idx["total"]
        self.tiles = self._idx["tiles"]

    def rows(self, tile: str) -> list[dict[str, Any]]:
        r = self._shards.get(tile)
        if r is not None:
            self._shards.move_to_end(tile)
        else:
            r = _read_shard(self._idx, tile)
            self._shards[tile] = r
            if len(self._shards) > self._max_shards:
                self._shards.popitem(last=False)
        return r

    def resident(self) -> list[str]:
        tiles = self.tiles
        return [k for k in self._loaded() if k in tiles]

    def installed(self, tile: str) -> bool:
        return tile in self._shards or (self._idx["dir"] / f"{tile}.json").exists()

    def installed_count(self) -> int:
        return sum(1 for p in self._idx["dir"].iterdir() if _SHARD_FILE_RE.match(p.name))

    installedCount = installed_count

    def shards_held(self) -> int:
        return len(self._shards)

    shardsHeld = shards_held


def create_building_store(
    dir_path: str | Path,
    *,
    loaded: Callable[[], Any] | None = None,
    max_shards: int = MAX_SHARDS,
) -> BuildingStore:
    return BuildingStore(dir_path, loaded=loaded, max_shards=max_shards)


createBuildingStore = create_building_store


def query_buildings(store: BuildingStore, p: Any) -> dict[str, Any]:
    if not isinstance(p, dict):
        raise bad("params must be an object")
    for k in p.keys():
        if k not in _KEYS:
            raise bad(f'unknown parameter {json.dumps(k)} (known: {", ".join(sorted(_KEYS))})')

    preds: list[Callable[[dict[str, Any]], bool]] = []
    scope: set[str] | None = None
    tiles_idx = store.tiles

    def restrict(keys: list[str] | set[str]) -> None:
        nonlocal scope
        ks = {k for k in keys if k in tiles_idx}
        scope = ks if scope is None else (scope & ks)

    strict: set[str] = set()

    def near(x0: float, y0: float, x1: float, y1: float) -> list[str]:
        out = []
        for k, t in tiles_idx.items():
            bbox = t.get("bbox")
            if bbox and bbox[0] <= x1 and bbox[2] >= x0 and bbox[1] <= y1 and bbox[3] >= y0:
                out.append(k)
        return out

    def place_tiles(x0: float, y0: float, x1: float, y1: float) -> list[str]:
        keys = near(x0, y0, x1, y1)
        home = f"{math.floor((x0 + x1) / 2.0 / _TILE_M)}_{math.floor(-(y0 + y1) / 2.0 / _TILE_M)}"
        strict.add(home)
        return [*keys, home]

    if "use" in p:
        m = any_of(p["use"], "use", text_matcher)
        preds.append(lambda r, m=m: m(r["hUse"]))

    if "landuse" in p:
        lu_ms: list[Callable[[dict[str, Any]], bool]] = []
        for v in list_arg(p["landuse"], "landuse"):
            if (isinstance(v, (int, float)) and not isinstance(v, bool)) or (
                isinstance(v, str) and _LU_NUM_RE.match(v.strip())
            ):
                c = str(v).strip().zfill(2)
                lu_ms.append(lambda r, c=c: r["lu"] == c)
            else:
                tm = text_matcher(v, "landuse")
                lu_ms.append(lambda r, tm=tm: tm(r["hLanduse"]))
        preds.append(lambda r, lu_ms=lu_ms: any(fn(r) for fn in lu_ms))

    if "bldgclass" in p:
        cs = tuple(c.upper() for c in _strings(p["bldgclass"], "bldgclass", _CLASS_RE))
        preds.append(lambda r, cs=cs: bool(r["cls"]) and r["cls"].startswith(cs))

    if "name" in p:
        m = text_matcher(p["name"], "name")
        preds.append(lambda r, m=m: bool(r["hName"]) and m(r["hName"]))

    if "address" in p:
        m = text_matcher(p["address"], "address")
        preds.append(lambda r, m=m: bool(r["hAddr"]) and m(r["hAddr"]))

    if "text" in p:
        m = text_matcher(p["text"], "text")
        preds.append(lambda r, m=m: any(m(h) for h in r["hText"]))

    if "id" in p and "ids" in p:
        raise bad("id and ids are exclusive")
    if "id" in p or "ids" in p:
        idv = p["id"] if "id" in p else p["ids"]
        s = set(_strings(idv, "id", _ID_RE))
        preds.append(lambda r, s=s: r["b"]["id"] in s)
        ts = [i[: i.index(":")] for i in s]
        strict.update(ts)
        restrict(ts)

    if "bin" in p:
        v = _digits(p["bin"], "bin")
        preds.append(lambda r, v=v: r["b"]["bin"] == v)

    if "bbl" in p:
        v = _digits(p["bbl"], "bbl")
        preds.append(lambda r, v=v: r["b"]["bbl"] == v)

    if "tile" in p:
        ts = _strings(p["tile"], "tile", _TILE_RE)
        strict.update(ts)
        restrict(ts)

    cx: float | None = None
    cy: float | None = None
    radius = math.inf
    has_center = "center" in p
    if has_center:
        cx, cy = point(p["center"], "center")
        radius_val = p["radius"] if "radius" in p else 150
        if not finite(radius_val) or radius_val < 0:
            raise bad("radius must be a number >= 0")
        radius = float(radius_val)
        restrict(place_tiles(cx - radius, cy - radius, cx + radius, cy + radius))
    elif "radius" in p:
        raise bad("radius needs a center")

    if "contains" in p:
        qx, qy = point(p["contains"], "contains")
        preds.append(
            lambda r, qx=qx, qy=qy: (
                qx >= r["minx"]
                and qx <= r["maxx"]
                and qy >= r["miny"]
                and qy <= r["maxy"]
                and rings_distance(r["rings"], qx, qy) == 0.0
            )
        )
        restrict(place_tiles(qx, qy, qx, qy))
        if cx is None:
            cx, cy = qx, qy

    limit: int | None = None
    if "limit" in p:
        lim = p["limit"]
        if not isinstance(lim, int) or isinstance(lim, bool) or lim < 1:
            raise bad("limit must be an integer >= 1")
        limit = lim

    if "footprint" in p and not isinstance(p["footprint"], bool):
        raise bad("footprint must be true or false")
    want_fp = bool(p.get("footprint", False))

    if scope is not None and len(scope) > MAX_QUERY_TILES:
        raise bad(
            f"the query reaches {len(scope)} tiles; at most {MAX_QUERY_TILES} tiles are searched per query: name fewer tiles or use a smaller radius"
        )

    missing: list[str] = []
    raw_tiles = store.resident() if scope is None else list(scope)
    tiles: list[str] = []
    for k in raw_tiles:
        if k in strict or store.installed(k):
            tiles.append(k)
        else:
            missing.append(k)
    tiles.sort(key=_tile_key_sort)
    missing.sort(key=_tile_key_sort)

    hits: list[tuple[float, dict[str, Any]]] = []
    for tile in tiles:
        for r in store.rows(tile):
            if has_center:
                assert cx is not None and cy is not None
                dx = max(r["minx"] - cx, 0.0, cx - r["maxx"])
                dy = max(r["miny"] - cy, 0.0, cy - r["maxy"])
                if math.hypot(dx, dy) > radius:
                    continue
            if preds and not all(q(r) for q in preds):
                continue
            if cx is not None and cy is not None:
                d = rings_distance(r["rings"], cx, cy)
                if has_center and d > radius:
                    continue
                hits.append((d, r))
            else:
                hits.append((0.0, r))

    if cx is not None:
        hits.sort(key=lambda item: (item[0], item[1]["b"]["area"]))

    sliced = hits if limit is None else hits[:limit]
    out: list[dict[str, Any]] = []
    for d, r in sliced:
        o = dict(r["b"])
        if cx is not None:
            o["distance"] = round(d, 2)
        if want_fp:
            rings = r["rings"]
            o["footprint"] = _pairs(rings[0])
            o["holes"] = [_pairs(h) for h in rings[1:]]
        out.append(o)

    return {
        "total": store.total,
        "tiles": len(tiles),
        "missing": missing,
        "matched": len(hits),
        "count": len(out),
        "buildings": out,
    }


queryBuildings = query_buildings


class BuildingService:
    def __init__(self, dir_path: str | Path, loaded: Callable[[], Any] | None = None) -> None:
        self._dir = dir_path
        self._loaded = loaded
        self._store: BuildingStore | None = None

    def load(self) -> int:
        if self._store is None:
            self._store = create_building_store(self._dir, loaded=self._loaded)
        return self._store.total

    def __call__(self, params: Any = None) -> dict[str, Any]:
        self.load()
        assert self._store is not None
        return query_buildings(self._store, {} if params is None else params)

    def tiles(self) -> int:
        self.load()
        assert self._store is not None
        return len(self._store.tiles)

    def installed(self) -> int:
        self.load()
        assert self._store is not None
        return self._store.installed_count()


def create_building_service(dir_path: str | Path, loaded: Callable[[], Any] | None = None) -> BuildingService:
    return BuildingService(dir_path, loaded)


createBuildingService = create_building_service
