// map.get_road_segments: the road graph of the loaded city as data. The core's traffic model (client/src/sim/traffic.js, the
// page's own) holds one edge per compiled road segment of every streamed tile: a polyline, a width, a lane count, a
// one-way flag and, since the street names of the tile header's name table ride along, the street's name. This request
// lists those edges in the API's ENU frame (x east, y north, z up; bridge.js fromThree: x = x, y = -z, z = y of the
// model's frame), so a client can draw the street grid, find a street by name or walk the graph without a renderer.
// It sees what map.get_waypoint and map.get_junctions see: the tiles streamed in around the spectator (the near ring is
// 1000 m), so `id` is the waypoint's `road_id` and `junction_a` / `junction_b` are the ids map.get_junctions returns.
//
// Request params, all optional and ANDed; an unknown key or a value of the wrong type is a `bad_request`:
//   center    {x, y[, z]}        with `radius` (m >= 0, default 150): the segments whose polyline comes within it
//   name      string | [string]  street name: a case-insensitive substring, or a whole-string wildcard when it holds * or ?
//                                (map.get_buildings' matcher); a list matches any; unnamed segments never match
//   geometry  boolean            true (default): include `polyline`; false: leave it out (a name census is then cheap)
// Answer: {total, count, segments}; `total` all segments of the graph, `count` the rows returned, ordered by id. A row:
//   id, name (null when the segment has none), polyline [[x, y, z], ...] (m, 0.01 m), length (m along the polyline),
//   width (m, the roadway), lanes (travel lanes, both directions), lanes_per_direction, oneway (true: cars run along
//   the polyline: a one-way edge the traffic model runs last point to first is reported turned round, with `node_a` /
//   `node_b` and `junction_a` / `junction_b` swapped, and `reversed` true; a two-way segment is never turned), road_class (0 highway .. 5 path; the waypoint's), speed_limit (km/h),
//   node_a / node_b (the graph nodes at the polyline's first and last point: segments that meet share a node id),
//   reversed (true when the polyline was turned round: the road's own `s` and its waypoint ids count from the last point),
//   junction_a / junction_b (the junction at that end, the id map.get_junctions gives it, or null where fewer than three
//   roads meet there: a dead end or a street that merely changes segment).
import { bad, finite, point, anyOf, textMatcher } from './buildings.mjs';

export const ROADMAP_METHOD = 'map.get_road_segments';
const KEYS = new Set(['center', 'radius', 'name', 'geometry']);
const r2 = (v) => Math.round(v * 100) / 100;

// the metres from (px, pz) to the polyline's nearest segment, in the model's x/z plane
function polylineDistance(pts, px, pz) {
  let best = Infinity;
  for (let i = 1; i < pts.length; i++) {
    const ax = pts[i - 1][0], az = pts[i - 1][2], dx = pts[i][0] - ax, dz = pts[i][2] - az, l2 = dx * dx + dz * dz;
    const t = l2 > 0 ? Math.max(0, Math.min(1, ((px - ax) * dx + (pz - az) * dz) / l2)) : 0;
    const d = Math.hypot(px - (ax + t * dx), pz - (az + t * dz));
    if (d < best) best = d;
  }
  return best;
}

// `traffic` is the core's Traffic model; the graph is read live, so it is the same one the waypoint queries see
export function queryTopology(traffic, p) {
  if (!p || typeof p !== 'object' || Array.isArray(p)) throw bad('params must be an object');
  for (const k of Object.keys(p)) if (!KEYS.has(k)) throw bad(`unknown parameter ${JSON.stringify(k)} (known: ${[...KEYS].join(', ')})`);
  let near = null;
  if (p.center !== undefined) {
    const [cx, cy] = point(p.center, 'center');
    const radius = p.radius === undefined ? 150 : p.radius;
    if (!finite(radius) || radius < 0) throw bad('radius must be a number >= 0');
    near = { x: cx, z: -cy, radius };
  } else if (p.radius !== undefined) throw bad('radius needs a center');
  const match = p.name === undefined ? null : anyOf(p.name, 'name', textMatcher);
  if (p.geometry !== undefined && typeof p.geometry !== 'boolean') throw bad('geometry must be true or false');
  const geometry = p.geometry !== false;

  // a node's junction, decided as bridge.js junctions() does (the traffic model's current clusters): the id of its 22 m
  // cluster (the key map.get_junctions reports) when three or more of the roads that meet there still exist
  const jOf = new Map();
  const junctionOf = (k) => {
    if (jOf.has(k)) return jOf.get(k);
    const g = traffic.junction?.get(k) || traffic.nodes.get(k);
    const id = g && g.out.filter((o) => traffic.edges.has(o.id)).length >= 3 ? (g.keys ? g.keys[0] : k) : null;
    jOf.set(k, id);
    return id;
  };
  const segments = [];
  for (const e of traffic.edges.values()) {
    const name = e.name || null;
    if (match && !(name && match(name.toLowerCase()))) continue;
    if (near && polylineDistance(e.pts, near.x, near.z) > near.radius) continue;
    const rev = e.oneway < 0;
    const s = {
      id: e.id, name, length: r2(e.len), width: r2(e.width), lanes: e.lanes, lanes_per_direction: e.oneway !== 0 ? e.lanes : Math.max(1, Math.floor(e.lanes / 2)),
      oneway: e.oneway !== 0, road_class: e.rclass, speed_limit: +(e.speed * 3.6).toFixed(1),
      node_a: rev ? e.b : e.a, node_b: rev ? e.a : e.b, junction_a: junctionOf(rev ? e.b : e.a), junction_b: junctionOf(rev ? e.a : e.b),
      reversed: rev,
    };
    if (geometry) {
      s.polyline = e.pts.map((q) => [r2(q[0]), r2(-q[2]), r2(q[1])]);
      if (rev) s.polyline.reverse();
    }
    segments.push(s);
  }
  segments.sort((a, b) => a.id - b.id);
  return { total: traffic.edges.size, count: segments.length, segments };
}

// the session's handler: throws {code, message} on a bad request
export const createRoadmapService = (traffic) => (params) => queryTopology(traffic, params === undefined ? {} : params);
