// map.get_buildings: the building metadata query. Served from the sidecar tools/metadata/build_building_meta.py writes
// (client/public/data/buildings_meta.json): per compiled building (keyed `<tile>:<index>`, the key segRender and the cell
// sidecar use) its name, PLUTO building class, land use and plain-words use, BIN/BBL, address, year, floors, height, a
// footprint and its centroid in the API's ENU frame (x east, y north, z up: the base elevation). It needs no renderer
// and no streamed tiles: the sidecar is data, the answer is the same wherever the spectator is.
//
// Request params, all optional and ANDed (docs/api/protocol.md style):
//   use          string | [string]   plain-words use (`hospital`, `police station`, `school`) or land-use name; a substring,
//                                    or a glob when it holds * or ?; case-insensitive; a list matches any
//   bldgclass    string | [string]   PLUTO class code prefix: `I1`, or `I` for every health facility; a list matches any
//   name         string              building name, substring or glob; unnamed buildings never match
//   address      string              street address substring
//   text         string              free text: matches the use, class description, name, address or class code
//   id | ids     string | [string]   `<tile>:<index>`
//   bin, bbl     string              exact
//   tile         string | [string]   `1_-5`
//   center       {x, y[, z]}         with `radius` (m, default 150): buildings whose footprint comes within it
//   contains     {x, y}              the building whose footprint holds the point
//   limit        int                 at most this many rows (nearest first with `center`, else in tile/index order)
//   footprint    bool                include `footprint`: [[x, y], ...] (the closed outer ring)
// Answer: {total, matched, count, buildings: [...]}; `total` all buildings in the sidecar, `matched` those passing the
// filters, `count` the rows returned (`limit`).
import fs from 'node:fs';

export const BUILDINGS_METHOD = 'map.get_buildings';

const fail = (code, message) => Object.assign(new Error(message), { code });

function glob(pat) {
  const esc = pat.toLowerCase().replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.');
  return new RegExp(`^${esc}$`);
}
// a matcher over lower-case haystacks: a substring, or a whole-string glob when the pattern holds * or ?
function textMatcher(p, what) {
  if (typeof p !== 'string' || !p.trim()) throw fail('bad_request', `${what} must be a non-empty string`);
  const q = p.trim().toLowerCase();
  if (/[*?]/.test(q)) { const re = glob(q); return (h) => re.test(h); }
  return (h) => h.includes(q);
}
const list = (v) => (Array.isArray(v) ? v : [v]);
const anyOf = (v, what, make) => { const ms = list(v).map((x) => make(x, what)); return (h) => ms.some((m) => m(h)); };
const point = (p, what) => {
  if (!p || typeof p !== 'object' || !Number.isFinite(+p.x) || !Number.isFinite(+p.y)) throw fail('bad_request', `${what} must be {x, y}`);
  return [+p.x, +p.y];
};

// distance from a point to the closed ring (flat [x0, y0, x1, y1, ...]); 0 inside
function ringDistance(ring, px, py) {
  const n = ring.length / 2;
  let inside = false, best = Infinity;
  for (let i = 0, j = n - 1; i < n; j = i++) {
    const xi = ring[2 * i], yi = ring[2 * i + 1], xj = ring[2 * j], yj = ring[2 * j + 1];
    if ((yi > py) !== (yj > py) && px < ((xj - xi) * (py - yi)) / (yj - yi) + xi) inside = !inside;
    const dx = xj - xi, dy = yj - yi, l2 = dx * dx + dy * dy;
    const t = l2 > 0 ? Math.max(0, Math.min(1, ((px - xi) * dx + (py - yi) * dy) / l2)) : 0;
    const d = Math.hypot(px - (xi + t * dx), py - (yi + t * dy));
    if (d < best) best = d;
  }
  return inside ? 0 : best;
}

