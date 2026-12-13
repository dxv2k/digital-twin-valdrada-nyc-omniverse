// The ground-class fill's bench and bit-identity check (core/api/render.mjs `groundClasses`, docs-vitepress/specs/render-protocol.md
// section 11): the pre-change function below, kept verbatim as the reference, and the core's own against it on the real
// tile set and real capture geometry at W 120th St & Amsterdam Ave — the start point `tools/core/serve.mjs` and
// check_ground_classes.py use. The world is the core's (createWorld: the real streamer, the real tiles, the same startup
// serve.mjs runs), the cameras are the render protocol's (a three.js camera's quaternion, vertical fov, frame aspect),
// and the depth planes are what a renderer with a flat ground answers (the same construction check_ground_classes.py's
// stub uses), with sky rows at depth_max and optional depth noise for roofs and ledges.
//
// Per view: the reference and the core's fill once, pixel for pixel (mismatches must be 0), then the reference and the
// core's over `reps` captures: p50/p95 of the fill's own time, and the core's first capture at the view with the cache
// cleared (the cold one). Views: 3 m, 25 m and 80 m above the ground looking down; 3 m across the intersection at two
// yaws; a rough depth; the 3 m view with the ~531k unlabelled pixels of the measured M1 captures (the top 305 rows
// labelled, as a renderer labels the buildings and the sky).
//
//   node core/api/bench_ground_classes.mjs [--reps 20] [--seed 1] [--views <regex>] [--json out.json]
//
// Exit status 1 when a view's fill differs from the reference.
globalThis.location = { search: '?shot=1&hud=0&life=0&clean=1' };   // the page query boot_check.mjs uses
await import('../env/shim.mjs');
const THREE = await import('three');
const { createWorld } = await import('../sim/world.mjs');
const { unproject } = await import('../../sim/shared/geo.js');
const { groundClasses, groundClassesCacheClear } = await import('./render.mjs');

const argv = process.argv.slice(2);
const opt = (k, d = null) => { const i = argv.indexOf('--' + k); return i >= 0 && i + 1 < argv.length ? argv[i + 1] : d; };
const REPS = parseInt(opt('reps', '20'), 10), SEED = parseInt(opt('seed', '1'), 10);
const VIEW_FILTER = opt('views', null) ? new RegExp(opt('views')) : null;

// ---------------------------------------------------------------- the reference: groundClasses before the cache
// (copied from core/api/render.mjs before its 2026-12-04 change; do not edit)
const GROUND_TOL = 0.3, KERB_STEP = 0.06, EDGE = 8;
const KIND_CLASS = { asphalt: 3, sidewalk: 4, busred: 10, gutter: 11, brick: 13, plaza: 13, path: 14, gravel: 14, grass: 16, grassU: 16 };
const TERRAIN_CLASS = 15;
const TILE = 512;
function groundClassesRef(sem, depth, w, h, camera, depthMax, streamer) {
  const q = new THREE.Quaternion(camera.quat[0], camera.quat[1], camera.quat[2], camera.quat[3]);
  const r = new THREE.Vector3(1, 0, 0).applyQuaternion(q), u = new THREE.Vector3(0, 1, 0).applyQuaternion(q), f = new THREE.Vector3(0, 0, -1).applyQuaternion(q);
  // (the renderer's horizontal field from the camera's aspect, its vertical one from the frame's: ValdradaFrames.h HFov)
  const tanX = Math.tan((camera.fov_y_deg * Math.PI) / 360) * (camera.aspect || w / h), tanY = (tanX * h) / w;
  const [px, py, pz] = camera.pos;
  const far = depthMax * 0.999;
  const edgeOf = (x, z) => {
    const ix = Math.floor(x / TILE), iz = Math.floor(z / TILE), fx = x - ix * TILE, fz = z - iz * TILE;
    return [ix, iz, fx < EDGE ? -1 : fx > TILE - EDGE ? 1 : 0, fz < EDGE ? -1 : fz > TILE - EDGE ? 1 : 0];
  };
  const info = (x, z) => streamer.surfaceInfoAt(x, z, 0.3);
  // (no tile answers in an edge's band: the nearest answer across the band, square to the edge, on the pixel's surface)
  const across = (x, z, y) => {
    const [, , dx, dz] = edgeOf(x, z);
    if (!dx && !dz) return null;
    for (let d = 0.5; d <= EDGE + 1; d += 0.5)
      for (const [ox, oz] of dx ? [[d, 0], [-d, 0]] : [[0, d], [0, -d]]) {
        const t = info(x + ox, z + oz);
        if (t && Math.abs(y - t.y) < GROUND_TOL) return t;
      }
    return null;
  };
  let n = 0, ci0 = NaN, cj0 = NaN, s0 = null, nb0 = null, mixed0 = false;
  for (let j = 0; j < h; j++) {
    const ny = (1 - (2 * (j + 0.5)) / h) * tanY;
    for (let i = 0; i < w; i++) {
      const k = j * w + i;
      if (sem[k] !== 0) continue;
      const d = depth[k];
      if (!(d > 0) || d >= far) continue;
      const nx = ((2 * (i + 0.5)) / w - 1) * tanX;
      const x = px + d * (f.x + nx * r.x + ny * u.x), y = py + d * (f.y + nx * r.y + ny * u.y), z = pz + d * (f.z + nx * r.z + ny * u.z);
      // (a 5 cm cell's answers serve the next pixels in it: the near ground spans many pixels a cell)
      const ci = Math.floor(x * 20), cj = Math.floor(z * 20);
      if (ci !== ci0 || cj !== cj0) {
        ci0 = ci; cj0 = cj; s0 = info(x, z) || across(x, z, y);
        nb0 = [info(x + 0.5, z), info(x - 0.5, z), info(x, z + 0.5), info(x, z - 0.5)];
        mixed0 = nb0.some((t) => t && (!s0 || t.kind !== s0.kind));
      }
      let s = s0, dy = s ? Math.abs(y - s.y) : Infinity;
      if (mixed0 || dy > KERB_STEP) for (const t of nb0) if (t && Math.abs(y - t.y) < dy - KERB_STEP / 3) { s = t; dy = Math.abs(y - t.y); }
      let c = 0;
      if (s && dy < GROUND_TOL) c = KIND_CLASS[s.kind] || 0;
      else {
        const g = streamer.terrainAt(x, z);
        if (g !== null && Number.isFinite(g) && Math.abs(y - g) < GROUND_TOL) c = TERRAIN_CLASS;
      }
      if (c) { sem[k] = c; n++; }
    }
  }
  return n;
}

