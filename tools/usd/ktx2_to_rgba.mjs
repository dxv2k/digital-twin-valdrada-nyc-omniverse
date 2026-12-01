#!/usr/bin/env node
// KTX2 / Basis image -> raw RGBA (level 0, one layer) for tools/usd/glb_to_usd.py.
//
// The fleet's GLBs embed UASTC KTX2 images (KHR_texture_basisu); Kit 106.5 cannot read KTX2 and no Python KTX2
// decoder is installed, so this helper transcodes one image with the Basis transcoder three.js already vendors
// (client/node_modules/three/examples/jsm/libs/basis, also under node_modules/three). It writes width*height*4 bytes
// of straight RGBA and prints {"width":W,"height":H,"layers":L} on stdout; the Python converter downscales and PNGs.
//
//   node tools/usd/ktx2_to_rgba.mjs --in <file.ktx2> --out <file.rgba> [--layer N]
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');
const require = createRequire(import.meta.url);

function basisDir() {
  const candidates = [];
  try {
    const pkg = require.resolve('three/package.json');
    candidates.push(path.join(path.dirname(pkg), 'examples', 'jsm', 'libs', 'basis'));
  } catch {}
  candidates.push(path.join(REPO, 'node_modules', 'three', 'examples', 'jsm', 'libs', 'basis'));
  candidates.push(path.join(REPO, 'client', 'node_modules', 'three', 'examples', 'jsm', 'libs', 'basis'));
  for (const d of candidates) if (fs.existsSync(path.join(d, 'basis_transcoder.js'))) return d;
  throw new Error('basis_transcoder.js not found; expected three in node_modules');
}

function loadBasis(dir) {
  // three ships the transcoder as a UMD file inside a "type": "module" package, so require() would treat it as ESM.
  // Evaluate its UMD body with a CommonJS-shaped scope instead.
  const src = fs.readFileSync(path.join(dir, 'basis_transcoder.js'), 'utf8');
  const mod = { exports: {} };
  const fn = new Function('module', 'exports', 'require', '__dirname', '__filename', src);
  fn(mod, mod.exports, require, dir, path.join(dir, 'basis_transcoder.js'));
  if (typeof mod.exports !== 'function') throw new Error('basis_transcoder.js did not export its factory');
  return mod.exports;
}

const args = process.argv.slice(2);
const opt = (name, dflt) => {
  const i = args.indexOf('--' + name);
  return i >= 0 && i + 1 < args.length ? args[i + 1] : dflt;
};
const input = opt('in');
const output = opt('out');
const layer = Number(opt('layer', '0'));
if (!input || !output) {
  console.error('usage: ktx2_to_rgba.mjs --in <image.ktx2> --out <out.rgba> [--layer N]');
  process.exit(2);
}

const dir = basisDir();
const BASIS = loadBasis(dir);
const Module = await BASIS({ locateFile: (f) => path.join(dir, f) });
Module.initializeBasis();
const fmt = Module.transcoder_texture_format.cTFRGBA32.value;   // embind enum: numeric value for transcodeImage

const file = new Module.KTX2File(new Uint8Array(fs.readFileSync(input)));
try {
  if (!file.isValid()) throw new Error('invalid or unsupported KTX2');
  const width = file.getWidth(), height = file.getHeight();
  const layers = file.getLayers() || 1;
  if (layer < 0 || layer >= layers) throw new Error(`layer ${layer} out of range (${layers})`);
  if (!file.startTranscoding()) throw new Error('startTranscoding failed');
  const size = file.getImageTranscodedSizeInBytes(0, layer, 0, fmt);
  const dst = new Uint8Array(size);
  if (!file.transcodeImage(dst, 0, layer, 0, fmt, 0, -1, -1)) throw new Error('transcodeImage failed');
  fs.writeFileSync(output, dst);
  process.stdout.write(JSON.stringify({ width, height, layers, bytes: size }) + '\n');
} finally {
  file.close?.();
  file.delete?.();
}