export function loadBuildings(file) {
  if (!fs.existsSync(file)) {
    throw fail('no_building_metadata', `${file} is missing: build it with tools/metadata/build_building_meta.py (docs/api/buildings.md)`);
  }
  const doc = JSON.parse(fs.readFileSync(file, 'utf8'));
  const f = Object.fromEntries(doc.fields.map((k, i) => [k, i]));
  const landuse = doc.landuse || {};
  const rows = doc.rows.map((r) => {
    const cls = r[f.bldgclass], info = doc.classes[cls] || { description: '', use: '' };
    const lu = r[f.landuse], ring = r[f.ring], [minx, miny, maxx, maxy] = r[f.bbox];
    const base = r[f.baseY], h = r[f.height];
    const b = {
      id: r[f.key], tile: r[f.tile], index: r[f.index], name: r[f.name] || null, name_source: r[f.name_src] || null,
      bldgclass: cls || null, class_description: info.description || null, landuse: lu || null, landuse_label: landuse[lu] || null,
      use: info.use || null, bin: r[f.bin] || null, bbl: r[f.bbl] || null, address: r[f.address] || null,
      year: r[f.year] > 0 ? r[f.year] : null, floors: r[f.floors], height: h, base_height: base,
      location: { x: r[f.x], y: r[f.y], z: base },
      bounding_box: { location: { x: (minx + maxx) / 2, y: (miny + maxy) / 2, z: base + h / 2 }, extent: { x: (maxx - minx) / 2, y: (maxy - miny) / 2, z: h / 2 } },
      area: r[f.area], match: r[f.match] || null,
    };
    return { b, ring, minx, miny, maxx, maxy,
      // lower-case haystacks the filters match against
      hUse: [b.use || '', b.landuse_label || ''].map((x) => x.toLowerCase()), hName: (b.name || '').toLowerCase(), hAddr: (b.address || '').toLowerCase(),
      hText: [b.use, b.class_description, b.name, b.address, b.bldgclass].map((x) => (x || '').toLowerCase()),
      cls: (cls || '').toUpperCase() };
  });
  return { rows, version: doc.version, sources: doc.sources, tiles: doc.tiles };
}

export function queryBuildings(index, p = {}) {
  const preds = [];
  if (p.use != null) { const m = anyOf(p.use, 'use', textMatcher); preds.push((r) => r.hUse.some(m)); }
  if (p.bldgclass != null) {
    const cs = list(p.bldgclass).map((c) => { if (typeof c !== 'string' || !c.trim()) throw fail('bad_request', 'bldgclass must be a class code string'); return c.trim().toUpperCase(); });
    preds.push((r) => r.cls && cs.some((c) => r.cls.startsWith(c)));
  }
  if (p.name != null) { const m = textMatcher(p.name, 'name'); preds.push((r) => r.hName && m(r.hName)); }
  if (p.address != null) { const m = textMatcher(p.address, 'address'); preds.push((r) => r.hAddr && m(r.hAddr)); }
  if (p.text != null) { const m = textMatcher(p.text, 'text'); preds.push((r) => r.hText.some(m)); }
  const ids = p.id != null ? list(p.id) : p.ids != null ? list(p.ids) : null;
  if (ids) { const s = new Set(ids.map(String)); preds.push((r) => s.has(r.b.id)); }
  if (p.bin != null) { const v = String(p.bin); preds.push((r) => r.b.bin === v); }
  if (p.bbl != null) { const v = String(p.bbl); preds.push((r) => r.b.bbl === v); }
  if (p.tile != null) { const s = new Set(list(p.tile).map(String)); preds.push((r) => s.has(r.b.tile)); }
  let cx = null, cy = null, radius = Infinity;
  if (p.center != null) {
    [cx, cy] = point(p.center, 'center');
    radius = p.radius == null ? 150 : +p.radius;
    if (!(radius >= 0)) throw fail('bad_request', 'radius must be a number >= 0');
  } else if (p.radius != null) throw fail('bad_request', 'radius needs a center');
  if (p.contains != null) {
    const [qx, qy] = point(p.contains, 'contains');
    preds.push((r) => qx >= r.minx && qx <= r.maxx && qy >= r.miny && qy <= r.maxy && ringDistance(r.ring, qx, qy) === 0);
    if (cx === null) { cx = qx; cy = qy; }
  }
  let limit = Infinity;
  if (p.limit != null) { limit = Math.trunc(+p.limit); if (!(limit >= 1)) throw fail('bad_request', 'limit must be an integer >= 1'); }

  const hits = [];
  for (const r of index.rows) {
    if (cx !== null && p.center != null) {
      const dx = Math.max(r.minx - cx, 0, cx - r.maxx), dy = Math.max(r.miny - cy, 0, cy - r.maxy);
      if (Math.hypot(dx, dy) > radius) continue;
    }
    if (!preds.every((q) => q(r))) continue;
    if (cx !== null) {
      const d = ringDistance(r.ring, cx, cy);
      if (p.center != null && d > radius) continue;
      hits.push([d, r]);
    } else hits.push([0, r]);
  }
  if (cx !== null) hits.sort((a, c) => a[0] - c[0]);
  const out = hits.slice(0, limit).map(([d, r]) => {
    const o = { ...r.b };
    if (cx !== null) o.distance = +d.toFixed(2);
    if (p.footprint) { o.footprint = []; for (let i = 0; i < r.ring.length; i += 2) o.footprint.push([r.ring[i], r.ring[i + 1]]); }
    return o;
  });
  return { total: index.rows.length, matched: hits.length, count: out.length, buildings: out };
}

// the session's handler: loads the sidecar on first use and answers the request; throws {code, message} on a bad one
export function createBuildingService(file) {
  let index = null;
  return (params) => { index = index || loadBuildings(file); return queryBuildings(index, params || {}); };
}
