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


if __name__ == "__main__":
    unittest.main()
