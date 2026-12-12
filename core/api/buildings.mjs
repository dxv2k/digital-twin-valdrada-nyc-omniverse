// map.get_buildings: the building metadata query. Served from the shards tools/metadata/build_building_meta.py writes
// (client/public/data/buildings_meta/: index.json and one <tile>.json per compiled tile): per compiled building (keyed
// `<tile>:<index>`, the key segRender and the cell sidecar use) its name, PLUTO building class, land use and plain-words
// use, BIN/BBL, address, year, floors, height, a footprint and its centroid in the API's ENU frame (x east, y north,
// z up: the base elevation). It needs no renderer. The index (a few hundred KB: per tile the building count and box) is
// read when the session is created; a tile's shard is read the first time a query reaches that tile, never all at once:
// the whole city is a million buildings. A query reaches
//   - the tiles it names (`tile`, `id`, `ids`), and
//   - the tiles whose buildings come within `center`/`radius` or hold `contains`, wherever the spectator is,
//   - else (no tile, id or place named) the tiles the core has loaded: the streamer's near ring round the spectator.
// ANDed restrictions intersect. A query reaches at most MAX_QUERY_TILES tiles (a larger radius or tile list is a
// `bad_request`; the loaded-tiles scope is the streamer's ring and is not capped). A shard is read only for an installed
// tile: the tiles the query names and the tile that holds its `center` or `contains` point must be installed (else
// `no_building_metadata`, naming the file); any other tile (reached through its buildings' box, or one of the loaded
// ring) whose shard is not installed is skipped and listed in the answer's `missing`. Shards stay in memory for the last
// MAX_SHARDS tiles reached.
//
// Request params, all optional and ANDed; an unknown key, an empty list or a value of the wrong type is a `bad_request`:
//   use          string | [string]   plain-words use label (`hospital`, `police station`, `school`): a case-insensitive
//                                    substring, or a whole-string wildcard when it holds * (any run) or ? (one character);
//                                    a list matches any. It matches the use label only; see `landuse` for the land-use name
//   landuse      string | [string]   PLUTO land-use code (`08`, `8`) or name (`public facilities`, matched as `use` is)
//   bldgclass    string | [string]   PLUTO class code prefix: `I1`, or `I` for every health facility; a list matches any
//   name         string              building name, substring or wildcard; unnamed buildings never match
//   address      string              street address, substring or wildcard
//   text         string              free text: matches the use, class description, name, address or class code
//   id | ids     string | [string]   `<tile>:<index>` (not both)
//   bin, bbl     string | integer    exact
//   tile         string | [string]   `1_-5`
//   center       {x, y[, z]}         with `radius` (m >= 0, default 150): buildings whose footprint comes within it
//   contains     {x, y}              the building whose footprint holds the point: a courtyard (hole) is not inside
//   limit        integer >= 1        at most this many rows (nearest first with `center`/`contains`, else in tile/index order)
//   footprint    boolean             include `footprint` (the outer ring) and `holes` (the courtyards): [[x, y], ...], not closed
// Patterns are at most 128 characters. Rows tied on distance come smallest footprint first (the building inside, where
// two compiled footprints overlap).
// Answer: {total, tiles, missing, matched, count, buildings: [...]}; `total` all buildings of the sidecar's index (every tile of
// the city), `tiles` how many tiles the query searched, `missing` the tiles it would have searched whose shard is not
// installed, `matched` the buildings of the searched tiles passing the filters, `count` the rows returned (`limit`).
import fs from 'node:fs';
import path from 'node:path';

export const BUILDINGS_METHOD = 'map.get_buildings';
export const MAX_PATTERN = 128;
export const MAX_SHARDS = 256;
export const MAX_QUERY_TILES = 64;
const TILE_M = 512;     // the tile grid's edge in metres (tools/metadata/build_building_meta.py TILE)
const KEYS = new Set(['use', 'landuse', 'bldgclass', 'name', 'address', 'text', 'id', 'ids', 'bin', 'bbl', 'tile', 'center', 'radius', 'contains', 'limit', 'footprint']);

