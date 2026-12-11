// map.get_buildings: the building metadata query. Served from the sidecar tools/metadata/build_building_meta.py writes
// (client/public/data/buildings_meta.json): per compiled building (keyed `<tile>:<index>`, the key segRender and the cell
// sidecar use) its name, PLUTO building class, land use and plain-words use, BIN/BBL, address, year, floors, height, a
// footprint and its centroid in the API's ENU frame (x east, y north, z up: the base elevation). It needs no renderer
// and no streamed tiles: the sidecar is data, the answer is the same wherever the spectator is. The session loads the
// sidecar when it is created (a first query must not stall the simulation's event loop).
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
// Answer: {total, matched, count, buildings: [...]}; `total` all buildings in the sidecar, `matched` those passing the
// filters, `count` the rows returned (`limit`).
import fs from 'node:fs';

export const BUILDINGS_METHOD = 'map.get_buildings';
export const MAX_PATTERN = 128;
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

export function loadBuildings(file) {
  if (!fs.existsSync(file)) {
    throw fail('no_building_metadata', `${file} is missing: build it with tools/metadata/build_building_meta.py`);
  }
  const doc = JSON.parse(fs.readFileSync(file, 'utf8'));
  const f = Object.fromEntries(doc.fields.map((k, i) => [k, i]));
  const landuse = doc.landuse || {};
  const rows = doc.rows.map((r) => {
    const cls = r[f.bldgclass], info = doc.classes[cls] || { description: '', use: '' };
    const lu = r[f.landuse], ring = r[f.ring], holes = r[f.holes] || [], [minx, miny, maxx, maxy] = r[f.bbox];
    const base = r[f.baseY], h = r[f.height];
    const b = {
      id: r[f.key], tile: r[f.tile], index: r[f.index], name: r[f.name] || null, name_source: r[f.name_src] || null,
      bldgclass: cls || null, class_description: info.description || null, landuse: lu || null, landuse_label: landuse[lu] || null,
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
  return { rows, version: doc.version, sources: doc.sources, tiles: doc.tiles };
}

export function queryBuildings(index, p) {
  if (!p || typeof p !== 'object' || Array.isArray(p)) throw bad('params must be an object');
  for (const k of Object.keys(p)) if (!KEYS.has(k)) throw bad(`unknown parameter ${JSON.stringify(k)} (known: ${[...KEYS].join(', ')})`);
  const preds = [];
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
  if (idv !== undefined) { const s = new Set(strings(idv, 'id', /^-?\d+_-?\d+:\d+$/)); preds.push((r) => s.has(r.b.id)); }
  if (p.bin !== undefined) { const v = digits(p.bin, 'bin'); preds.push((r) => r.b.bin === v); }
  if (p.bbl !== undefined) { const v = digits(p.bbl, 'bbl'); preds.push((r) => r.b.bbl === v); }
  if (p.tile !== undefined) { const s = new Set(strings(p.tile, 'tile', /^-?\d+_-?\d+$/)); preds.push((r) => s.has(r.b.tile)); }
  let cx = null, cy = null, radius = Infinity;
  if (p.center !== undefined) {
    [cx, cy] = point(p.center, 'center');
    radius = p.radius === undefined ? 150 : p.radius;
    if (!finite(radius) || radius < 0) throw bad('radius must be a number >= 0');
  } else if (p.radius !== undefined) throw bad('radius needs a center');
  if (p.contains !== undefined) {
    const [qx, qy] = point(p.contains, 'contains');
    preds.push((r) => qx >= r.minx && qx <= r.maxx && qy >= r.miny && qy <= r.maxy && ringsDistance(r.rings, qx, qy) === 0);
    if (cx === null) { cx = qx; cy = qy; }
  }
  let limit = Infinity;
  if (p.limit !== undefined) {
    if (typeof p.limit !== 'number' || !Number.isInteger(p.limit) || p.limit < 1) throw bad('limit must be an integer >= 1');
    limit = p.limit;
  }
  if (p.footprint !== undefined && typeof p.footprint !== 'boolean') throw bad('footprint must be true or false');

  const hits = [];
  for (const r of index.rows) {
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
  // nearest first; a tie (every point inside two overlapping footprints is at 0) goes to the smaller footprint
  if (cx !== null) hits.sort((a, c) => a[0] - c[0] || a[1].b.area - c[1].b.area);
  const out = hits.slice(0, limit).map(([d, r]) => {
    const o = { ...r.b };
    if (cx !== null) o.distance = +d.toFixed(2);
    if (p.footprint) { o.footprint = pairs(r.rings[0]); o.holes = r.rings.slice(1).map(pairs); }
    return o;
  });
  return { total: index.rows.length, matched: hits.length, count: out.length, buildings: out };
}

// the session's handler: `load()` reads the sidecar now (at session creation); a query loads it if that has not worked
// yet. Throws {code, message} on a bad request or a missing sidecar.
export function createBuildingService(file) {
  let index = null;
  const load = () => { index = index || loadBuildings(file); return index.rows.length; };
  const serve = (params) => { load(); return queryBuildings(index, params === undefined ? {} : params); };
  serve.load = load;
  return serve;
}
