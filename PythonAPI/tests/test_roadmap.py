"""Live test against a running core: the road graph (map.get_road_segments, Map.get_road_segments / get_street / get_street_names, CARLA's Map.get_topology),
the street names on waypoints and junctions, and the 2D map render (Map.render_2d). Skipped unless VALDRADA_TEST_PORT
names the port of a running server (VALDRADA_TEST_HOST, default 127.0.0.1). The headless core is enough: no renderer.

    node tools/core/serve.mjs --port 2490 --host 127.0.0.1 --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
    VALDRADA_TEST_PORT=2490 python -m unittest discover -s PythonAPI/tests -p 'test_roadmap.py'

The start is W 120th St & Amsterdam Ave. The checks that need an outside witness use what the city is: Amsterdam Avenue and
W 120th Street cross there, Mount Sinai Morningside (1_-5:39) is a hospital. The image is decoded with Pillow when it is
installed (the test that needs it skips otherwise).
"""
import collections
import math
import os
import struct
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import spatialtwin  # noqa: E402
from spatialtwin import Junction, Location, Map2D, RoadSegment, SpatialTwinError, Waypoint  # noqa: E402
from spatialtwin import map2d  # noqa: E402

PORT = os.environ.get("VALDRADA_TEST_PORT", os.environ.get("BOUNDLESS_TEST_PORT"))
START = Location(1024.1, 2939.4)      # 40.80955 N, 73.95905 W: W 120th St & Amsterdam Ave (ENU, metres)
MOUNT_SINAI = "1_-5:39"


def inside(ring, x, y):
    odd = False
    for i in range(len(ring)):
        a, b = ring[i - 1], ring[i]
        if (a.y > y) != (b.y > y) and x < (b.x - a.x) * (y - a.y) / (b.y - a.y) + a.x:
            odd = not odd
    return odd


