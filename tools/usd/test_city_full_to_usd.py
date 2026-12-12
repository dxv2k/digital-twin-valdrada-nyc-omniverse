#!/usr/bin/env python3
"""Host test for the whole-city exporter: 2 near tiles + 1 far tile into a temp folder (about a minute).

    cd /tmp && ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python /media/ubuntu_data/self-project/valdrada/tools/usd/test_city_full_to_usd.py -v

Needs the compiled tiles (client/public/tiles) and the 24-tile export (out/usd, read only: its heavy folders are
symlinked, the textures are copied). Skipped without usd-core or those inputs.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

try:
    from pxr import Sdf, Usd, UsdGeom
    import city_full_to_usd as cf
    HAVE = (REPO / "out/usd/textures").is_dir() and (REPO / "client/public/tiles/t_2_-6.bin").is_file()
except ImportError:
    HAVE = False

NEAR = ["2_-6", "2_-5"]
FAR = "0_-2"                      # the 2048 m far tile over both near tiles


def run(out, *args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cf.main(["--out", str(out), "--workers", "2", "--link-shared", "--shared-from", str(REPO / "out/usd"),
                        *args])
    return code, buf.getvalue()


def rows(out):
    p = Path(out) / "progress.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines()] if p.is_file() else []


@unittest.skipUnless(HAVE, "needs usd-core and the compiled tiles + out/usd")
class FullCityExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.out = Path(cls._td.name) / "usd_full"
        cls.code, cls.log = run(cls.out, "--only", *NEAR, "far_" + FAR)
        cls.first_rows = rows(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def test_run_succeeds_and_logs_every_tile(self):
        self.assertEqual(self.code, 0, self.log)
        got = {(r["kind"], r["key"]): r["status"] for r in self.first_rows}
        self.assertEqual(got, {("near", "2_-6"): "ok", ("near", "2_-5"): "ok", ("far", FAR): "ok"})

    def test_one_payload_per_tile_and_it_loads_everything(self):
        st = Usd.Stage.Open(str(self.out / "scene_full.usda"), Usd.Stage.LoadNone)
        root = st.GetRootLayer()
        for key in NEAR:
            path = f"/World/Tiles/{cf.prim_name(key)}"
            spec = root.GetPrimAtPath(path)
            self.assertEqual([p.assetPath for p in spec.payloadList.GetAddedOrExplicitItems()],
                             [f"./tiles/{key}.usda"])
            self.assertFalse(spec.nameChildren)                     # no sibling overs carrying trees/furniture
            self.assertFalse(st.GetPrimAtPath(path).IsLoaded())
        st.Load("/World/Tiles/T2_n6")
        tile = st.GetPrimAtPath("/World/Tiles/T2_n6")
        names = {c.GetName() for c in tile.GetChildren()}
        self.assertTrue({"Buildings", "Ground", "Trees", "Furniture"} <= names, names)
        self.assertFalse(st.GetPrimAtPath("/World/Tiles/T2_n5").IsLoaded())     # the other tile stays unloaded
        trees = tile.GetChild("Trees")
        self.assertTrue(any(c.IsA(UsdGeom.PointInstancer) for c in trees.GetChildren()))

    def test_labels_are_class_only(self):
        st = Usd.Stage.Open(str(self.out / "tiles" / "2_-6.usda"))
        attr = "semantic:Semantics:params:semanticData"
        labelled = [p for p in st.Traverse() if p.GetAttribute(attr) and p.GetAttribute(attr).HasAuthoredValue()]
        self.assertTrue(labelled)
        self.assertLess(len(labelled), 200)                         # one per class carrier, not per building
        self.assertFalse(any(p.IsA(UsdGeom.PointInstancer) for p in labelled))
        meta = json.loads((self.out / "meta" / "2_-6.json").read_text())
        self.assertEqual(meta["uids"]["total"], len(labelled))

    def test_far_tile_is_split_into_near_cells(self):
        far = json.loads((self.out / "meta" / f"far_{FAR}.json").read_text())
        self.assertEqual(far["farCut"], "none")
        self.assertIn("2_-6", far["cells"])
        self.assertIn("2_-5", far["cells"])
        self.assertEqual(sum(c["buildings"] for c in far["cells"].values()), far["buildings"])
        st = Usd.Stage.Open(str(self.out / "far" / f"{FAR}.usdc"))
        cells = [c.GetName() for c in st.GetPrimAtPath("/Far").GetChildren() if c.GetName() != "Looks"]
        self.assertEqual(sorted(cells), sorted("C" + k.replace("-", "n") for k in far["cells"]))
        self.assertIn("C2_n6", cells)
        # every building of cell 2_-6 stands in that 512 m cell (tile-local x 1024..1536, z 1024..1536 of tile 0_-2)
        cell = st.GetPrimAtPath("/Far/C2_n6")
        roofs = UsdGeom.Mesh(cell.GetChild("Roofs").GetChild("Roofs"))
        xs = [p[0] for p in roofs.GetPointsAttr().Get()]
        self.assertGreater(min(xs), 1024 - 60)
        self.assertLess(max(xs), 1536 + 60)

    def test_districts_deactivate_far_cells_under_their_own_tiles(self):
        doc = json.loads((self.out / "districts.json").read_text())
        names = [d for d in doc["districts"] if set(NEAR) <= set(d["tiles"])]
        self.assertEqual(len(names), 1)
        d = names[0]
        self.assertEqual(sorted(d["deactivatedFarCells"]),
                         sorted([f"/World/Far/F{FAR.replace('-', 'n')}/C2_n6",
                                 f"/World/Far/F{FAR.replace('-', 'n')}/C2_n5"]))
        st = Usd.Stage.Open(str(self.out / d["stage"]))           # every payload loaded
        self.assertFalse(st.GetPrimAtPath(d["deactivatedFarCells"][0]).IsActive())
        self.assertGreater(sum(1 for p in st.Traverse() if p.IsA(UsdGeom.Mesh)), 100)
        # the master keeps every far cell active and maps near tile -> far cell
        far_cells = json.loads((self.out / "far_cells.json").read_text())
        self.assertEqual(far_cells["cellToFarTile"]["2_-6"],
                         {"farTile": FAR, "prim": f"/World/Far/F{FAR.replace('-', 'n')}/C2_n6"})
        master = Usd.Stage.Open(str(self.out / "scene_full.usda"))
        self.assertTrue(master.GetPrimAtPath(far_cells["cellToFarTile"]["2_-6"]["prim"]).IsActive())
        self.assertGreaterEqual(doc["farTiles"]["converted"], 1)

    def test_every_crate_is_pinned_to_0_8_0(self):
        doc = json.loads((self.out / "districts.json").read_text())
        self.assertEqual(set(doc["usdcCrate"]["versions"]), {"0.8.0"})
        self.assertEqual(doc["usdcCrate"]["tooNew"], [])

    def test_resume_skips_finished_tiles_and_leaves_them_alone(self):
        before = {p: p.stat().st_mtime_ns for p in (self.out / "city").glob("*.usdc")}
        n = len(rows(self.out))
        code, _ = run(self.out, "--only", *NEAR, "far_" + FAR, "--no-stages")
        self.assertEqual(code, 0)
        new = rows(self.out)[n:]
        self.assertEqual({r["status"] for r in new}, {"skipped"})
        self.assertEqual(len(new), 3)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in (self.out / "city").glob("*.usdc")})

    def test_meta_only_clears_stale_identity(self):
        city = self.out / "city" / "2_-6.usdc"
        layer = Sdf.Layer.FindOrOpen(str(city))
        stage = Usd.Stage.Open(layer)
        b0 = stage.GetPrimAtPath("/Tile/Buildings/B0000")
        b0.CreateAttribute("valdrada:bin", Sdf.ValueTypeNames.String).Set("STALE")
        other = stage.GetPrimAtPath("/Tile/Buildings/B0001")
        other.CreateAttribute("valdrada:bbl", Sdf.ValueTypeNames.String).Set("STALE")
        layer.Save()
        del stage, b0, other, layer          # the exporter replaces the file: drop the in-memory copy
        with tempfile.TemporaryDirectory() as td:                   # a shard folder with ONE row for 2_-6, none for 2_-5
            fields = ["index", "name", "name_src", "bin", "bbl", "bldgclass", "landuse"]
            Path(td, "index.json").write_text(json.dumps({"fields": fields, "classes": {"B3": {"use": "residential"}}}))
            Path(td, "2_-6.json").write_text(json.dumps({"tile": "2_-6", "rows": [[0, "N", "", "1234567", "1000010001", "B3", "01"]]}))
            code, _ = run(self.out, "--meta-only", "--only", *NEAR, "--building-meta-dir", td, "--no-stages")
        self.assertEqual(code, 0)
        st = Usd.Stage.Open(str(city))
        got = st.GetPrimAtPath("/Tile/Buildings/B0000")
        self.assertEqual(got.GetAttribute("valdrada:bin").Get(), "1234567")
        self.assertEqual(got.GetAttribute("valdrada:use").Get(), "residential")
        self.assertFalse(st.GetPrimAtPath("/Tile/Buildings/B0001").HasAttribute("valdrada:bbl"))     # stale, no row
        st2 = Usd.Stage.Open(str(self.out / "city" / "2_-5.usdc"))                                   # no shard: cleared
        self.assertFalse(any(p.HasAttribute("valdrada:bin") for p in st2.GetPrimAtPath("/Tile/Buildings").GetChildren()))


if __name__ == "__main__":
    unittest.main()
