"""Live test against a running core: the building metadata query (map.get_buildings, World.get_buildings & co).
Skipped unless VALDRADA_TEST_PORT names the port of a running server (VALDRADA_TEST_HOST, default 127.0.0.1). The
headless core is enough (no renderer, no tiles streamed): the answer is the sidecar client/public/data/buildings_meta.json.

    VALDRADA_TEST_PORT=2380 python -m unittest discover -s PythonAPI/tests -p 'test_buildings.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import valdrada  # noqa: E402
from valdrada import Building, BuildingList, Location, ValdradaError  # noqa: E402

PORT = os.environ.get("VALDRADA_TEST_PORT", os.environ.get("BOUNDLESS_TEST_PORT"))
MOUNT_SINAI = "1_-5:39"          # Mount Sinai Morningside (St. Luke's), tile 1_-5, prim /Tile/Buildings/B0039


@unittest.skipUnless(PORT, "set VALDRADA_TEST_PORT to the port of a running server")
class BuildingMetadataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = valdrada.Client(os.environ.get("VALDRADA_TEST_HOST", os.environ.get("BOUNDLESS_TEST_HOST", "127.0.0.1")),
                                     int(PORT), timeout=30.0)
        cls.world = cls.client.get_world()
        cls.all = cls.world.get_buildings()

    def test_hospital_use_finds_mount_sinai_morningside(self):
        hits = self.world.get_buildings(use="hospital")
        self.assertIsInstance(hits, BuildingList)
        b = hits.find(MOUNT_SINAI)
        self.assertIsNotNone(b, f"B0039 is not among the hospitals: {hits}")
        self.assertIsInstance(b, Building)
        self.assertEqual((b.tile, b.index), ("1_-5", 39))
        self.assertEqual(b.bldgclass, "I1")
        self.assertEqual(b.use, "hospital")
        self.assertEqual(b.landuse, "08")
        self.assertIn("AMSTERDAM", b.address)
        self.assertEqual(b.bbl, "1018660001")
        self.assertTrue(b.bin and b.bin.isdigit())
        self.assertEqual(b.floors, 13)
        self.assertAlmostEqual(b.height, 58.07, delta=0.1)
        self.assertEqual(b.year, 1954)
        self.assertAlmostEqual(b.area, 4558.3, delta=5.0)
        self.assertEqual(b.match, "footprint")
        # every hit is a hospital by class or use; the free-text filter and the bldgclass filter agree
        for h in hits:
            self.assertIn("hospital", (h.use or "") + (h.landuse_label or ""))
        self.assertIn(MOUNT_SINAI, [x.id for x in self.world.get_buildings("hospital")])
        self.assertIn(MOUNT_SINAI, [x.id for x in self.world.get_buildings(bldgclass="I1")])
        self.assertIn(MOUNT_SINAI, [x.id for x in self.world.get_buildings(bldgclass=["Y", "I"])])
        self.assertIsNone(hits.find("0_0:0"))

    def test_location_is_the_enu_position(self):
        b = self.world.get_building(MOUNT_SINAI)
        self.assertEqual(b.id, MOUNT_SINAI)
        g = self.world.get_map().transform_to_geolocation(b.location)
        self.assertAlmostEqual(g.latitude, 40.8050, delta=0.002)      # 1091 Amsterdam Ave at W 114th St
        self.assertAlmostEqual(g.longitude, -73.9604, delta=0.002)
        self.assertAlmostEqual(b.location.z, b.base_height, places=3)
        bb = b.bounding_box
        self.assertAlmostEqual(bb.extent.z, b.height / 2, places=2)
        self.assertLessEqual(abs(bb.location.x - b.location.x), bb.extent.x)
        self.assertLessEqual(abs(bb.location.y - b.location.y), bb.extent.y)
        self.assertIsNone(self.world.get_building("9_9:9"))

    def test_counts_by_use_class_are_plausible(self):
        n = len(self.all)
        self.assertEqual(n, 5845)                                       # every compiled building of the 24-tile block
        with_class = sum(1 for b in self.all if b.bldgclass)
        self.assertGreaterEqual(with_class / n, 0.99)                   # PLUTO class for 99.6 % (REPORT.md 2.2)
        self.assertEqual(len({b.id for b in self.all}), n)
        self.assertGreaterEqual(sum(1 for b in self.all if b.match == "footprint") / n, 0.96)
        cls = self.all.count_by("bldgclass")
        # REPORT.md 2.2 footprint counts for the block: Y1 4, Y2 6, I1 7, I5 11, W1 34, W5 15, W6 79, M1 132, P7 2, P8 5,
        # H8 24, Z3 4 (compiled buildings differ by a few: the compiler merges and drops some footprints)
        for code, lo, hi in (("Y1", 3, 6), ("Y2", 5, 8), ("I1", 6, 9), ("I5", 9, 13), ("W1", 28, 38), ("W5", 12, 17),
                             ("W6", 70, 90), ("M1", 120, 140), ("P7", 1, 3), ("P8", 3, 7), ("H8", 20, 28), ("Z3", 3, 6)):
            self.assertTrue(lo <= cls.get(code, 0) <= hi, f"{code}: {cls.get(code, 0)} not in [{lo}, {hi}]")
        use = self.all.count_by("use")
        self.assertEqual(use["police station"], cls["Y2"])
        self.assertEqual(use["fire station"], cls["Y1"])
        self.assertEqual(use["hospital"], cls["I1"])
        # the block is mostly walk-ups and tenements
        self.assertGreater(use["walk-up apartment building"], 1500)
        named = [b for b in self.all if b.name]
        self.assertTrue(60 <= len(named) <= 140, len(named))            # 84 footprint names + the landmark registry
        self.assertEqual(self.world.get_buildings(use="police station", limit=3).__len__(), 3)

    def test_name_filter_and_identity(self):
        hits = self.world.get_buildings(name="plimpton")
        self.assertEqual(len(hits), 1)
        b = hits[0]
        self.assertEqual((b.name, b.name_source, b.bldgclass, b.use), ("Plimpton Hall", "footprint", "H8", "dormitory"))
        self.assertEqual((b.bin, b.bbl), ("1059521", "1019630030"))
        self.assertEqual(b.year, 1968)
        self.assertIn("1235 AMSTERDAM", b.address)
        # a glob, an address and a landmark-registry name
        self.assertTrue(self.world.get_buildings(name="plimp*hall"))
        self.assertTrue(self.world.get_buildings(address="1235 amsterdam"))
        self.assertTrue(any(x.name_source == "landmark" for x in self.world.get_buildings(name="apollo")
                            + self.world.get_buildings(name="theresa")))
        self.assertEqual(self.world.get_buildings(name="no such building anywhere"), [])
        # BIN / BBL / tile round trip through the raw request
        r = self.client._transport.call("map.get_buildings", {"bin": b.bin})
        self.assertEqual([x["id"] for x in r["buildings"]], [b.id])
        self.assertTrue(all(x.tile == "2_-6" for x in self.world.get_buildings(tile="2_-6")))

    def test_near_radius_and_contains(self):
        b = self.world.get_building(MOUNT_SINAI)
        near = self.world.get_buildings(near=b.location, radius=60.0)
        self.assertEqual(near[0].id, MOUNT_SINAI)
        self.assertEqual(near[0].distance, 0)
        self.assertGreater(len(near), 3)
        d = [x.distance for x in near]
        self.assertEqual(d, sorted(d))
        self.assertTrue(all(0 <= x <= 60.0 for x in d))
        far = self.world.get_buildings(near=b.location, radius=300.0)
        self.assertGreater(len(far), len(near))
        # the radius and the use compose (a use is a substring: 'hospital' also takes 'hospital staff housing')
        only = self.world.get_buildings(use="hospital", near=b.location, radius=300.0)
        self.assertIn(MOUNT_SINAI, [x.id for x in only])
        self.assertTrue(all("hospital" in x.use for x in only))
        self.assertTrue(all(x.distance <= 300.0 for x in only))
        # the building under a point: its centroid, and nothing over the Hudson
        self.assertEqual(self.world.get_building_at(b.location).id, MOUNT_SINAI)
        self.assertIsNone(self.world.get_building_at(Location(-200.0, 2000.0, 0.0)))
        # footprint=True: the closed outer ring, in the same frame
        fp = self.world.get_buildings(tile="1_-5", limit=1, footprint=True)[0].footprint
        self.assertGreaterEqual(len(fp), 3)
        self.assertTrue(all(isinstance(p, Location) for p in fp))

    def test_bad_requests(self):
        with self.assertRaises(ValueError):
            self.world.get_buildings(radius=10.0)                      # radius needs near
        with self.assertRaises(ValdradaError) as e:
            self.client._transport.call("map.get_buildings", {"radius": 10.0})
        self.assertEqual(e.exception.code, "bad_request")
        with self.assertRaises(ValdradaError) as e:
            self.client._transport.call("map.get_buildings", {"limit": 0})
        self.assertEqual(e.exception.code, "bad_request")

    def test_list_helpers(self):
        both = self.all.filter("church")
        self.assertTrue(both and all("church" in " ".join(filter(None, (b.use, b.class_description, b.name, b.address))).lower() for b in both))
        self.assertIsNotNone(self.all.find(MOUNT_SINAI))


if __name__ == "__main__":
    unittest.main()
