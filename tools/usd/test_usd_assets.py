#!/usr/bin/env python3
"""Host tests for the USD manifest, push (dry run) and fetch (check) tools. Temporary folders, no network, no huggingface_hub.

    python3 tools/usd/test_usd_assets.py -v
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
import shutil
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_usd  # noqa: E402
import push_usd  # noqa: E402
import usd_manifest as um  # noqa: E402


def make_export(root: Path) -> None:
    files = {
        "scene.usda": b"#usda 1.0\n",
        "README.md": b"readme",
        "city/a.usdc": b"A" * 1000,
        "city/sub/b.png": b"B" * 10,
        "far/c.usdc": b"C" * 5,
        ".cache/huggingface/upload/x.metadata": b"resume state",   # never part of the export
    }
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def run(main, argv) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = main(argv)
    return code, out.getvalue()


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.root = Path(self._td.name) / "usd"
        make_export(self.root)

    def test_manifest_lists_export_but_not_cache_or_itself(self):
        m = um.build_manifest(self.root)
        um.write_manifest(self.root, m)
        again = um.build_manifest(self.root)          # MANIFEST.json now exists on disk; it must not list itself
        self.assertEqual([f["path"] for f in again["files"]],
                         ["README.md", "city/a.usdc", "city/sub/b.png", "far/c.usdc", "scene.usda"])
        self.assertEqual(again["file_count"], 5)
        self.assertEqual(again["total_bytes"], 6 + 1000 + 10 + 5 + 10)
        self.assertEqual(um.folders(again), ["city", "far"])

    def test_verify_detects_missing_resized_and_corrupted(self):
        m = um.build_manifest(self.root)
        um.write_manifest(self.root, m)
        self.assertTrue(um.passed(um.verify(self.root, m["files"], deep=True)))
        (self.root / "far/c.usdc").unlink()
        (self.root / "city/a.usdc").write_bytes(b"A" * 999)
        (self.root / "city/sub/b.png").write_bytes(b"X" * 10)         # same size, different content
        r = um.verify(self.root, m["files"])
        self.assertEqual((r["missing"], r["bad_size"], r["bad_hash"]), (["far/c.usdc"], ["city/a.usdc"], []))
        r = um.verify(self.root, m["files"], deep=True)
        self.assertEqual(r["bad_hash"], ["city/sub/b.png"])
        self.assertFalse(um.passed(r))

    def test_select_keeps_top_level_files_and_named_folders(self):
        m = um.build_manifest(self.root)
        sel = [f["path"] for f in um.select(m, ["far"])]
        self.assertEqual(sorted(sel), ["README.md", "far/c.usdc", "scene.usda"])

    def test_push_dry_run_then_fetch_check(self):
        code, out = run(push_usd.main, ["--dry-run", "--src", str(self.root)])
        self.assertEqual(code, 0, out)
        self.assertIn("5 files", out)
        manifest = json.loads((self.root / "MANIFEST.json").read_text())
        self.assertEqual(manifest["file_count"], 5)
        code, out = run(fetch_usd.main, ["--check", "--dest", str(self.root), "--deep"])
        self.assertEqual(code, 0, out)
        self.assertIn("5/5 files", out)
        code, out = run(fetch_usd.main, ["--check", "--dest", str(self.root), "--only", "far"])
        self.assertEqual(code, 0, out)
        self.assertIn("3/3 files", out)

    def test_zip_holds_exactly_the_manifest_and_skips_unpublished_walkers(self):
        (self.root / "models/peds/anim").mkdir(parents=True)
        (self.root / "models/peds/BP_Walker_A.usda").write_bytes(b"w")
        (self.root / "models/peds/anim/BP_Walker_A__walk.usda").write_bytes(b"w")
        (self.root / "models/peds/RB_Adult_01.usda").write_bytes(b"r")
        dest = self.root.parent / "pub.zip"
        code, out = run(push_usd.main, ["--zip", str(dest), "--src", str(self.root)])
        self.assertEqual(code, 0, out)
        import zipfile
        with zipfile.ZipFile(dest) as z:
            names = set(z.namelist())
            z.extractall(self.root.parent / "unz")
        listed = {f["path"] for f in json.loads((self.root / "MANIFEST.json").read_text())["files"]}
        self.assertEqual(names, {"usd/" + p for p in listed} | {"usd/MANIFEST.json"})
        self.assertIn("models/peds/RB_Adult_01.usda", listed)
        self.assertFalse(any("BP_" in n for n in names))
        code, out = run(fetch_usd.main, ["--check", "--dest", str(self.root.parent / "unz" / "usd"), "--deep"])
        self.assertEqual(code, 0, out)

    def test_check_fails_on_damage_and_unknown_folder(self):
        run(push_usd.main, ["--dry-run", "--src", str(self.root)])
        (self.root / "city/a.usdc").unlink()
        code, out = run(fetch_usd.main, ["--check", "--dest", str(self.root)])
        self.assertEqual(code, 1, out)
        self.assertIn("missing: city/a.usdc", out)
        code, out = run(fetch_usd.main, ["--check", "--dest", str(self.root), "--only", "nope"])
        self.assertEqual(code, 2, out)
        (self.root / "city/a.usdc").write_bytes(b"A" * 1000)
        (self.root / "scene.usda").unlink()
        code, out = run(fetch_usd.main, ["--check", "--dest", str(self.root), "--only", "far"])
        self.assertEqual(code, 1, out)           # scene.usda missing is a failure even if every other file matches

    def test_push_refuses_a_folder_without_scene(self):
        (self.root / "scene.usda").unlink()
        code, out = run(push_usd.main, ["--dry-run", "--src", str(self.root)])
        self.assertEqual(code, 2, out)
        self.assertFalse((self.root / "MANIFEST.json").exists())

    def test_check_without_manifest_is_an_error(self):
        code, out = run(fetch_usd.main, ["--check", "--dest", str(self.root)])
        self.assertEqual(code, 2, out)


def make_full_export(root: Path) -> None:
    """A miniature whole-city export: two districts (a: tiles 1_1 and 1_2, b: tile 9_9) and the junk the exporter leaves."""
    ref = lambda *paths: "".join(f"    prepend payload = @{p}@\n" for p in paths)       # noqa: E731
    files = {
        "scene_full.usda": b"#usda 1.0\n",
        "README.md": b"card",
        "districts.json": json.dumps({"districts": [
            {"name": "a", "borough": "x", "area": "Area A", "stage": "districts/a.usda", "stageNight": "districts/a_night.usda",
             "tiles": ["1_1", "1_2"], "tileCount": 2, "buildings": 7},
            {"name": "b", "borough": "x", "area": None, "stage": "districts/b.usda", "stageNight": "districts/b_night.usda",
             "tiles": ["9_9"], "tileCount": 1, "buildings": 3}]}).encode(),
        "far_cells.json": b"{}",
        "districts/a.usda": ("#usda 1.0\n" + ref("../tiles/1_1.usda", "../tiles/1_2.usda", "../far/0_0.usdc")).encode(),
        "districts/a_night.usda": ("#usda 1.0\n" + ref("../tiles/1_1_night.usda", "../tiles/1_2_night.usda",
                                                       "../far/0_0.usdc")).encode(),
        "districts/b.usda": ("#usda 1.0\n" + ref("../tiles/9_9.usda", "../far/5_5.usdc", "../sim/sim.usda")).encode(),
        "districts/b_night.usda": b"#usda 1.0\n",
        "tiles/1_1.usda": b"#usda 1.0\nprepend references = [@../city/1_1.usdc@]\nprepend references = @../trees/1_1.usdc@\n",
        "tiles/1_2.usda": b"#usda 1.0\nprepend references = [@../city/1_2.usdc@]\n",
        "tiles/1_1_night.usda": b"#usda 1.0\nprepend references = [@../city/1_1.usdc@, @../night/1_1.usdc@]\n",
        "tiles/1_2_night.usda": b"#usda 1.0\nprepend references = [@../city/1_2.usdc@, @../night/1_2.usdc@]\n",
        "tiles/9_9.usda": b"#usda 1.0\nprepend references = [@../city/9_9.usdc@]\n",
        "city/1_1.usdc": b"c11", "city/1_2.usdc": b"c12", "city/9_9.usdc": b"c99",
        "trees/1_1.usdc": b"t11", "far/0_0.usdc": b"f00", "far/5_5.usdc": b"f55",
        "night/1_1.usdc": b"n11", "night/1_2.usdc": b"n12", "night/tex/win.png": b"w",
        "sim/sim.usda": b"#usda 1.0\nprepend references = @../models/peds/BP_Walker_A.usda@\nprepend references = @../models/car.usda@\n",
        "models/car.usda": b"#usda 1.0\n", "models/peds/BP_Walker_A.usda": b"walker",
        "textures/t.jpg": b"jpg", "trees/models/m.usdc": b"m", "LICENSES/licensing.md": b"licences",
        "export.log": b"log", "progress.jsonl": b"{}", "progress_old.jsonl": b"{}", "export.pid": b"1",
        "textures/manifest.json.lock": b"", "textures/manifest.json.tmp": b"",
    }
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


class FullSetTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.root = Path(self._td.name) / "usd_full"
        make_full_export(self.root)
        code, out = run(push_usd.main, ["--set", "full", "--dry-run", "--src", str(self.root)])
        self.assertEqual(code, 0, out)
        self.manifest = json.loads((self.root / "MANIFEST.json").read_text())
        self.paths = {f["path"] for f in self.manifest["files"]}

    def test_manifest_leaves_out_logs_progress_locks_and_walkers(self):
        self.assertEqual({p for p in ("export.log", "progress.jsonl", "progress_old.jsonl", "export.pid",
                                      "textures/manifest.json.lock", "textures/manifest.json.tmp",
                                      "models/peds/BP_Walker_A.usda") if p in self.paths}, set())
        self.assertIn("scene_full.usda", self.paths)
        self.assertIn("districts.json", self.paths)
        self.assertEqual(self.manifest["file_count"], len(self.paths))

    def test_full_check_ignores_junk_and_needs_its_own_entry_stage(self):
        code, out = run(fetch_usd.main, ["--set", "full", "--check", "--dest", str(self.root), "--deep"])
        self.assertEqual(code, 0, out)
        self.assertNotIn("note:", out)                  # junk the manifest excludes is not reported as extra
        (self.root / "scene_full.usda").unlink()
        code, out = run(fetch_usd.main, ["--set", "full", "--check", "--dest", str(self.root)])
        self.assertEqual(code, 1, out)
        code, out = run(push_usd.main, ["--set", "full", "--dry-run", "--src", str(self.root)])
        self.assertEqual(code, 2, out)                  # the full set wants scene_full.usda, not scene.usda

    def test_zip_is_for_the_block_only(self):
        code, out = run(push_usd.main, ["--set", "full", "--zip", str(self.root.parent / "x.zip"), "--src", str(self.root)])
        self.assertEqual(code, 2, out)
        self.assertFalse((self.root.parent / "x.zip").exists())

    def test_district_closure_is_the_stage_its_tiles_and_the_shared_files(self):
        def need(names, night=False):
            return {e["path"] for e in um.district_entries(self.manifest, json.loads((self.root / "districts.json").read_text()),
                                                           names, night=night, root=self.root)}
        shared = {"districts.json", "far_cells.json", "README.md", "textures/t.jpg", "trees/models/m.usdc",
                  "LICENSES/licensing.md"}
        self.assertEqual(need(["a"]), shared | {"districts/a.usda", "tiles/1_1.usda", "tiles/1_2.usda", "city/1_1.usdc",
                                                "city/1_2.usdc", "trees/1_1.usdc", "far/0_0.usdc"})
        self.assertEqual(need(["a"], night=True),
                         shared | {"night/tex/win.png", "districts/a_night.usda", "tiles/1_1_night.usda",
                                   "tiles/1_2_night.usda", "city/1_1.usdc", "city/1_2.usdc", "night/1_1.usdc",
                                   "night/1_2.usdc", "far/0_0.usdc"})
        # b's stage names the unpublished walker through sim/sim.usda: followed where published, ignored where not
        self.assertEqual(need(["districts/b.usda"]), shared | {"districts/b.usda", "tiles/9_9.usda", "city/9_9.usdc",
                                                                "far/5_5.usdc", "sim/sim.usda", "models/car.usda"})
        self.assertEqual(need(["a", "b"]), need(["a"]) | need(["b"]))

    def test_check_district_offline(self):
        code, out = run(fetch_usd.main, ["--set", "full", "--check", "--district", "a", "--dest", str(self.root), "--deep"])
        self.assertEqual(code, 0, out)
        self.assertIn("13/13 files", out)
        (self.root / "tiles/1_2.usda").unlink()          # a layer the stage needs is gone
        code, out = run(fetch_usd.main, ["--set", "full", "--check", "--district", "a", "--dest", str(self.root)])
        self.assertEqual(code, 1, out)
        self.assertIn("missing: tiles/1_2.usda", out)
        code, out = run(fetch_usd.main, ["--set", "full", "--check", "--district", "nope", "--dest", str(self.root)])
        self.assertEqual(code, 2, out)
        code, out = run(fetch_usd.main, ["--check", "--district", "a", "--dest", str(self.root)])
        self.assertEqual(code, 2, out)                   # districts need --set full

    def test_fetch_one_district_downloads_only_what_it_needs(self):
        remote = self.root                               # stands for the Hub repo
        dest = self.root.parent / "dl"
        asked: list[str] = []

        def fake_snapshot(repo, revision, d, include):
            self.assertEqual(include, ["MANIFEST.json"])
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy(remote / "MANIFEST.json", d / "MANIFEST.json")

        def fake_files(repo, revision, d, paths, sizes):
            for p in paths:
                if not ((d / p).is_file() and (d / p).stat().st_size == sizes[p]):
                    asked.append(p)
                    (d / p).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(remote / p, d / p)

        orig = fetch_usd.hub_download, fetch_usd.hub_download_files
        fetch_usd.hub_download, fetch_usd.hub_download_files = fake_snapshot, fake_files
        self.addCleanup(lambda: setattr(fetch_usd, "hub_download", orig[0]))
        self.addCleanup(lambda: setattr(fetch_usd, "hub_download_files", orig[1]))
        code, out = run(fetch_usd.main, ["--set", "full", "--district", "a", "--dest", str(dest)])
        self.assertEqual(code, 0, out)
        self.assertIn("13/13 files", out)
        on_disk = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
        self.assertNotIn("city/9_9.usdc", on_disk)
        self.assertNotIn("districts/b.usda", on_disk)
        self.assertNotIn("scene_full.usda", on_disk)
        self.assertNotIn("night/1_1.usdc", on_disk)
        self.assertIn("tiles/1_2.usda", on_disk)
        self.assertEqual(asked.count("districts/a.usda"), 1)        # the stage is fetched once, not again with the rest
        code, out = run(fetch_usd.main, ["--set", "full", "--list-districts", "--dest", str(dest)])
        self.assertEqual(code, 0, out)
        self.assertIn("Area A", out)
        self.assertRegex(out, r"(?m)^b\s+1\s+3\s+x$")      # no area name: the borough is shown
        code, out = run(fetch_usd.main, ["--set", "full", "--district", "zzz", "--dest", str(dest)])
        self.assertEqual(code, 2, out)
        code, out = run(fetch_usd.main, ["--set", "full", "--district", "a", "--only", "city", "--dest", str(dest)])
        self.assertEqual(code, 2, out)


if __name__ == "__main__":
    unittest.main()
