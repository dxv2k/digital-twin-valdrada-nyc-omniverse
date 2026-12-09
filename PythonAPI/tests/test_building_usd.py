"""A re-exported tile carries the building identity as valdrada:* attributes (tools/usd/tile_to_usd.py), read back with usd-core.
Skipped without usd-core or without an exported tile. Export one first, then point the test at it:

    cd /tmp && uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python <repo>/tools/usd/tile_to_usd.py --tile 1_-5 --out <repo>/out/spikes/building_metadata/usd
    VALDRADA_TEST_BUILDING_USD=<repo>/out/spikes/building_metadata/usd/1_-5.usda \
        uv run --no-config --no-project --with usd-core python -m unittest discover -s PythonAPI/tests -p test_building_usd.py
"""
import json
import os
import unittest

try:
    from pxr import Usd
except ImportError:  # pragma: no cover
    Usd = None

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
USD = os.environ.get("VALDRADA_TEST_BUILDING_USD", os.path.join(REPO, "out/spikes/building_metadata/usd/1_-5.usda"))
SIDECAR = os.path.join(REPO, "client/public/data/buildings_meta.json")


@unittest.skipUnless(Usd is not None and os.path.isfile(USD) and os.path.isfile(SIDECAR),
                     "needs usd-core, an exported tile (VALDRADA_TEST_BUILDING_USD) and the building sidecar")
class BuildingUsdAttributesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stage = Usd.Stage.Open(USD)
        with open(SIDECAR) as fh:
            doc = json.load(fh)
        f = {k: i for i, k in enumerate(doc["fields"])}
        cls.tile = os.path.splitext(os.path.basename(USD))[0]
        cls.meta = {int(r[f["index"]]): {"name": r[f["name"]], "bldgclass": r[f["bldgclass"]], "bin": r[f["bin"]],
                                         "bbl": r[f["bbl"]], "use": (doc["classes"].get(r[f["bldgclass"]]) or {}).get("use", "")}
                    for r in doc["rows"] if r[f["tile"]] == cls.tile}
        cls.prims = [p for p in cls.stage.Traverse() if p.GetAttribute("buildingId") and p.GetAttribute("buildingId").IsValid()]

    def attrs(self, prim):
        return {k: (prim.GetAttribute(f"valdrada:{k}").Get() if prim.HasAttribute(f"valdrada:{k}") else None)
                for k in ("name", "bldgclass", "use", "bin", "bbl")}

    def test_every_building_prim_has_the_five_attributes_from_the_sidecar(self):
        self.assertGreater(len(self.prims), 50)
        for p in self.prims:
            idx = p.GetAttribute("buildingId").Get()
            got, want = self.attrs(p), self.meta[idx]
            self.assertTrue(all(v is not None for v in got.values()), f"{p.GetPath()}: {got}")
            for k in ("name", "bldgclass", "use", "bin", "bbl"):
                self.assertEqual(got[k], want[k] or "", f"{p.GetPath()} valdrada:{k}")

    def test_mount_sinai_morningside(self):
        if self.tile != "1_-5":
            self.skipTest("tile 1_-5 only")
        p = self.stage.GetPrimAtPath("/Tile/Buildings/B0039")
        self.assertTrue(p.IsValid())
        a = self.attrs(p)
        self.assertEqual((a["bldgclass"], a["use"], a["bbl"]), ("I1", "hospital", "1018660001"))
        self.assertTrue(a["bin"].isdigit())
        # the attribute names are the documented ones and typed as strings
        for k in ("name", "bldgclass", "use", "bin", "bbl"):
            self.assertEqual(str(p.GetAttribute(f"valdrada:{k}").GetTypeName()), "string")


if __name__ == "__main__":
    unittest.main()