export const fail = (code, message) => Object.assign(new Error(message), { code });
export const bad = (message) => fail('bad_request', message);

// Whole-string wildcard match: `*` any run of characters, `?` exactly one. Two pointers, one backtrack point (the last
// `*`): O(pattern x text) at worst, never exponential. Runs of `*` collapse; both sides are lower-case already.
export function wildcardMatch(pattern, text) {
  let p = 0, t = 0, star = -1, mark = 0;
  while (t < text.length) {
    if (p < pattern.length && (pattern[p] === '?' || pattern[p] === text[t])) { p++; t++; }
    else if (p < pattern.length && pattern[p] === '*') { star = p++; mark = t; }
    else if (star >= 0) { p = star + 1; t = ++mark; }
    else return false;
  }
  while (p < pattern.length && pattern[p] === '*') p++;
  return p === pattern.length;
}

// a matcher over lower-case haystacks: a substring, or a whole-string wildcard when the pattern holds * or ?
export function textMatcher(p, what) {
  if (typeof p !== 'string' || !p.trim()) throw bad(`${what} must be a non-empty string`);
  if (p.length > MAX_PATTERN) throw bad(`${what} is longer than ${MAX_PATTERN} characters`);
  const q = p.trim().toLowerCase();
  // a pattern's non-* characters each consume one character of the text: a text shorter than that cannot match
  if (/[*?]/.test(q)) { const w = q.replace(/\*+/g, '*'), min = w.replace(/\*/g, '').length; return (h) => h.length >= min && wildcardMatch(w, h); }
  return (h) => h.includes(q);
}
export const list = (v, what) => {
  if (!Array.isArray(v)) return [v];
  if (!v.length) throw bad(`${what} must not be an empty list`);
  return v;
};
export const anyOf = (v, what, make) => { const ms = list(v, what).map((x) => make(x, what)); return (h) => ms.some((m) => m(h)); };
export const finite = (v) => typeof v === 'number' && Number.isFinite(v);
export const point = (p, what) => {
  if (!p || typeof p !== 'object' || Array.isArray(p) || !finite(p.x) || !finite(p.y)) throw bad(`${what} must be {x, y} with numeric x and y`);
  return [p.x, p.y];
};
const strings = (v, what, ok) => list(v, what).map((x) => {
  if (typeof x !== 'string' || !ok.test(x.trim())) throw bad(`${what} has an invalid value ${JSON.stringify(x)}`);
  return x.trim();
});
const digits = (v, what) => {
  if (typeof v === 'number' && Number.isInteger(v) && v >= 0) return String(v);
  if (typeof v === 'string' && /^\d+$/.test(v.trim())) return v.trim();
  throw bad(`${what} must be a digit string or a non-negative integer`);
};

// even-odd containment over every ring of the footprint (the outer ring and its courtyards), and the distance to the
// nearest edge of any ring: 0 inside, else the metres to the building's wall (a courtyard point is that far from the wall)
function ringsDistance(rings, px, py) {
  let inside = false, best = Infinity;
  for (const ring of rings) {
    const n = ring.length / 2;
    for (let i = 0, j = n - 1; i < n; j = i++) {
      const xi = ring[2 * i], yi = ring[2 * i + 1], xj = ring[2 * j], yj = ring[2 * j + 1];
      if ((yi > py) !== (yj > py) && px < ((xj - xi) * (py - yi)) / (yj - yi) + xi) inside = !inside;
      const dx = xj - xi, dy = yj - yi, l2 = dx * dx + dy * dy;
      const t = l2 > 0 ? Math.max(0, Math.min(1, ((px - xi) * dx + (py - yi) * dy) / l2)) : 0;
      const d = Math.hypot(px - (xi + t * dx), py - (yi + t * dy));
      if (d < best) best = d;
    }
  }
  return inside ? 0 : best;
}
const pairs = (ring) => { const o = []; for (let i = 0; i < ring.length; i += 2) o.push([ring[i], ring[i + 1]]); return o; };

