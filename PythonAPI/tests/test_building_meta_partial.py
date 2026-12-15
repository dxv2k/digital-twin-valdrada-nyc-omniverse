"""The building sidecar on a checkout that has only what git carries: index.json (every tile of the city) and the 24 Harlem
block shards. No core is needed: the query runs directly against core/api/buildings.py on a temp folder, and the builder's
index stage is called on a temp folder.
"""
import importlib.util
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
DATA = os.path.join(REPO, "data/data/buildings_meta")
BLOCK = [f"{ix}_{iz}" for ix in range(0, 5) for iz in range(-8, -3) if f"{ix}_{iz}" != "0_-8"]

PROBE = r"""
import { createBuildingService } from %(core)s;
const svc = createBuildingService(%(dir)s, () => []);
const [N, seed] = [200, %(seed)d];
let s = seed; const rnd = () => (s = (s * 1664525 + 1013904223) %% 4294967296) / 4294967296;
const out = { errors: [], withMissing: 0, found: 0, queries: 0 };
for (let i = 0; i < N; i++) {
  const x = rnd() * 2560, y = 1536 + rnd() * 2560;          // inside the block's 5 x 5 tiles (ENU: y north = -z)
  for (const p of [{ contains: { x, y } }, { center: { x, y }, radius: 150 }, { center: { x, y }, radius: 40, limit: 3 }]) {
    out.queries++;
    try { const r = svc(p); out.found += r.count; if (r.missing.length) out.withMissing++; }
    catch (e) { out.errors.push(`${JSON.stringify(p)}: ${e.code}: ${e.message}`); }
  }
}
const probe = (p) => { try { svc(p); return 'ok'; } catch (e) { return e.code; } };
out.farTile = probe({ tile: '-3_7' });                         // named, not installed
out.farPlace = probe({ contains: { x: -1300, y: -3800 } });    // inside tile -3_7 (the Empire State's; not installed)
out.farId = probe({ id: '-3_7:35' });
out.capped = probe({ center: { x: 1000, y: 2500 }, radius: 60000 });
out.capMessage = (() => { try { svc({ center: { x: 1000, y: 2500 }, radius: 60000 }); } catch (e) { return e.message; } })();
out.bare = svc({ limit: 1 }).tiles;
console.log(JSON.stringify(out));
"""


def load(path):
    with open(path) as f:
        return json.load(f)


def block_folder(tmp):
    d = os.path.join(tmp, "buildings_meta")
    os.makedirs(d)
    shutil.copy(os.path.join(DATA, "index.json"), d)
    for t in BLOCK:
        shutil.copy(os.path.join(DATA, f"{t}.json"), d)
    return d