// ---------------------------------------------------------------- the core's world, at the start serve.mjs uses
const W = await createWorld({ seed: SEED });
const LAT0 = 40.7831, LON0 = -73.9712, M_LAT = 111132.0, M_LON = 111320.0 * Math.cos((LAT0 * Math.PI) / 180);
const SX = (-73.95905 - LON0) * M_LON, SZ = -(40.80955 - LAT0) * M_LAT;
{ // the camera at the start, as boot_check.mjs moves one (two keys, the second a metre on, so the path holds still)
  const [lon, lat] = unproject(SX, SZ), [lon2, lat2] = unproject(SX, SZ - 200);
  const [lonA, latA] = unproject(SX - 1, SZ - 1), [lonB, latB] = unproject(SX + 1, SZ + 1);
  W.setPath({ duration: 1e6, ease: 0, keys: [{ p: [lon, lat, 30], look: [lon2, lat2, 0] }, { p: [lonA, latA, 30], look: [lonB, latB, 0] }] });
}
const tLoad = performance.now();
await W.step(0);
const loadS = (performance.now() - tLoad) / 1000;
const ST = W.streamer;
const anchor = ST.surfaceInfoAt(SX, SZ, 0.3);
const GROUND_Y = anchor ? anchor.y : ST.terrainAt(SX, SZ);
console.log(`[bench_ground_classes] world: ${ST.stats.near} tiles round (${SX.toFixed(1)}, ${SZ.toFixed(1)}) in ${loadS.toFixed(1)} s; `
  + `surface ${anchor ? `${anchor.kind} @ ${anchor.y.toFixed(3)}` : 'none'}, terrain ${ST.terrainAt(SX, SZ) ?? 'none'}`);