const tileOrder = (a, b) => { const [ax, az] = a.split('_').map(Number), [bx, bz] = b.split('_').map(Number); return ax - bx || az - bz; };

// the sidecar directory's index: the shared tables and, per tile, its building count and box; no shard is read
export function loadBuildingIndex(dir) {
  const file = path.join(dir, 'index.json');
  if (!fs.existsSync(file)) {
    throw fail('no_building_metadata', `building metadata is not installed (${file} is missing): fetch it with tools/metadata/fetch_building_meta.py or build it with tools/metadata/build_building_meta.py`);
  }
  const doc = JSON.parse(fs.readFileSync(file, 'utf8'));
  return { dir, version: doc.version, sources: doc.sources, fields: Object.fromEntries(doc.fields.map((k, i) => [k, i])),
    classes: doc.classes, landuse: doc.landuse || {}, tiles: new Map(Object.entries(doc.tiles)), total: doc.totals.buildings };
}

// one tile's shard as the query's records
function readShard(idx, tile) {
  const file = path.join(idx.dir, `${tile}.json`);
  if (!fs.existsSync(file)) {
    throw fail('no_building_metadata', `building metadata for tile ${tile} is not installed (${file} is missing): fetch it with tools/metadata/fetch_building_meta.py or build it with tools/metadata/build_building_meta.py`);
  }
  const doc = JSON.parse(fs.readFileSync(file, 'utf8'));
  const f = idx.fields;
  return doc.rows.map((r) => {
    const cls = r[f.bldgclass], info = idx.classes[cls] || { description: '', use: '' };
    const lu = r[f.landuse], ring = r[f.ring], holes = r[f.holes] || [], [minx, miny, maxx, maxy] = r[f.bbox];
    const base = r[f.baseY], h = r[f.height];
    const b = {
      id: `${tile}:${r[f.index]}`, tile, index: r[f.index], name: r[f.name] || null, name_source: r[f.name_src] || null,
      bldgclass: cls || null, class_description: info.description || null, landuse: lu || null, landuse_label: idx.landuse[lu] || null,
      use: info.use || null, bin: r[f.bin] || null, bbl: r[f.bbl] || null, address: r[f.address] || null,
      year: r[f.year] > 0 ? r[f.year] : null, floors: r[f.floors], height: h, base_height: base,
      location: { x: r[f.x], y: r[f.y], z: base },
      bounding_box: { location: { x: (minx + maxx) / 2, y: (miny + maxy) / 2, z: base + h / 2 }, extent: { x: (maxx - minx) / 2, y: (maxy - miny) / 2, z: h / 2 } },
      area: r[f.area], match: r[f.match] || null, pluto_join: r[f.pluto_join] || null,
    };
    return { b, rings: [ring, ...holes], minx, miny, maxx, maxy,
      // lower-case haystacks the filters match against
      hUse: (b.use || '').toLowerCase(), hLanduse: (b.landuse_label || '').toLowerCase(), hName: (b.name || '').toLowerCase(), hAddr: (b.address || '').toLowerCase(),
      hText: [b.use, b.class_description, b.name, b.address, b.bldgclass].map((x) => (x || '').toLowerCase()),
      cls: (cls || '').toUpperCase(), lu: lu || '' };
  });
}

// The sidecar as the query sees it: `rows(tile)` reads a shard on first use and keeps the last `maxShards`; `resident()` the
// indexed tiles the core has loaded (`loaded()` lists the streamer's tile keys).
export function createBuildingStore(dir, { loaded = () => [], maxShards = MAX_SHARDS } = {}) {
  const idx = loadBuildingIndex(dir);
  const shards = new Map();
  return {
    version: idx.version, sources: idx.sources, total: idx.total, tiles: idx.tiles,
    rows(tile) {
      let r = shards.get(tile);
      if (r) shards.delete(tile); else r = readShard(idx, tile);
      shards.set(tile, r);
      if (shards.size > maxShards) shards.delete(shards.keys().next().value);
      return r;
    },
    resident: () => [...loaded()].filter((k) => idx.tiles.has(k)),
    // the index lists every tile of the city; a shard is on disk only for the tiles fetched or built
    installed: (tile) => shards.has(tile) || fs.existsSync(path.join(idx.dir, `${tile}.json`)),
    installedCount: () => fs.readdirSync(idx.dir).filter((f) => /^-?\d+_-?\d+\.json$/.test(f)).length,
    shardsHeld: () => shards.size,
  };
}