@unittest.skipUnless(os.path.isfile(os.path.join(DATA, "index.json")), "needs the tracked sidecar")
class BlockOnlyShardsTest(unittest.TestCase):
    def test_place_queries_inside_the_block_never_fail_on_an_uninstalled_neighbour(self):
        if REPO not in sys.path:
            sys.path.insert(0, REPO)
        from core.api.buildings import ApiError, create_building_service

        with tempfile.TemporaryDirectory() as tmp:
            d = block_folder(tmp)
            svc = create_building_service(d, lambda: [])
            s = 7
            def rnd():
                nonlocal s
                s = (s * 1664525 + 1013904223) % 4294967296
                return s / 4294967296

            errors = []
            with_missing = 0
            found = 0
            for _ in range(200):
                x = rnd() * 2560.0
                y = 1536.0 + rnd() * 2560.0
                for p in ({"contains": {"x": x, "y": y}}, {"center": {"x": x, "y": y}, "radius": 150}, {"center": {"x": x, "y": y}, "radius": 40, "limit": 3}):
                    try:
                        r = svc(p)
                        found += r["count"]
                        if r["missing"]:
                            with_missing += 1
                    except ApiError as e:
                        errors.append(f"{json.dumps(p)}: {e.code}: {e.message}")

            def probe(p):
                try:
                    svc(p)
                    return "ok"
                except ApiError as e:
                    return e.code

            far_tile = probe({"tile": "-3_7"})
            far_place = probe({"contains": {"x": -1300, "y": -3800}})
            far_id = probe({"id": "-3_7:35"})
            capped = probe({"center": {"x": 1000, "y": 2500}, "radius": 60000})
            try:
                svc({"center": {"x": 1000, "y": 2500}, "radius": 60000})
                cap_msg = ""
            except ApiError as e:
                cap_msg = e.message
            bare = svc({"limit": 1})["tiles"]

        self.assertEqual(errors, [], errors[:3])
        self.assertGreater(found, 1000)
        self.assertGreater(with_missing, 0)
        self.assertEqual((far_tile, far_place, far_id), ("no_building_metadata",) * 3)
        self.assertEqual(capped, "bad_request")
        self.assertIn("at most 64", cap_msg)
        self.assertEqual(bare, 0)


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_building_meta", os.path.join(REPO, "metadata/build_building_meta.py"))
    sys.path.insert(0, os.path.join(REPO, "metadata"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


try:
    BUILDER = _load_builder()
except ImportError:      # shapely / numpy are not installed
    BUILDER = None


@unittest.skipUnless(BUILDER and os.path.isfile(os.path.join(DATA, "index.json")), "needs shapely, numpy and the tracked sidecar")
class PartialRebuildTest(unittest.TestCase):
    def test_a_partial_rebuild_keeps_the_index_entries_and_classes_of_the_other_tiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = block_folder(tmp)
            before = load(os.path.join(out, "index.json"))
            self.assertGreater(len(before["tiles"]), 3000)           # the tracked index lists the whole city
            # the stats of two rebuilt tiles, as the join stage writes them (made here from the shards)
            idx = {k: i for i, k in enumerate(before["fields"])}
            cache = os.path.join(tmp, "cache")
            os.makedirs(os.path.join(cache, "stats"))
            rebuilt = BLOCK[:2]
            seen = set()
            for t in rebuilt:
                rows = load(os.path.join(out, f"{t}.json"))["rows"]
                cls = {}
                for r in rows:
                    cls[r[idx["bldgclass"]]] = cls.get(r[idx["bldgclass"]], 0) + 1
                seen |= set(cls)
                fp = sum(r[idx["match"]] == "footprint" for r in rows)
                stats = {"tile": t, "n": len(rows), "footprint": fp, "lot": sum(r[idx["match"]] == "lot" for r in rows),
                         "none": sum(r[idx["match"]] == "" for r in rows), "none_far": 0, "pluto_bbl": 0, "pluto_lot": 0,
                         "pluto_none": 0, "with_bin": 0, "with_bbl": 0, "with_class": 0, "named": 0, "with_holes": 0,
                         "bbox": [min(r[idx["bbox"]][0] for r in rows), min(r[idx["bbox"]][1] for r in rows),
                                  max(r[idx["bbox"]][2] for r in rows), max(r[idx["bbox"]][3] for r in rows)],
                         "boroughs": {"1": {"n": len(rows), "footprint": fp, "lot": 0}}, "classes": cls, "unmatched": [], "bytes": 1}
                with open(os.path.join(cache, "stats", f"{t}.json"), "w") as f:
                    json.dump(stats, f)
            a = SimpleNamespace(out=out, report=os.path.join(tmp, "report.json"))
            BUILDER.stage_index(a, "oti", BUILDER.FOOTPRINT_LAYERS["oti"], {"lastEditDate": "x"}, {"lastEditDate": "x"},
                                {"footprints": 1, "lots": 1, "versions": {"26v3": 1}}, cache)
            after = load(os.path.join(out, "index.json"))
        self.assertEqual(list(after["tiles"]), list(before["tiles"]))                 # every tile of the city, same order
        self.assertEqual(after["totals"], before["totals"])
        self.assertEqual({k: v for k, v in after["tiles"].items() if k not in rebuilt}, {k: v for k, v in before["tiles"].items() if k not in rebuilt})
        only_elsewhere = set(before["classes"]) - seen
        self.assertTrue(only_elsewhere)                                               # the other tiles have classes these two lack
        self.assertTrue(only_elsewhere <= set(after["classes"]))
        self.assertEqual(after["classes"], before["classes"])


if __name__ == "__main__":
    unittest.main()