// ---------------------------------------------------------------- the views and their planes
const WIDTH = 1280, HEIGHT = 720, DEPTH_MAX = 20000;
const VIEWS = [
  { name: '3m top', height: 3, yaw: 0, pitch: -89.5, reps: REPS },
  { name: '3m top, 531k unlabelled', height: 3, yaw: 0, pitch: -89.5, labelledRows: 305, reps: REPS },
  { name: '25m top', height: 25, yaw: 0, pitch: -89.5, reps: REPS },
  { name: '80m top', height: 80, yaw: 0, pitch: -89.5, reps: Math.min(REPS, 5) },
  { name: '3m across the intersection (yaw 45, pitch -20)', height: 3, yaw: 45, pitch: -20, reps: REPS },
  { name: '3m across the intersection (yaw 135, pitch -12), sky', height: 3, yaw: 135, pitch: -12, skyRows: 60, reps: REPS },
  { name: '3m rough depth (2% noise), sky', height: 3, yaw: 30, pitch: -35, skyRows: 20, noise: 0.02, reps: REPS },
  { name: '25m along the street (yaw 200, pitch -10)', height: 25, yaw: 200, pitch: -10, reps: Math.min(REPS, 5) },
].filter((V) => !VIEW_FILTER || VIEW_FILTER.test(V.name));

function cameraAt(height, yaw, pitch) {
  const o = new THREE.Object3D();
  o.position.set(SX, GROUND_Y + height, SZ);
  o.rotation.order = 'YXZ';
  o.rotation.y = (yaw * Math.PI) / 180;
  o.rotation.x = (pitch * Math.PI) / 180;
  o.updateMatrixWorld();
  const q = o.quaternion;
  return { pos: [SX, GROUND_Y + height, SZ], quat: [q.x, q.y, q.z, q.w], fov_y_deg: 58, aspect: WIDTH / HEIGHT };
}
// the flat ground of a renderer without a solid scene, as check_ground_classes.py's stub answers it: metres along the
// view axis, sky at depth_max; `noise` multiplies the depth by up to ±2% (roofs, ledges, a rough read)
function depthPlane(camera, skyRows, noise) {
  const q = new THREE.Quaternion(camera.quat[0], camera.quat[1], camera.quat[2], camera.quat[3]);
  const r = new THREE.Vector3(1, 0, 0).applyQuaternion(q), u = new THREE.Vector3(0, 1, 0).applyQuaternion(q), f = new THREE.Vector3(0, 0, -1).applyQuaternion(q);
  const tanX = Math.tan((camera.fov_y_deg * Math.PI) / 360) * camera.aspect, tanY = (tanX * HEIGHT) / WIDTH;
  const d = new Float32Array(WIDTH * HEIGHT);
  let rs = 12345;
  const rnd = () => { rs = (rs * 1103515245 + 12345) & 0x7fffffff; return rs / 0x7fffffff - 0.5; };
  for (let j = 0; j < HEIGHT; j++) {
    const ny = (1 - (2 * (j + 0.5)) / HEIGHT) * tanY;
    for (let i = 0; i < WIDTH; i++) {
      const nx = ((2 * (i + 0.5)) / WIDTH - 1) * tanX;
      const dy = f.y + nx * r.y + ny * u.y;
      let v = dy < -1e-3 ? (camera.pos[1] - GROUND_Y) / -dy : DEPTH_MAX;
      if (noise) v *= 1 + noise * rnd();
      if (!(v > 0) || v >= DEPTH_MAX * 0.999) v = DEPTH_MAX;
      d[j * WIDTH + i] = v;
    }
  }
  for (let j = 0; j < Math.min(skyRows || 0, HEIGHT); j++) d.fill(DEPTH_MAX, j * WIDTH, (j + 1) * WIDTH);
  return d;
}
const blankSem = (labelledRows) => {
  const s = new Uint8Array(WIDTH * HEIGHT);
  for (let j = 0; j < Math.min(labelledRows || 0, HEIGHT); j++) s.fill(4, j * WIDTH, (j + 1) * WIDTH);   // the renderer's own
  return s;
};
// the world point of a pixel, from the camera and the frame's depth along the view axis (the fill's own ray)
function worldAt(camera, i, j, d) {
  const q = new THREE.Quaternion(camera.quat[0], camera.quat[1], camera.quat[2], camera.quat[3]);
  const r = new THREE.Vector3(1, 0, 0).applyQuaternion(q), u = new THREE.Vector3(0, 1, 0).applyQuaternion(q), f = new THREE.Vector3(0, 0, -1).applyQuaternion(q);
  const tanX = Math.tan((camera.fov_y_deg * Math.PI) / 360) * camera.aspect, tanY = (tanX * HEIGHT) / WIDTH;
  const nx = ((2 * (i + 0.5)) / WIDTH - 1) * tanX, ny = (1 - (2 * (j + 0.5)) / HEIGHT) * tanY;
  return [camera.pos[0] + d * (f.x + nx * r.x + ny * u.x), camera.pos[1] + d * (f.y + nx * r.y + ny * u.y), camera.pos[2] + d * (f.z + nx * r.z + ny * u.z)];
}
const pct = (a, p) => { const v = a.slice().sort((x, y) => x - y); return v[Math.min(v.length - 1, Math.max(0, Math.round(p * (v.length - 1))))]; };
const ms1 = (v) => +v.toFixed(1);