export function queryBuildings(store, p) {
  if (!p || typeof p !== 'object' || Array.isArray(p)) throw bad('params must be an object');
  for (const k of Object.keys(p)) if (!KEYS.has(k)) throw bad(`unknown parameter ${JSON.stringify(k)} (known: ${[...KEYS].join(', ')})`);
  const preds = [];
  // the tiles the query may reach: each restriction (a named tile or id, a place) narrows it; null = none named yet
  let scope = null;
  const restrict = (keys) => { const ks = new Set(keys.filter((k) => store.tiles.has(k))); scope = scope === null ? ks : new Set([...scope].filter((k) => ks.has(k))); };
  // the tiles whose shard must be installed if they are in the scope: the named ones and the tile that holds a place
  const strict = new Set();
  // a place (ENU x east, y north) is in tile floor(x / 512)_floor(-y / 512): that tile is searched and must be installed,
  // the tiles that only reach it through their building box are skipped when their shard is not installed
  const placeTiles = (x0, y0, x1, y1) => {
    const keys = near(x0, y0, x1, y1), home = `${Math.floor((x0 + x1) / 2 / TILE_M)}_${Math.floor(-(y0 + y1) / 2 / TILE_M)}`;
    strict.add(home);
    return [...keys, home];
  };
  const near = (x0, y0, x1, y1) => [...store.tiles].filter(([, t]) => t.bbox && t.bbox[0] <= x1 && t.bbox[2] >= x0 && t.bbox[1] <= y1 && t.bbox[3] >= y0).map(([k]) => k);
  if (p.use !== undefined) { const m = anyOf(p.use, 'use', textMatcher); preds.push((r) => m(r.hUse)); }
  if (p.landuse !== undefined) {
    const ms = list(p.landuse, 'landuse').map((v) => {
      if (typeof v === 'number' || (typeof v === 'string' && /^\d{1,2}$/.test(v.trim()))) { const c = String(v).trim().padStart(2, '0'); return (r) => r.lu === c; }
      const m = textMatcher(v, 'landuse');
      return (r) => m(r.hLanduse);
    });
    preds.push((r) => ms.some((m) => m(r)));
  }
  if (p.bldgclass !== undefined) {
    const cs = strings(p.bldgclass, 'bldgclass', /^[A-Za-z][A-Za-z0-9]?$/).map((c) => c.toUpperCase());
    preds.push((r) => r.cls && cs.some((c) => r.cls.startsWith(c)));
  }
  if (p.name !== undefined) { const m = textMatcher(p.name, 'name'); preds.push((r) => r.hName && m(r.hName)); }
  if (p.address !== undefined) { const m = textMatcher(p.address, 'address'); preds.push((r) => r.hAddr && m(r.hAddr)); }
  if (p.text !== undefined) { const m = textMatcher(p.text, 'text'); preds.push((r) => r.hText.some(m)); }
  if (p.id !== undefined && p.ids !== undefined) throw bad('id and ids are exclusive');
  const idv = p.id !== undefined ? p.id : p.ids;
  if (idv !== undefined) { const s = new Set(strings(idv, 'id', /^-?\d+_-?\d+:\d+$/)); preds.push((r) => s.has(r.b.id)); const ts = [...s].map((i) => i.slice(0, i.indexOf(':'))); ts.forEach((t) => strict.add(t)); restrict(ts); }
  if (p.bin !== undefined) { const v = digits(p.bin, 'bin'); preds.push((r) => r.b.bin === v); }
  if (p.bbl !== undefined) { const v = digits(p.bbl, 'bbl'); preds.push((r) => r.b.bbl === v); }
  if (p.tile !== undefined) { const ts = strings(p.tile, 'tile', /^-?\d+_-?\d+$/); ts.forEach((t) => strict.add(t)); restrict(ts); }
  let cx = null, cy = null, radius = Infinity;
  if (p.center !== undefined) {
    [cx, cy] = point(p.center, 'center');
    radius = p.radius === undefined ? 150 : p.radius;
    if (!finite(radius) || radius < 0) throw bad('radius must be a number >= 0');
    restrict(placeTiles(cx - radius, cy - radius, cx + radius, cy + radius));
  } else if (p.radius !== undefined) throw bad('radius needs a center');
  if (p.contains !== undefined) {
    const [qx, qy] = point(p.contains, 'contains');
    preds.push((r) => qx >= r.minx && qx <= r.maxx && qy >= r.miny && qy <= r.maxy && ringsDistance(r.rings, qx, qy) === 0);
    restrict(placeTiles(qx, qy, qx, qy));
    if (cx === null) { cx = qx; cy = qy; }
  }
  let limit = Infinity;
  if (p.limit !== undefined) {
    if (typeof p.limit !== 'number' || !Number.isInteger(p.limit) || p.limit < 1) throw bad('limit must be an integer >= 1');
    limit = p.limit;
  }
  if (p.footprint !== undefined && typeof p.footprint !== 'boolean') throw bad('footprint must be true or false');

  // nothing named: the tiles the core has loaded, the ones whose shard is installed; the others are listed in `missing`
  // (a tile that is named, or holds the named place, must have its shard: reading it fails, saying how to get it).
  // In the tile grid's order, so unsorted answers are in tile/index order.
  if (scope !== null && scope.size > MAX_QUERY_TILES) {
    throw bad(`the query reaches ${scope.size} tiles; at most ${MAX_QUERY_TILES} tiles are searched per query: name fewer tiles or use a smaller radius`);
  }
  const missing = [];
  const tiles = (scope === null ? store.resident() : [...scope]).filter((k) => strict.has(k) || store.installed(k) || (missing.push(k), false)).sort(tileOrder);
  missing.sort(tileOrder);
  const hits = [];
  for (const tile of tiles) {
    for (const r of store.rows(tile)) {
      if (p.center !== undefined) {
        const dx = Math.max(r.minx - cx, 0, cx - r.maxx), dy = Math.max(r.miny - cy, 0, cy - r.maxy);
        if (Math.hypot(dx, dy) > radius) continue;
      }
      if (!preds.every((q) => q(r))) continue;
      if (cx !== null) {
        const d = ringsDistance(r.rings, cx, cy);
        if (p.center !== undefined && d > radius) continue;
        hits.push([d, r]);
      } else hits.push([0, r]);
    }
  }
  // nearest first; a tie (every point inside two overlapping footprints is at 0) goes to the smaller footprint
  if (cx !== null) hits.sort((a, c) => a[0] - c[0] || a[1].b.area - c[1].b.area);
  const out = hits.slice(0, limit).map(([d, r]) => {
    const o = { ...r.b };
    if (cx !== null) o.distance = +d.toFixed(2);
    if (p.footprint) { o.footprint = pairs(r.rings[0]); o.holes = r.rings.slice(1).map(pairs); }
    return o;
  });
  return { total: store.total, tiles: tiles.length, missing, matched: hits.length, count: out.length, buildings: out };
}

// the session's handler: `load()` reads the index now (at session creation); a query loads it if that has not worked yet.
// `loaded()` lists the tile keys the core has loaded (the streamer's), the scope of a query that names no tile or place.
// Throws {code, message} on a bad request or a missing sidecar.
export function createBuildingService(dir, loaded) {
  let store = null;
  const load = () => { store = store || createBuildingStore(dir, { loaded }); return store.total; };
  const serve = (params) => { load(); return queryBuildings(store, params === undefined ? {} : params); };
  serve.load = load;
  serve.tiles = () => { load(); return store.tiles.size; };
  serve.installed = () => { load(); return store.installedCount(); };
  return serve;
}
