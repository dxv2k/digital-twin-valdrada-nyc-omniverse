"""Live test against a running core: the building metadata query (map.get_buildings, World.get_buildings & co).
Skipped unless VALDRADA_TEST_PORT names the port of a running server (VALDRADA_TEST_HOST, default 127.0.0.1). The
headless core is enough (no renderer): the answer is the per-tile sidecar client/public/data/buildings_meta/, whose shards the core reads
when a query reaches a tile. The block expectations name the 24 block tiles (`tile=BLOCK`): a query that names no tile or place
searches only the tiles the core has loaded.

    VALDRADA_TEST_PORT=2380 python -m unittest discover -s PythonAPI/tests -p 'test_buildings.py'

The expectations come from outside the pipeline that built the sidecar: an OpenStreetMap outline, the landmark registry's
coordinates, and the geometry of the answers themselves (shoelace areas and centroids, point-in-polygon, computed here).
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import spatialtwin  # noqa: E402
from spatialtwin import Building, BuildingList, Location, SpatialTwinError  # noqa: E402
from spatialtwin.world import _wildcard_match  # noqa: E402

PORT = os.environ.get("VALDRADA_TEST_PORT", os.environ.get("BOUNDLESS_TEST_PORT"))
# the 24-tile Harlem block the expectations below are about: 5 x 5 tiles round W 120th St & Amsterdam Ave, less the uncompiled 0_-8
BLOCK = [f"{ix}_{iz}" for ix in range(0, 5) for iz in range(-8, -3) if f"{ix}_{iz}" != "0_-8"]
MOUNT_SINAI = "1_-5:39"          # Mount Sinai Morningside (St. Luke's), tile 1_-5, prim /Tile/Buildings/B0039

# The outline of Mount Sinai Morningside, 1111 Amsterdam Ave: OpenStreetMap way 562510587 (lon, lat), (c) OpenStreetMap
# contributors, ODbL, read 2026-12-10. An independent witness of where the hospital stands.
OSM_MOUNT_SINAI = [(-73.9622594, 40.8049013), (-73.9612179, 40.8044538), (-73.960858, 40.8049416), (-73.9609468, 40.8049801),
                   (-73.9608452, 40.805122), (-73.9607937, 40.8051929), (-73.9607743, 40.8052197), (-73.9607488, 40.8052548),
                   (-73.9606965, 40.8053269), (-73.9606895, 40.8053365), (-73.9606739, 40.8053584), (-73.9609935, 40.8054927),
                   (-73.9608055, 40.8057502), (-73.9614427, 40.8060168)]
# Registry coordinates of two Columbia buildings (client/src/shared/landmarkSpec.js: lat, lon, name): placed by hand there,
# not by the join under test
LANDMARK_POINTS = [(40.80800, -73.96188, "Low Memorial Library"), (40.80642, -73.96319, "Butler Library")]


def inside(ring, x, y):
    """Even-odd point in polygon; ring is a list of Location (or any .x/.y)."""
    odd = False
    for i in range(len(ring)):
        a, b = ring[i - 1], ring[i]
        if (a.y > y) != (b.y > y) and x < (b.x - a.x) * (y - a.y) / (b.y - a.y) + a.x:
            odd = not odd
    return odd


def shoelace(ring):
    """(signed area, centroid x, centroid y) of a ring."""
    a = cx = cy = 0.0
    for i in range(len(ring)):
        p, q = ring[i - 1], ring[i]
        c = p.x * q.y - q.x * p.y
        a += c
        cx += (p.x + q.x) * c
        cy += (p.y + q.y) * c
    return a / 2, cx / (6 * a / 2) if a else 0.0, cy / (6 * a / 2) if a else 0.0


@unittest.skipUnless(PORT, "set VALDRADA_TEST_PORT to the port of a running server")
class BuildingMetadataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = spatialtwin.Client(os.environ.get("VALDRADA_TEST_HOST", os.environ.get("BOUNDLESS_TEST_HOST", "127.0.0.1")),
                                     int(PORT), timeout=30.0)
        cls.world = cls.client.get_world()
        cls.all = cls.world.get_buildings(tile=BLOCK)
        cls.full = cls.world.get_buildings(tile=BLOCK, footprint=True)

    def raw(self, **params):
        """map.get_buildings, as asked: name `tile=BLOCK` for the block, or a place."""
        return self.client._transport.call("map.get_buildings", params)

    def block(self, *args, **params):
        """World.get_buildings on the block's tiles unless the call names its own."""
        return self.world.get_buildings(*args, **{"tile": BLOCK, **params})

    # ------------------------------------------------------------------ identity
    def test_hospital_use_finds_mount_sinai_morningside(self):
        hits = self.block(use="hospital")
        self.assertIsInstance(hits, BuildingList)
        b = hits.find(MOUNT_SINAI)
        self.assertIsNotNone(b, f"B0039 is not among the hospitals: {hits}")
        self.assertIsInstance(b, Building)
        self.assertEqual((b.tile, b.index), ("1_-5", 39))
        self.assertEqual((b.bldgclass, b.use, b.landuse), ("I1", "hospital", "08"))
        self.assertIn("AMSTERDAM", b.address)
        self.assertEqual(b.bbl, "1018660001")
        self.assertTrue(b.bin and b.bin.isdigit())
        self.assertEqual((b.floors, b.year), (13, 1954))
        self.assertAlmostEqual(b.height, 58.07, delta=0.1)
        self.assertEqual((b.match, b.pluto_join), ("footprint", "bbl"))
        # `use` takes the use label only: the land-use name is the `landuse` filter's
        self.assertIn(MOUNT_SINAI, [x.id for x in self.block(landuse="public facilities")])
        self.assertEqual(self.block(use="public facilities"), [])
        self.assertIn(MOUNT_SINAI, [x.id for x in self.block(landuse="08")])
        self.assertIn(MOUNT_SINAI, [x.id for x in self.block(landuse="8")])
        self.assertIn(MOUNT_SINAI, [x.id for x in self.block("hospital")])
        self.assertIn(MOUNT_SINAI, [x.id for x in self.block(bldgclass=["Y", "I"])])
        self.assertNotIn(MOUNT_SINAI, [x.id for x in self.block(bldgclass="I5")])
        self.assertIsNone(hits.find("0_0:0"))

    def test_the_hospital_stands_where_openstreetmap_puts_it(self):
        """The frame, against an independent witness: B0039's outline lies inside OSM's Mount Sinai Morningside outline."""
        m = self.world.get_map()
        osm = [m.geolocation_to_location(lat, lon) for lon, lat in OSM_MOUNT_SINAI]
        b = self.block(use="hospital", footprint=True).find(MOUNT_SINAI)
        n = sum(inside(osm, p.x, p.y) for p in b.footprint)
        self.assertGreaterEqual(n / len(b.footprint), 0.9, f"{n} of {len(b.footprint)} vertices inside the OSM outline")
        self.assertTrue(inside(osm, b.location.x, b.location.y))
        # the hospitals elsewhere in the block (4_-5) are not in that outline
        far = [x for x in self.block(use="hospital", footprint=True) if x.tile == "4_-5"]
        self.assertTrue(far)
        for x in far:
            self.assertEqual(sum(inside(osm, p.x, p.y) for p in x.footprint), 0)

    def test_registry_landmark_points_resolve_to_their_buildings(self):
        m = self.world.get_map()
        for lat, lon, name in LANDMARK_POINTS:
            b = self.world.get_building_at(m.geolocation_to_location(lat, lon))
            self.assertIsNotNone(b, name)
            self.assertEqual(b.name, name)

    def test_counts_by_use_class_are_plausible(self):
        n = len(self.all)
        self.assertEqual(n, 5845)                                       # every compiled building of the 24-tile block
        self.assertEqual(len({b.id for b in self.all}), n)
        self.assertGreaterEqual(sum(1 for b in self.all if b.bldgclass) / n, 0.99)
        self.assertGreaterEqual(sum(1 for b in self.all if b.match == "footprint") / n, 0.96)
        cls = self.all.count_by("bldgclass")
        # the raw footprint counts of the block, measured on the city's own layers by REPORT.md section 2.2 (a different
        # path from the compiled-tile join): Y1 4, Y2 6, I1 7, I5 11, W1 34, W5 15, W6 79, M1 132, P7 2, P8 5, H8 24, Z3 4.
        # The compiled city merges and drops a few footprints, hence the ranges.
        for code, lo, hi in (("Y1", 3, 6), ("Y2", 5, 8), ("I1", 6, 9), ("I5", 9, 13), ("W1", 28, 38), ("W5", 12, 17),
                             ("W6", 70, 90), ("M1", 120, 140), ("P7", 1, 3), ("P8", 3, 7), ("H8", 20, 28), ("Z3", 3, 6)):
            self.assertTrue(lo <= cls.get(code, 0) <= hi, f"{code}: {cls.get(code, 0)} not in [{lo}, {hi}]")
        self.assertGreater(self.all.count_by("use")["walk-up apartment building"], 1500)   # a Harlem block of walk-ups
        self.assertTrue(60 <= sum(1 for b in self.all if b.name) <= 140)                    # 84 footprint names + landmarks
        self.assertEqual(len(self.block(use="police station", limit=3)), 3)

    def test_server_filters_agree_with_the_client_side_filter(self):
        """Two implementations of the same semantics: the core's query and BuildingList.filter over the full list."""
        for pat in ("church", "hospital", "plimp*", "*university", "1235 amsterdam", "i?", "m1", "w?", "*nothing at all*"):
            want = sorted(b.id for b in self.all.filter(pat))
            got = sorted(b.id for b in self.block(pat))
            self.assertEqual(got, want, pat)

    def test_name_filter_and_identity(self):
        hits = self.block(name="plimpton")
        self.assertEqual(len(hits), 1)
        b = hits[0]
        self.assertEqual((b.name, b.name_source, b.bldgclass, b.use), ("Plimpton Hall", "footprint", "H8", "dormitory"))
        self.assertEqual((b.bin, b.bbl, b.year), ("1059521", "1019630030", 1968))
        self.assertIn("1235 AMSTERDAM", b.address)
        self.assertTrue(self.block(name="plimp*hall"))
        self.assertTrue(self.block(address="1235 amsterdam"))
        self.assertTrue(any(x.name_source == "landmark" for x in self.block(name="apollo")
                            + self.block(name="theresa")))
        self.assertEqual(self.block(name="no such building anywhere"), [])
        self.assertEqual([x["id"] for x in self.raw(bin=b.bin, tile=BLOCK)["buildings"]], [b.id])
        self.assertEqual([x["id"] for x in self.raw(bin=int(b.bin), tile=BLOCK)["buildings"]], [b.id])
        self.assertTrue(all(x.tile == "2_-6" for x in self.block(tile="2_-6")))

    # ------------------------------------------------------------------ geometry
    def test_location_area_and_box_agree_with_the_footprint(self):
        """The row's centroid, area and box against the outline's own geometry (shoelace, computed here), the frame
        of footprint and location being one: every building, outer ring minus its courtyards."""
        checked = 0
        for b in self.full:
            a_out, cx, cy = shoelace(b.footprint)
            a = abs(a_out) - sum(abs(shoelace(h)[0]) for h in b.holes)
            self.assertAlmostEqual(a, b.area, delta=max(0.6, 0.002 * b.area), msg=b.id)
            xs, ys = [p.x for p in b.footprint], [p.y for p in b.footprint]
            bb = b.bounding_box
            self.assertAlmostEqual(bb.location.x, (min(xs) + max(xs)) / 2, delta=0.01, msg=b.id)
            self.assertAlmostEqual(bb.location.y, (min(ys) + max(ys)) / 2, delta=0.01, msg=b.id)
            self.assertAlmostEqual(bb.extent.x, (max(xs) - min(xs)) / 2, delta=0.01, msg=b.id)
            self.assertAlmostEqual(bb.extent.y, (max(ys) - min(ys)) / 2, delta=0.01, msg=b.id)
            if not b.holes and inside(b.footprint, cx, cy):          # a centroid that is in the building is the location
                self.assertAlmostEqual(b.location.x, cx, delta=0.05, msg=b.id)
                self.assertAlmostEqual(b.location.y, cy, delta=0.05, msg=b.id)
                checked += 1
            self.assertEqual((b.transform.location.x, b.transform.location.y), (b.location.x, b.location.y))
            self.assertEqual(b.transform.rotation.yaw, 0.0)
        self.assertGreater(checked, 4000)

    def test_courtyards_are_not_inside_their_building(self):
        withholes = [b for b in self.full if b.holes]
        self.assertGreater(len(withholes), 100)
        probed = unowned = 0
        for b in withholes:
            for h in b.holes:
                a, cx, cy = shoelace(h)
                if not inside(h, cx, cy):
                    continue
                probed += 1
                got = self.world.get_building_at(Location(cx, cy, 0.0))
                self.assertTrue(got is None or got.id != b.id, f"{b.id}: its courtyard point ({cx:.1f}, {cy:.1f}) is inside it")
                unowned += got is None
                # the courtyard is that far from the wall, not inside it: no radius-0 hit, and a distance above 0
                near = self.world.get_buildings(near=Location(cx, cy, 0.0), radius=0.0)
                self.assertNotIn(b.id, [x.id for x in near])
        self.assertGreater(probed, 100)
        self.assertGreater(unowned / probed, 0.8)               # an enclosed courtyard belongs to no compiled building
        # the one the review named: 0_-4:255 holds a 67 m2 court
        b = next(x for x in withholes if x.id == "0_-4:255")
        a, cx, cy = shoelace(b.holes[0])
        self.assertAlmostEqual(abs(a), 67, delta=3)
        self.assertNotEqual(getattr(self.world.get_building_at(Location(cx, cy, 0.0)), "id", None), "0_-4:255")
        near = self.world.get_buildings(near=Location(cx, cy, 0.0), radius=60.0)
        self.assertGreater(dict((x.id, x.distance) for x in near)["0_-4:255"], 0)

    def test_overlapping_footprints_resolve_to_the_smaller(self):
        """0_-5:50 (369 m2) stands inside 0_-5:181 (2045 m2): a point of the small one is in both; the smaller wins."""
        small = next(b for b in self.full if b.id == "0_-5:50")
        big = next(b for b in self.full if b.id == "0_-5:181")
        a_small, a_big = abs(shoelace(small.footprint)[0]), abs(shoelace(big.footprint)[0])
        self.assertLess(a_small, a_big)
        p = small.location
        self.assertTrue(inside(small.footprint, p.x, p.y) and inside(big.footprint, p.x, p.y))
        both = self.raw(contains={"x": p.x, "y": p.y})["buildings"]
        self.assertEqual([x["id"] for x in both], ["0_-5:50", "0_-5:181"])         # distance 0 for both, smallest area first
        self.assertEqual(self.world.get_building_at(p).id, "0_-5:50")
        self.assertEqual([x.id for x in self.world.get_buildings(near=p, radius=0.0)][:2], ["0_-5:50", "0_-5:181"])

    def test_near_radius_and_contains(self):
        b = self.world.get_building(MOUNT_SINAI)
        near = self.world.get_buildings(near=b.location, radius=60.0)
        self.assertEqual(near[0].id, MOUNT_SINAI)
        self.assertEqual(near[0].distance, 0)
        d = [x.distance for x in near]
        self.assertEqual(d, sorted(d))
        self.assertTrue(all(0 <= x <= 60.0 for x in d))
        # an independent radius: the same set from the full outlines (distance to the nearest outline vertex or edge is
        # <= the distance to a vertex, so every building with a vertex within 60 m must be in the answer)
        for x in self.full:
            if any(p.distance_2d(b.location) <= 60.0 for p in x.footprint):
                self.assertIn(x.id, [n.id for n in near])
        self.assertGreater(len(self.world.get_buildings(near=b.location, radius=300.0)), len(near))
        only = self.world.get_buildings(use="hospital", near=b.location, radius=300.0)
        self.assertIn(MOUNT_SINAI, [x.id for x in only])
        self.assertTrue(all("hospital" in x.use and x.distance <= 300.0 for x in only))
        self.assertIsNone(self.world.get_building_at(Location(-200.0, 2000.0, 0.0)))        # over the Hudson
        fp = self.block(tile="1_-5", limit=1, footprint=True)[0]
        self.assertGreaterEqual(len(fp.footprint), 3)
        self.assertNotEqual((fp.footprint[0].x, fp.footprint[0].y), (fp.footprint[-1].x, fp.footprint[-1].y))   # not closed

    # ------------------------------------------------------------------ requests
    def test_pathological_wildcards_answer_at_once(self):
        """A backtracking regex took 3.5 s on '?*?*?*?*!' and minutes on longer ones: these must not."""
        patterns = ["?*" * 5 + "!", "?*" * 63 + "!", "*a" * 63 + "b", "a*" * 64, "*" * 128, "*a*a*a*a*a*a*a*a*a*a*a*a*b",
                    "*?" * 40 + "*" + "?" * 20 + "!"]
        for pat in patterns:
            for key in ("text", "use", "name", "address"):
                best = float("inf")
                for _ in range(3):                           # the fastest of three: a loaded host delays one call, a backtracking matcher all
                    t0 = time.perf_counter()
                    self.raw(**{key: pat, "limit": 1, "tile": BLOCK})    # the matcher is what is timed, not 5,845 rows of JSON
                    best = min(best, (time.perf_counter() - t0) * 1000)
                ms = best
                self.assertLess(ms, 50.0, f"{key}={pat[:24]}...: {ms:.1f} ms")
        t0 = time.perf_counter()
        self.assertEqual(len(self.all.filter("?*" * 63 + "!")), 0)                    # the client's own matcher
        self.assertLess(time.perf_counter() - t0, 1.0)
        self.assertEqual(len(self.raw(text="*", tile=BLOCK)["buildings"]), 5845)                   # `*` is every building
        self.assertTrue(_wildcard_match("a*b?d", "axxbcd") and not _wildcard_match("a*b?d", "axxbd"))
        self.assertTrue(_wildcard_match("[a]*", "[a]x"))                               # [ is a plain character, as in the core
        with self.assertRaises(SpatialTwinError) as e:
            self.raw(text="x" * 129)
        self.assertEqual(e.exception.code, "bad_request")
        with self.assertRaises(ValueError):
            self.all.filter("x" * 129)

    def test_bad_requests(self):
        with self.assertRaises(ValueError):
            self.block(radius=10.0)                      # radius needs near
        for params in ({"radius": 10.0}, {"limit": 0}, {"limit": True}, {"limit": 2.9}, {"limit": "3"}, {"nonsense": 1},
                       {"use": []}, {"use": [""]}, {"use": 5}, {"tile": {}}, {"tile": "x"}, {"bldgclass": 7}, {"bldgclass": "I1X"},
                       {"footprint": "false"}, {"footprint": 1}, {"landuse": ""}, {"bin": "12ab"}, {"id": "nope"},
                       {"id": "1_-5:39", "ids": ["1_-5:39"]}, {"center": {"x": 1}}, {"center": {"x": 0, "y": 0}, "radius": -1},
                       {"center": {"x": 0, "y": 0}, "radius": True}, {"center": {"x": 0, "y": 0}, "radius": 100000}, {"contains": "here"}, {"text": None}):
            with self.assertRaises(SpatialTwinError, msg=str(params)) as e:
                self.raw(**params)
            self.assertEqual(e.exception.code, "bad_request", str(params))
        self.assertEqual(self.raw(limit=2)["count"], 2)
        self.assertEqual(self.raw(footprint=True, limit=1)["buildings"][0]["holes"] is not None, True)

    # ------------------------------------------------------------------ scope: the tiles a query reaches
    def test_a_query_that_names_nothing_searches_the_loaded_tiles_only(self):
        r = self.client._transport.call("map.get_buildings", {"limit": 1})
        self.assertGreaterEqual(r["total"], 5845)                       # `total` is the whole sidecar
        self.assertTrue(0 < r["tiles"] <= 40, r["tiles"])               # the streamer's near ring, not every tile
        self.assertEqual(self.raw(limit=1, tile=BLOCK)["tiles"], len(BLOCK))        # tile=BLOCK names its 24 tiles

    def test_a_named_tile_or_place_is_reached_wherever_the_spectator_is(self):
        call = lambda **p: self.client._transport.call("map.get_buildings", p)    # noqa: E731
        self.assertEqual(call(tile="4_-4", limit=1)["tiles"], 1)
        self.assertEqual(call(ids=["4_-4:255", "0_-4:255"])["tiles"], 2)
        self.assertEqual(sorted(b["id"] for b in call(ids=["4_-4:255", "0_-4:255"])["buildings"]), ["0_-4:255", "4_-4:255"])
        b = self.world.get_building("4_-4:255")
        self.assertEqual(b.id, "4_-4:255")
        # a place alone reaches the tile that holds it
        r = call(contains={"x": b.location.x, "y": b.location.y}, limit=1)
        self.assertEqual([x["id"] for x in r["buildings"]], ["4_-4:255"])
        self.assertLessEqual(r["tiles"], 4)
        self.assertEqual(self.world.get_building_at(b.location).id, "4_-4:255")
        # an id of a tile that has no shard answers nothing, not an error
        self.assertEqual(call(id="999_999:1")["buildings"], [])

    def test_the_city_outside_the_block_is_served(self):
        """A landmark across the city, reached from a core that started in Harlem: the shard is read when asked."""
        try:
            self.client._transport.call("map.get_buildings", {"tile": "-3_7", "limit": 1})
        except SpatialTwinError as e:
            if e.code != "no_building_metadata":
                raise
            self.skipTest("only the block's shards are installed: tools/metadata/fetch_building_meta.py gets the city")
        m = self.world.get_map()
        esb = self.world.get_building_at(m.geolocation_to_location(40.7484, -73.9857))      # Empire State Building
        self.assertIsNotNone(esb)
        self.assertEqual((esb.name, esb.bin, esb.bbl), ("Empire State Building", "1015862", "1008350041"))
        wtc = self.world.get_building_at(m.geolocation_to_location(40.7130, -74.0132))      # One World Trade Center
        self.assertEqual((wtc.bin, wtc.bbl), ("1088469", "1000580001"))
        hall = self.world.get_building_at(m.geolocation_to_location(40.6928, -73.9903))     # Brooklyn Borough Hall
        self.assertEqual((hall.bin, hall.bbl), ("3000256", "3001390001"))
        self.assertEqual(self.world.get_building(esb.id).bin, esb.bin)

    def test_one_query_reaches_at_most_64_tiles(self):
        with self.assertRaises(SpatialTwinError) as e:
            self.raw(center={"x": 1000.0, "y": 2500.0}, radius=100000.0)
        self.assertEqual(e.exception.code, "bad_request")
        self.assertIn("at most 64 tiles", str(e.exception))
        with self.assertRaises(SpatialTwinError):
            self.world.get_buildings(near=Location(1000.0, 2500.0, 0.0), radius=100000.0)
        self.assertEqual(self.raw(center={"x": 1000.0, "y": 2500.0}, radius=300.0, limit=1)["count"], 1)

    def test_list_helpers(self):
        both = self.all.filter("church")
        self.assertTrue(both and all("church" in " ".join(filter(None, (b.use, b.class_description, b.name, b.address))).lower() for b in both))
        self.assertIsNotNone(self.all.find(MOUNT_SINAI))


if __name__ == "__main__":
    unittest.main()