// ---------------------------------------------------------------- the runs
const out = [];
let failed = false;
for (const V of VIEWS) {
  const camera = cameraAt(V.height, V.yaw, V.pitch);
  const depth = depthPlane(camera, V.skyRows, V.noise);
  const semRef = blankSem(V.labelledRows);
  const tRef = performance.now();
  const nRef = groundClassesRef(semRef, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST);
  const msRefCold = performance.now() - tRef;

  groundClassesCacheClear();
  const semNew = blankSem(V.labelledRows);
  const tCold = performance.now();
  const nCold = groundClasses(semNew, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST);
  const msCold = performance.now() - tCold;
  let diff = 0, onlyRef = 0, onlyNew = 0;
  const pairs = new Map(), spots = [];
  for (let k = 0; k < semRef.length; k++) if (semRef[k] !== semNew[k]) {
    diff++; if (semRef[k] && !semNew[k]) onlyRef++; else if (!semRef[k] && semNew[k]) onlyNew++;
    const pk = semRef[k] + '>' + semNew[k]; pairs.set(pk, (pairs.get(pk) || 0) + 1);
    if (spots.length < 4) spots.push([k % WIDTH, (k / WIDTH) | 0, semRef[k], semNew[k]]);
  }
  // where the differing pixels are, in the renderer's metres (x east, z south)
  const places = spots.map(([i, j, a, b]) => { const p = worldAt(camera, i, j, depth[j * WIDTH + i]); return `${a}>${b}@(${p[0].toFixed(2)},${p[2].toFixed(2)}) px(${i},${j})`; });
  if (diff) failed = true;

  const tRefs = [], tNews = [];
  for (let r = 0; r < V.reps; r++) {
    const sa = blankSem(V.labelledRows);
    let t0 = performance.now();
    groundClassesRef(sa, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST);
    tRefs.push(performance.now() - t0);
    const sb = blankSem(V.labelledRows);
    t0 = performance.now();
    groundClasses(sb, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST);
    tNews.push(performance.now() - t0);
  }
  // (the warm capture must equal the cold one, and the reference: the fill stays a function of the frame)
  const sWarm = blankSem(V.labelledRows);
  const nWarm = groundClasses(sWarm, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST);
  let warmDiff = 0;
  for (let k = 0; k < sWarm.length; k++) if (sWarm[k] !== semNew[k]) warmDiff++;
  if (warmDiff) failed = true;

  const row = {
    view: V.name, filled: nRef, filledNew: nCold, coldMs: ms1(msCold), refColdMs: ms1(msRefCold),
    refP50: ms1(pct(tRefs, 0.5)), refP95: ms1(pct(tRefs, 0.95)), newP50: ms1(pct(tNews, 0.5)), newP95: ms1(pct(tNews, 0.95)),
    diff, onlyRef, onlyNew, warmDiff, pairs: [...pairs].sort((a, b) => b[1] - a[1]).slice(0, 6), places,
    pixels: blankSem(V.labelledRows).reduce((a, b) => a + (b === 0 ? 1 : 0), 0),
  };
  out.push(row);
  console.log(`\n${V.name}`);
  console.log(`  filled ${nRef}/${nCold} (warm ${nWarm}); pixels unlabelled ${row.pixels}`);
  console.log(`  reference ${row.refColdMs} ms cold, ${row.refP50} / ${row.refP95} ms p50/p95 over ${V.reps}`);
  console.log(`  core      ${row.coldMs} ms cold, ${row.newP50} / ${row.newP95} ms p50/p95 over ${V.reps}`);
  console.log(`  differences ${diff}` + (diff ? ` (only reference ${onlyRef}, only core ${onlyNew}; ${JSON.stringify(row.pairs)})` : '')
    + (warmDiff ? `; warm-vs-cold ${warmDiff}` : ''));
  if (diff) console.log(`  at ${places.join(', ')}`);
}
if (opt('json')) await import('node:fs').then((fs) => fs.writeFileSync(opt('json'), JSON.stringify({ seed: SEED, reps: REPS, views: out }, null, 1)));
console.log(failed ? '\nFAIL: the core fill differs from the reference' : '\nOK: the core fill matches the reference on every view');
process.exit(failed ? 1 : 0);
