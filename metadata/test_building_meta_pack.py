#!/usr/bin/env python3
"""Host tests for the building-metadata pack: deterministic archives, cell lookup, unpack and its refusals. Temporary folders.

    python3 metadata/test_building_meta_pack.py -v
"""
from __future__ import annotations

import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import building_meta_pack as bp  # noqa: E402

um = bp.um


class PackTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = Path(self._td.name)
        self.src = self.td / "src"
        self.src.mkdir()
        (self.src / bp.INDEX).write_text('{"version": 1}')
        for tile in ("0_-1", "3_-4", "4_0", "-1_-1"):             # cells 0_-1 (twice: 0_-1 and 3_-4), 1_0, -1_-1
            (self.src / f"{tile}.json").write_text(json.dumps({"tile": tile, "rows": []}))

    def pack(self, name: str) -> dict:
        return bp.pack(self.src, self.td / name)

    def test_cells_group_four_by_four_tiles_with_floor_division(self):
        self.assertEqual([bp.cell_of(t) for t in ("0_-1", "3_-4", "4_0", "-1_-1")], ["0_-1", "0_-1", "1_0", "-1_-1"])
        m = self.pack("a")
        self.assertEqual(sorted(f["path"] for f in m["files"]), ["cells/-1_-1.tar.gz", "cells/0_-1.tar.gz", "cells/1_0.tar.gz", "index.json"])
        self.assertEqual((m["kind"], len(m["shards"])), (um.META_PREFIX, 5))

    def test_packing_twice_gives_the_same_bytes(self):
        a, b = self.pack("a"), self.pack("b")
        self.assertEqual({f["path"]: f["sha256"] for f in a["files"]}, {f["path"]: f["sha256"] for f in b["files"]})

    def test_unpack_round_trips_every_shard_of_the_cells(self):
        m = self.pack("a")
        out = self.td / "out"
        n = bp.unpack(self.td / "a", bp.cells_for(m, ["3_-4"]), out)
        self.assertEqual((n, sorted(p.name for p in out.iterdir())), (2, ["0_-1.json", "3_-4.json"]))      # the whole cell comes
        self.assertEqual((out / "3_-4.json").read_bytes(), (self.src / "3_-4.json").read_bytes())

    def test_a_tile_outside_the_published_set_is_refused(self):
        m = self.pack("a")
        with self.assertRaisesRegex(SystemExit, "no archive for tile"):
            bp.cells_for(m, ["40_40"])

    def test_unpack_refuses_members_that_could_escape_the_folder(self):
        stage = self.td / "evil"
        (stage / "cells").mkdir(parents=True)
        with tarfile.open(stage / "cells/0_0.tar.gz", "w:gz") as tar:
            ti = tarfile.TarInfo("../1_1.json")
            ti.size = 2
            tar.addfile(ti, io.BytesIO(b"{}"))
        with self.assertRaisesRegex(SystemExit, "unexpected member"):
            bp.unpack(stage, ["cells/0_0.tar.gz"], self.td / "out")
        self.assertFalse((self.td / "1_1.json").exists())


if __name__ == "__main__":
    unittest.main()
