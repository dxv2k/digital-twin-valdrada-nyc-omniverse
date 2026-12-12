"""A re-exported tile carries the building identity as valdrada:* attributes (tools/usd/tile_to_usd.py), read back with usd-core.
Skipped without usd-core or without an exported tile. Export one first, then point the test at it:

    cd /tmp && uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python <repo>/tools/usd/tile_to_usd.py --tile 1_-5 --out <repo>/out/spikes/building_metadata/usd
    VALDRADA_TEST_BUILDING_USD=<repo>/out/spikes/building_metadata/usd/1_-5.usda \
        uv run --no-config --no-project --with usd-core python -m unittest discover -s PythonAPI/tests -p test_building_usd.py

Where the identity sits: on each building's wall mesh (or its storefront `_Store` mesh when it has no wall), /Tile/Buildings/B<index>,
as `custom string valdrada:name | bldgclass | use | bin | bbl` (the ~20 older geometry attributes there, buildingId,
floors, style, ..., keep their un-namespaced names: label_semantics.py and the Omniverse client read them). The roofs are
merged into one mesh per membrane per tile (Roof_<membrane>), so a roof hit cannot name a prim: each roof mesh carries the
uniform per-face primvar `primvars:valdrada:buildingId` (int), and that index is the building's wall prim.
"""
import json
import os
import unittest

try:
    from pxr import Usd, UsdGeom
except ImportError:  # pragma: no cover
    Usd = None

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
USD = os.environ.get("VALDRADA_TEST_BUILDING_USD", os.path.join(REPO, "out/spikes/building_metadata/usd/1_-5.usda"))
SIDECAR = os.path.join(REPO, "client/public/data/buildings_meta")
KEYS = ("name", "bldgclass", "use", "bin", "bbl")
# the plain-words use of a few PLUTO classes, written out here rather than read from the sidecar's own table
USE_OF = {"I1": "hospital", "M1": "church, synagogue or chapel", "H8": "dormitory", "Y2": "police station", "W1": "public school",
          "D1": "elevator apartment building", "C7": "walk-up apartment building"}


@unittest.skipUnless(Usd is not None and os.path.isfile(USD) and os.path.isdir(SIDECAR),
                     "needs usd-core, an exported tile (VALDRADA_TEST_BUILDING_USD) and the building sidecar")
class BuildingUsdAttributesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stage = Usd.Stage.Open(USD)
        cls.tile = os.path.splitext(os.path.basename(USD))[0]
        with open(os.path.join(SIDECAR, "index.json")) as fh:
            f = {k: i for i, k in enumerate(json.load(fh)["fields"])}
        with open(os.path.join(SIDECAR, f"{cls.tile}.json")) as fh:
            cls.meta = {int(r[f["index"]]): {k: r[f[k]] for k in ("name", "bldgclass", "bin", "bbl")}
                        for r in json.load(fh)["rows"]}
        cls.prims = [p for p in cls.stage.Traverse() if p.GetAttribute("buildingId").IsValid()]

    def attrs(self, prim):
        return {k: (prim.GetAttribute(f"valdrada:{k}").Get() if prim.HasAttribute(f"valdrada:{k}") else None) for k in KEYS}

    def test_every_building_prim_has_the_five_string_attributes(self):
        self.assertGreater(len(self.prims), 50)
        for p in self.prims:
            idx = p.GetAttribute("buildingId").Get()
            got, want = self.attrs(p), self.meta[idx]
            self.assertTrue(all(v is not None for v in got.values()), f"{p.GetPath()}: {got}")
            for k in ("name", "bldgclass", "bin", "bbl"):
                self.assertEqual(got[k], want[k] or "", f"{p.GetPath()} valdrada:{k}")
            for k in KEYS:
                self.assertEqual(str(p.GetAttribute(f"valdrada:{k}").GetTypeName()), "string")
            if got["bldgclass"] in USE_OF:                       # the use is the class's plain words
                self.assertEqual(got["use"], USE_OF[got["bldgclass"]], str(p.GetPath()))
            self.assertTrue(got["use"] or not got["bldgclass"])

    def test_mount_sinai_morningside(self):
        if self.tile != "1_-5":
            self.skipTest("tile 1_-5 only")
        p = self.stage.GetPrimAtPath("/Tile/Buildings/B0039")
        self.assertTrue(p.IsValid())
        a = self.attrs(p)
        self.assertEqual((a["bldgclass"], a["use"], a["bbl"]), ("I1", "hospital", "1018660001"))
        self.assertTrue(a["bin"].isdigit())

    def test_a_roof_face_resolves_to_its_building(self):
        roofs = [p for p in self.stage.Traverse() if p.GetName().startswith("Roof_") and p.IsA(UsdGeom.Mesh)]
        self.assertTrue(roofs)
        seen = set()
        for r in roofs:
            pv = UsdGeom.PrimvarsAPI(r).GetPrimvar("valdrada:buildingId")
            self.assertTrue(pv.IsDefined(), f"{r.GetPath()} has no per-face building id")
            ids = list(pv.Get())
            self.assertEqual(len(ids), len(UsdGeom.Mesh(r).GetFaceVertexCountsAttr().Get()))      # one per face
            self.assertEqual(pv.GetInterpolation(), "uniform")
            seen.update(ids)
        for i in seen:
            wall = self.stage.GetPrimAtPath(f"/Tile/Buildings/B{i:04d}")
            self.assertTrue(wall.IsValid(), f"roof face of building {i} has no building prim")
            self.assertEqual(wall.GetAttribute("buildingId").Get(), i)
            self.assertTrue(wall.HasAttribute("valdrada:bbl"))
        self.assertGreater(len(seen), 50)


if __name__ == "__main__":
    unittest.main()