@unittest.skipUnless(PORT, "set VALDRADA_TEST_PORT to the port of a running server")
class RoadGraphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = spatialtwin.Client(os.environ.get("VALDRADA_TEST_HOST", os.environ.get("BOUNDLESS_TEST_HOST", "127.0.0.1")),
                                        int(PORT), timeout=60.0)
        cls.world = cls.client.get_world()
        cls.map = cls.world.get_map()
        cls.segs = cls.map.get_road_segments()
        cls.by_id = {s.id: s for s in cls.segs}
        cls.junctions = cls.map.get_junctions(START, 5000.0)

    def raw(self, **params):
        return self.client._transport.call("map.get_road_segments", params)

    # ------------------------------------------------------------------ the graph
    def test_topology_is_the_loaded_graph(self):
        self.assertGreater(len(self.segs), 300)
        self.assertEqual(len(self.by_id), len(self.segs))                       # ids are unique
        self.assertEqual([s.id for s in self.segs], sorted(self.by_id))
        for s in self.segs:
            self.assertIsInstance(s, RoadSegment)
            self.assertGreaterEqual(len(s.polyline), 2)
            self.assertTrue(all(isinstance(p, Location) for p in s.polyline))
            along = sum(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(s.polyline, s.polyline[1:]))
            self.assertAlmostEqual(s.length, along, delta=1.0, msg=repr(s))
            self.assertGreater(s.width, 1.0)
            self.assertGreaterEqual(s.lanes, 1)
            self.assertTrue(1 <= s.lanes_per_direction <= s.lanes)
            self.assertIn(s.road_class, range(6))
            self.assertGreater(s.speed_limit, 0)
            self.assertTrue(s.node_a and s.node_b)
            for j in (s.junction_a, s.junction_b):
                self.assertTrue(j is None or isinstance(j, str))
        # the frame: ENU, the start (W 120th & Amsterdam) lies inside the graph's extent, near a road
        self.assertLess(min(s.distance_to(START) for s in self.segs), 20.0)

    def test_segments_end_at_the_junctions_map_get_junctions_lists(self):
        ends = collections.Counter(j for s in self.segs for j in (s.junction_a, s.junction_b) if j)
        ids = {j.id for j in self.junctions}
        self.assertEqual(set(ends), ids)                                         # the same ids, both ways
        for j in self.junctions:
            self.assertGreaterEqual(ends[j.id], 3, j)                            # three roads or more meet at a junction
            self.assertGreaterEqual(ends[j.id], len(j.arms))
        # a segment end without a junction is a dead end or a street that only changes segment: the node is shared or alone
        node_ends = collections.Counter(n for s in self.segs for n in (s.node_a, s.node_b))
        for s in self.segs:
            for n, j in ((s.node_a, s.junction_a), (s.node_b, s.junction_b)):
                if j is None:
                    self.assertLess(node_ends[n], 3, s)

    def test_the_graph_is_connected(self):
        parent = {}

        def find(x):
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for s in self.segs:
            parent[find(s.node_a)] = find(s.node_b)
            for n, j in ((s.node_a, s.junction_a), (s.node_b, s.junction_b)):
                if j:
                    parent[find(n)] = find(j)
        giant = collections.Counter(find(s.node_a) for s in self.segs).most_common(1)[0][1]
        self.assertGreaterEqual(giant / len(self.segs), 0.9)

    def test_center_and_radius_filter(self):
        near = self.map.get_road_segments(START, 120.0)
        self.assertTrue(0 < len(near) < len(self.segs))
        got = {s.id for s in near}
        for s in self.segs:
            d = s.distance_to(START)
            if d <= 119.5:
                self.assertIn(s.id, got, f"{s} is {d:.1f} m away")
            elif d > 120.5:
                self.assertNotIn(s.id, got, f"{s} is {d:.1f} m away")
        self.assertEqual({s.id for s in self.map.get_road_segments(START)}, {s.id for s in self.map.get_road_segments(START, 150.0)})   # default 150 m
        self.assertEqual(self.map.get_road_segments(Location(-50000, -50000), 10.0), [])

    def test_geometry_false_leaves_the_polylines_out(self):
        r = self.raw(geometry=False)
        self.assertEqual(r["count"], len(self.segs))
        self.assertEqual(r["total"], len(self.segs))
        self.assertTrue(all("polyline" not in s for s in r["segments"]))
        self.assertEqual([s["id"] for s in r["segments"]], [s.id for s in self.segs])

    # ------------------------------------------------------------------ names
    def test_amsterdam_avenue_and_w_120th_street_are_found_by_name(self):
        for pattern, expect in (("AMSTERDAM AVE", "AMSTERDAM AVE"), ("W 120 ST", "W 120 ST")):
            hit = self.map.get_street(pattern)
            self.assertGreater(len(hit), 3, pattern)
            self.assertTrue(all(s.name == expect for s in hit))
            self.assertLess(min(s.distance_to(START) for s in hit), 40.0, f"{pattern} does not pass the start")
            # the same segments the whole graph holds under that name
            self.assertEqual({s.id for s in hit}, {s.id for s in self.segs if s.name == expect})
        # case-insensitive, substring, and wildcards with the buildings' matcher (whole string: * any run, ? one character)
        self.assertEqual({s.id for s in self.map.get_street("amsterdam ave")}, {s.id for s in self.map.get_street("AMSTERDAM AVE")})
        self.assertEqual({s.name for s in self.map.get_street("amsterdam*")}, {"AMSTERDAM AVE"})
        self.assertEqual({s.name for s in self.map.get_street("W 12? ST")} & {"W 120 ST", "W 121 ST"}, {"W 120 ST", "W 121 ST"})
        self.assertTrue(all(len(s.name) == 8 and s.name.startswith("W 12") for s in self.map.get_street("W 12? ST")))
        self.assertEqual([s.id for s in self.map.get_street("amsterdam")], [s.id for s in self.map.get_street("*amsterdam*")])
        self.assertEqual(self.map.get_street("NO SUCH STREET"), [])
        self.assertEqual({s.name for s in self.map.get_street(["W 120 ST", "AMSTERDAM AVE"])}, {"W 120 ST", "AMSTERDAM AVE"})
        # a wildcard must match the whole name: 'ST' alone is a substring of many, '*' of all named
        self.assertEqual(len(self.map.get_street("*")), len([s for s in self.segs if s.name]))
        self.assertEqual(self.map.get_street("?"), [])                           # no street has a one-character name

    def test_street_names(self):
        names = self.map.get_street_names()
        self.assertEqual(names, sorted(set(names)))
        self.assertIn("AMSTERDAM AVE", names)
        self.assertIn("W 120 ST", names)
        self.assertEqual(set(names), {s.name for s in self.segs if s.name})
        for n in names[::7]:
            self.assertTrue(self.map.get_street(n), n)

    def test_waypoint_road_name_is_the_segments(self):
        wp = self.map.get_waypoint(START)
        self.assertIsInstance(wp, Waypoint)
        self.assertEqual(wp.road_name, "AMSTERDAM AVE")
        self.assertEqual(wp.road_name, self.by_id[wp.road_id].name)
        spawns = self.map.get_spawn_points(START, 250.0, 40.0)
        self.assertGreater(len(spawns), 10)
        checked = 0
        for t in spawns:
            w = self.map.get_waypoint(t.location)
            if w is None:
                continue
            self.assertEqual(w.road_name, self.by_id[w.road_id].name, w)
            self.assertLess(self.by_id[w.road_id].distance_to(w.transform.location), self.by_id[w.road_id].width, w)
            checked += 1
        self.assertGreater(checked, 10)
        self.assertIn(wp.road_id, {s.id for s in self.map.get_street("AMSTERDAM AVE")})

    def test_junction_names_are_the_streets_that_meet(self):
        j = next(j for j in self.junctions if j.id == "1022_-2910")              # W 120th St & Amsterdam Ave
        self.assertIsInstance(j, Junction)
        self.assertEqual(j.names, ["AMSTERDAM AVE", "W 120 ST"])
        self.assertLess(math.hypot(j.location.x - START.x, j.location.y - START.y), 40.0)
        known = set(self.map.get_street_names())
        by_id_j = {j.id: j for j in self.junctions}
        for j in self.junctions:
            self.assertEqual(j.names, sorted(set(j.names)))
            self.assertEqual(j.names, sorted({a.road_name for a in j.arms if a.road_name}))
            self.assertTrue(set(j.names) <= known)
        for s in self.segs:
            for jid in (s.junction_a, s.junction_b):
                if jid and s.name:
                    self.assertIn(s.name, by_id_j[jid].names, f"{s} ends at {by_id_j[jid]}")

    def test_lanes_per_direction_is_what_the_waypoints_report(self):
        checked = 0
        for t in self.map.get_spawn_points(START, 250.0, 40.0):
            w = self.map.get_waypoint(t.location)
            if w is not None and not w.is_junction:
                self.assertEqual(self.by_id[w.road_id].lanes_per_direction, w.lanes, w)
                self.assertEqual(self.by_id[w.road_id].oneway, w.oneway, w)
                checked += 1
        self.assertGreater(checked, 10)

    def test_oneway_means_along_the_polyline(self):
        """The direction cars drive, from Waypoint.next, agrees with the polyline on every one-way segment; the segments
        the traffic model runs last point to first come back turned round (reversed), and a two-way one is never turned."""
        self.assertTrue(all(not s.reversed for s in self.segs if not s.oneway))
        checked = reversed_checked = 0
        for s in self.segs:
            if not s.oneway or s.length < 30.0:
                continue
            mid = s.polyline[len(s.polyline) // 2]
            wp = self.map.get_waypoint(mid, max_distance=5.0)
            if wp is None or wp.road_id != s.id:
                continue
            nxt = [n for n in wp.next(5.0) if n.road_id == s.id]
            if len(nxt) != 1:
                continue
            end = s.polyline[-1]
            ahead = math.hypot(nxt[0].transform.location.x - end.x, nxt[0].transform.location.y - end.y)
            here = math.hypot(wp.transform.location.x - end.x, wp.transform.location.y - end.y)
            self.assertLess(ahead, here, f"{s} (reversed={s.reversed}) runs against its polyline")
            checked += 1
            reversed_checked += s.reversed
        self.assertGreater(checked, 40)
        self.assertGreater(reversed_checked, 5)            # the turned-round ones are in the sample
        # turned round with its ends: a one-way segment's last node is where the next one's first node is
        starts = collections.Counter(s.node_a for s in self.segs if s.oneway)
        joined = sum(1 for s in self.segs if s.oneway and starts[s.node_b])
        self.assertGreater(joined / sum(1 for s in self.segs if s.oneway), 0.5)

    def test_carla_topology_is_waypoint_pairs(self):
        topo = self.map.get_topology()
        self.assertEqual(len(topo), sum(1 if s.oneway else 2 for s in self.segs))
        pairs = collections.defaultdict(list)
        for a, b in topo:
            self.assertIsInstance(a, Waypoint)
            self.assertIsInstance(b, Waypoint)
            self.assertEqual(a.road_id, b.road_id)
            self.assertEqual(a.lane_id, b.lane_id)
            pairs[a.road_id].append((a, b))
        for s in self.segs:
            ps = pairs[s.id]
            self.assertEqual(len(ps), 1 if s.oneway else 2, s)
            for a, b in ps:
                self.assertEqual(a.road_name, s.name)
                self.assertAlmostEqual(abs(a.s - b.s), s.length, delta=0.05, msg=s)
                la, lb = a.transform.location, b.transform.location
                # entry to exit points the way the lane yaw says, and the ends are those of the polyline
                reach = s.width / 2 + 1.0
                p0, p1, pn, pm = s.polyline[0], s.polyline[1], s.polyline[-1], s.polyline[-2]
                at_start = math.hypot(la.x - p0.x, la.y - p0.y) < math.hypot(la.x - pn.x, la.y - pn.y)
                (e0, e1), (x0, x1) = ((p0, p1), (pn, pm)) if at_start else ((pn, pm), (p0, p1))
                self.assertLess(math.hypot(la.x - e0.x, la.y - e0.y), reach, s)
                self.assertLess(math.hypot(lb.x - x0.x, lb.y - x0.y), reach, s)
                # the lane's yaw at the entry points from the entry end into the segment
                yaw = math.radians(a.transform.rotation.yaw)
                self.assertGreater((e1.x - e0.x) * math.cos(yaw) + (e1.y - e0.y) * math.sin(yaw), 0.0, s)
            if s.oneway:                                      # one pair, entry at the polyline's first point
                a, b = ps[0]
                self.assertLess(math.hypot(a.transform.location.x - s.polyline[0].x, a.transform.location.y - s.polyline[0].y), s.width / 2 + 1.0)
                self.assertLess(math.hypot(b.transform.location.x - s.polyline[-1].x, b.transform.location.y - s.polyline[-1].y), s.width / 2 + 1.0)
            else:                                             # two pairs, one each way
                self.assertEqual({a.lane_id < 0 for a, _ in ps}, {True, False}, s)

    # ------------------------------------------------------------------ bad requests
    def test_bad_params_are_bad_request(self):
        bad = [dict(radius=10), dict(center={"x": 0}), dict(center={"x": 0, "y": "a"}), dict(center=[1, 2]), dict(center=5),
               dict(center={"x": 0, "y": 0}, radius=-1), dict(center={"x": 0, "y": 0}, radius="3"), dict(center={"x": 0, "y": 0}, radius=None),
               dict(name=""), dict(name="  "), dict(name=[]), dict(name=5),
               dict(name=["ok", 5]), dict(name="x" * 129), dict(geometry="yes"), dict(geometry=1), dict(limit=3), dict(bogus=True),
               dict(radius=1, name="x", geometry=False)]
        for params in bad:
            with self.assertRaises(SpatialTwinError, msg=str(params)) as cm:
                self.raw(**params)
            self.assertEqual(cm.exception.code, "bad_request", f"{params}: {cm.exception}")
        with self.assertRaises(SpatialTwinError) as cm:
            self.client._transport.call("map.get_road_segments", ["x"])
        self.assertEqual(cm.exception.code, "bad_request")
        with self.assertRaises(SpatialTwinError) as cm:
            self.map.get_street("")
        self.assertEqual(cm.exception.code, "bad_request")
        with self.assertRaises(ValueError):
            self.map.get_road_segments(radius=5.0)                                    # radius needs center
        # ... and the good ones answer
        self.assertEqual(self.raw(name="AMSTERDAM AVE", geometry=True)["count"], len(self.map.get_street("AMSTERDAM AVE")))


@unittest.skipUnless(PORT, "set VALDRADA_TEST_PORT to the port of a running server")
class Render2DTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = spatialtwin.Client(os.environ.get("VALDRADA_TEST_HOST", os.environ.get("BOUNDLESS_TEST_HOST", "127.0.0.1")),
                                        int(PORT), timeout=60.0)
        cls.world = cls.client.get_world()
        cls.map = cls.world.get_map()
        cls.hospital = cls.world.get_buildings(use="hospital", footprint=True).find(MOUNT_SINAI)
        cls.img = cls.map.render_2d(START, 300.0, 1024)                          # the documented default window

    def test_size_and_buffer(self):
        img = self.img
        self.assertIsInstance(img, Map2D)
        self.assertEqual((img.width, img.height), (1024, 1024))
        self.assertIsInstance(img.pixels, (bytes, bytearray))
        self.assertEqual(len(img.pixels), 1024 * 1024 * 3)
        self.assertAlmostEqual(img.scale, 600.0 / 1024)
        other = self.map.render_2d(START, 100.0, 64)
        self.assertEqual((other.width, other.height, len(other.pixels)), (64, 64, 64 * 64 * 3))
        self.assertEqual(self.map.render_2d(START, 300.0, 1024).pixels, img.pixels)   # deterministic

    def test_render_time(self):
        t0 = time.time()
        self.map.render_2d(START, 300.0, 1024, labels=True)
        self.assertLess(time.time() - t0, 3.0)              # measured 0.2 s; a pure-Python regression would show here
        t0 = time.time()
        self.map.render_2d(self.hospital.location, 1.0, 1024)   # a 2 m window: the footprints round it are far outside it
        self.assertLess(time.time() - t0, 3.0)

    def test_default_center_is_the_spectator(self):
        img = self.map.render_2d(radius=50.0, size=64)
        sp = self.world.get_spectator().get_location()
        self.assertEqual((img.center.x, img.center.y), (sp.x, sp.y))

    def test_the_hospital_carries_the_hospital_colour(self):
        c = self.hospital.location
        self.assertTrue(inside(self.hospital.footprint, c.x, c.y))               # the centroid is inside the footprint
        img = self.map.render_2d(c, 200.0, 512)
        self.assertIn("hospital", img.legend)
        u, v = img.world_to_pixel(c)
        self.assertEqual(img.get_pixel(int(u), int(v)), img.legend["hospital"])
        self.assertEqual(img.legend["hospital"], map2d.use_color("hospital"))
        # every legend colour is the use's own, and the legend is exactly the uses of the buildings in the window
        for use, col in img.legend.items():
            self.assertEqual(col, map2d.use_color(None if use == "unknown" else use))
        uses = {b.use or "unknown" for b in self.world.get_buildings(near=c, radius=200.0 * math.sqrt(2) + 1)}
        self.assertTrue(set(img.legend) <= uses)
        # the colour appears only inside hospital footprints, and fills (nearly) all of this one
        col = bytes(img.legend["hospital"])
        foot = [b for b in self.world.get_buildings(use="hospital", footprint=True)]
        n = 0
        for i in range(0, len(img.pixels), 3):
            if img.pixels[i:i + 3] == col:
                loc = img.pixel_to_world((i // 3) % 512 + 0.5, (i // 3) // 512 + 0.5)
                self.assertTrue(any(inside(b.footprint, loc.x, loc.y) and not any(inside(h, loc.x, loc.y) for h in b.holes) for b in foot),
                                f"a hospital-coloured pixel at {loc}")
                n += inside(self.hospital.footprint, loc.x, loc.y)
        self.assertAlmostEqual(n * img.scale ** 2, self.hospital.area, delta=0.12 * self.hospital.area)
        # a point of another use gets its colour
        other = next(b for b in self.world.get_buildings(near=c, radius=150.0, footprint=True)
                     if b.use and b.use != "hospital" and inside(b.footprint, b.location.x, b.location.y)
                     and self.world.get_building_at(b.location).id == b.id)
        u, v = img.world_to_pixel(other.location)
        self.assertEqual(img.get_pixel(int(u), int(v)), img.legend[other.use])

    def test_a_road_pixel_at_a_waypoint_has_the_road_colour(self):
        img = self.img
        wp = self.map.get_waypoint(START)
        self.assertFalse(wp.is_junction)
        js = self.map.get_junctions(START, 100.0)
        spots = [wp.transform.location] + [w.transform.location for w in wp.next(30.0)]
        got = 0
        for loc in spots:
            if any(math.hypot(j.location.x - loc.x, j.location.y - loc.y) < 25.0 for j in js):
                continue
            u, v = img.world_to_pixel(loc)
            self.assertEqual(img.get_pixel(int(u), int(v)), img.road, f"{loc}")
            got += 1
        self.assertGreaterEqual(got, 1)
        # a signalized junction centre is drawn in the signal colour; the junction there is signalized
        j = next(j for j in js if j.signalized)
        u, v = img.world_to_pixel(j.location)
        self.assertEqual(img.get_pixel(int(u), int(v)), img.signal)

    def test_courtyards_stay_open(self):
        found = 0
        for b in self.world.get_buildings(near=START, radius=300.0, footprint=True):
            for hole in b.holes or ():
                xs, ys = sum(p.x for p in hole) / len(hole), sum(p.y for p in hole) / len(hole)
                if not inside(hole, xs, ys) or self.world.get_building_at(Location(xs, ys)) is not None:
                    continue
                u, v = self.img.world_to_pixel(Location(xs, ys))
                if 0 <= u < self.img.width and 0 <= v < self.img.height:
                    self.assertNotIn(self.img.get_pixel(int(u), int(v)), set(self.img.legend.values()), b.id)
                    found += 1
        self.assertGreater(found, 0)

    def test_pixel_world_round_trip(self):
        for img in (self.img, self.map.render_2d(START, 80.0, 200, north_up=False)):
            for u, v in ((0.0, 0.0), (10.5, 20.25), (512.0, 512.0), (1000.7, 3.3), (199.5, 0.5)):
                w = img.pixel_to_world(u, v)
                u2, v2 = img.world_to_pixel(w)
                self.assertAlmostEqual(u, u2, places=6)
                self.assertAlmostEqual(v, v2, places=6)
            for loc in (START, Location(START.x + 120.0, START.y - 45.0, 3.0), Location(START.x - 31.0, START.y + 77.0)):
                u, v = img.world_to_pixel(loc)
                w = img.pixel_to_world(u, v)
                self.assertAlmostEqual(w.x, loc.x, places=6)
                self.assertAlmostEqual(w.y, loc.y, places=6)
        img = self.img
        self.assertEqual(img.world_to_pixel(START), (512.0, 512.0))
        w = img.pixel_to_world(0, 0)                                              # north_up: the top left is north-west
        self.assertAlmostEqual(w.x, START.x - 300.0, places=6)
        self.assertAlmostEqual(w.y, START.y + 300.0, places=6)
        east, north = img.world_to_pixel(Location(START.x + 10, START.y)), img.world_to_pixel(Location(START.x, START.y + 10))
        self.assertGreater(east[0], 512.0)
        self.assertLess(north[1], 512.0)
        # real geography: Broadway lies west of Amsterdam Avenue and W 123rd St north of W 120th St, so in a north-up image
        # Broadway is left of Amsterdam and W 123 ST above W 120 ST
        def mean_px(name, axis):
            pts = [img.world_to_pixel(p) for s in self.map.get_street(name) for p in s.polyline]
            pts = [p for p in pts if 0 <= p[0] < 1024 and 0 <= p[1] < 1024]
            self.assertGreater(len(pts), 5, name)
            return sum(p[axis] for p in pts) / len(pts)
        self.assertLess(mean_px("BROADWAY", 0), mean_px("AMSTERDAM AVE", 0))
        self.assertLess(mean_px("W 123 ST", 1), mean_px("W 120 ST", 1))
        # and Columbia (west of Amsterdam, a college) is drawn left of the avenue, Morningside Park's side (east) is empty
        col = bytes(img.legend["college or university"])
        us = [(i // 3) % 1024 for i in range(0, len(img.pixels), 3 * 7) if img.pixels[i:i + 3] == col]
        self.assertGreater(len(us), 1000)
        self.assertLess(sum(us) / len(us), 512.0)
        south_up = self.map.render_2d(START, 300.0, 64, north_up=False)
        self.assertGreater(south_up.world_to_pixel(Location(START.x, START.y + 10))[1], 32.0)
        # the pixel under a point is the same colour whichever way the image is turned
        loc = self.hospital.location
        colours = []
        for up in (True, False):
            im = self.map.render_2d(loc, 200.0, 256, north_up=up)
            u, v = im.world_to_pixel(loc)
            colours.append(im.get_pixel(int(u), int(v)))
        self.assertEqual(colours[0], colours[1])
        self.assertEqual(colours[0], map2d.use_color("hospital"))

    def test_layers_can_be_switched_off(self):
        wp = self.map.get_waypoint(START)
        loc = wp.transform.location
        bare = self.map.render_2d(START, 300.0, 256, buildings=False, roads=False, junctions=False)
        self.assertEqual(bare.legend, {})
        self.assertEqual(set(bytes(bare.pixels[i:i + 3]) for i in range(0, len(bare.pixels), 3)), {bytes(bare.background)})
        noroads = self.map.render_2d(START, 300.0, 256, roads=False, junctions=False)
        u, v = noroads.world_to_pixel(loc)
        self.assertEqual(noroads.get_pixel(int(u), int(v)), noroads.background)
        self.assertTrue(noroads.legend)
        nobuild = self.map.render_2d(self.hospital.location, 200.0, 256, buildings=False)
        u, v = nobuild.world_to_pixel(self.hospital.location)
        self.assertNotEqual(nobuild.get_pixel(int(u), int(v)), map2d.use_color("hospital"))
        self.assertEqual(nobuild.legend, {})

    def test_color_by(self):
        c = self.hospital.location
        land = self.map.render_2d(c, 200.0, 256, color_by="landuse")
        u, v = land.world_to_pixel(c)
        self.assertEqual(land.get_pixel(int(u), int(v)), land.legend["Public facilities and institutions"])
        self.assertNotIn("hospital", land.legend)
        high = self.map.render_2d(c, 200.0, 256, color_by="height")
        u, v = high.world_to_pixel(c)
        self.assertEqual(high.get_pixel(int(u), int(v)), high.legend["40-80 m"])                        # 58 m tall
        self.assertLessEqual(set(high.legend), {"< 10 m", "10-20 m", "20-40 m", "40-80 m", ">= 80 m"})

    def test_labels_name_the_streets(self):
        plain = self.img
        lab = self.map.render_2d(START, 300.0, 1024, labels=True)
        ink = bytes(lab.label)
        self.assertGreater(lab.pixels.count(ink), 300)
        self.assertEqual(plain.pixels.count(ink), 0)
        self.assertEqual(lab.legend, plain.legend)
        changed = sum(1 for i in range(0, len(lab.pixels), 3) if lab.pixels[i:i + 3] != plain.pixels[i:i + 3])
        self.assertLess(changed, 0.08 * 1024 * 1024)                              # text, not a repaint

    def test_bad_render_arguments(self):
        for kw in (dict(size=0), dict(size=8), dict(size=9000), dict(size="big"), dict(size=64.0), dict(radius=0),
                   dict(radius=0.5), dict(radius=-5.0), dict(radius=50001.0), dict(radius=1e308), dict(radius=float("inf")),
                   dict(radius=float("nan")), dict(radius="9"), dict(color_by="colour")):
            with self.assertRaises(ValueError, msg=str(kw)):
                self.map.render_2d(START, **{"radius": 50.0, "size": 64, **kw})
        for c in (Location(float("nan"), 0.0), Location(0.0, float("inf")), (float("nan"), 0.0, 0.0)):
            with self.assertRaises(ValueError, msg=str(c)):
                self.map.render_2d(c, 50.0, 32, buildings=False, roads=False, junctions=False)
        for kw in (dict(radius=1.0, size=16), dict(radius=50000.0, size=16)):   # the bounds themselves are fine
            self.assertEqual(self.map.render_2d(START, buildings=False, **kw).width, 16)

    def test_png_is_a_valid_rgb_png(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "map.png")
            self.assertEqual(self.img.save_to_disk(path), path)
            with open(path, "rb") as f:
                data = f.read()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        n, tag = struct.unpack(">I4s", data[8:16])
        self.assertEqual((n, tag), (13, b"IHDR"))
        w, h, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", data[16:29])
        self.assertEqual((w, h, depth, ctype, comp, filt, inter), (1024, 1024, 8, 2, 0, 0, 0))
        self.assertTrue(data.endswith(b"IEND\xaeB`\x82"))
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not installed")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "map.png")
            self.img.save_to_disk(path)
            im = Image.open(path)
            im.load()
            self.assertEqual((im.size, im.mode), ((1024, 1024), "RGB"))
            self.assertEqual(im.tobytes(), bytes(self.img.pixels))

    def test_to_numpy(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy is not installed")
        a = self.img.to_numpy()
        self.assertEqual((a.shape, a.dtype), ((1024, 1024, 3), np.uint8))
        for u, v in ((512, 512), (0, 0), (1023, 1023), (100, 900)):
            self.assertEqual(tuple(a[v, u]), tuple(self.img.get_pixel(u, v)))
        self.assertEqual(a.tobytes(), self.img.pixels)


class FontTest(unittest.TestCase):
    """No server: the street-name font and the colour table."""

    def test_every_glyph_is_5_by_7(self):
        for ch, rows in map2d._GLYPHS.items():
            self.assertEqual((len(rows), {len(r) for r in rows}), (7, {5}), ch)
        bm = map2d._text_bitmap("W 120 ST")
        self.assertEqual((len(bm), len(bm[0])), (7, 8 * 5 + 7))
        for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
            self.assertIn(ch, map2d._GLYPHS)
            self.assertGreater(sum(map(sum, map2d._text_bitmap(ch))), 5, ch)

    def test_colours_do_not_depend_on_the_picture(self):
        self.assertEqual(map2d.use_color("hospital"), (214, 48, 49))
        self.assertEqual(map2d.use_color("some unlisted use"), map2d.use_color("some unlisted use"))
        self.assertEqual(map2d.use_color(None), map2d.use_color(""))


if __name__ == "__main__":
    unittest.main()
