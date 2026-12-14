#!/usr/bin/env python3
"""Host tests for the one-dataset layout: push_dataset.py (staging, manifests, zip) and the four fetch commands against that
staging tree standing in for the Hub (hub_fake.py). Temporary folders, no network, no huggingface_hub.

    python3 export/test_dataset.py -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "metadata"))
sys.path.insert(0, str(HERE.parent / "core"))
import fetch_building_meta  # noqa: E402
import fetch_data  # noqa: E402
import fetch_usd  # noqa: E402
import push_dataset  # noqa: E402
import usd_manifest as um  # noqa: E402
from hub_fake import fake_hub  # noqa: E402
from test_usd_assets import make_export, make_full_export, run  # noqa: E402


def make_sources(td: Path) -> dict[str, Path]:
    block, city, meta, data, lic = (td / n for n in ("usd", "usd_full", "meta", "data", "lic"))
    make_export(block)
    make_full_export(city)
    meta.mkdir()
    (meta / "index.json").write_text('{"version": 1}')
    for tile in ("1_-5", "1_-6", "5_-5"):                       # cells 0_-2 (two tiles) and 1_-2
        (meta / f"{tile}.json").write_text(json.dumps({"tile": tile, "rows": [[1, 2, 3]]}))
    files = {"tiles/a.bin": b"A" * 100, "tiles/b.json": b"{}", "models/m.glb": b"M" * 50, "models/peds24/NOTICE.md": b"notice",
             "textures/t.ktx2": b"T" * 20,
             "tiles/.cache/huggingface/x": b"resume state",       # never core data
             "data/buildings_meta/9_9.json": b"{}", "fonts/f.ttf": b"font", "data/landmarks.json": b"{}"}      # not core data
    for rel, blob in files.items():
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        (data / rel).write_bytes(blob)
    lic.mkdir()
    (lic / "licensing.md").write_text("licences")
    return {"block": block, "city": city, "meta": meta, "data": data, "licenses": lic}


def push_args(src: dict[str, Path], stage: Path, *extra: str) -> list[str]:
    return ["--stage", str(stage), "--block", str(src["block"]), "--city", str(src["city"]), "--meta", str(src["meta"]),
            "--data", str(src["data"]), "--licenses", str(src["licenses"]), *extra]


class DatasetCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = Path(self._td.name)
        self.src = make_sources(self.td)
        self.stage = self.td / "stage"

    def push(self, *extra: str) -> tuple[int, str]:
        return run(push_dataset.main, push_args(self.src, self.stage, *extra))

    def manifest(self, folder: str) -> dict:
        return json.loads((self.stage / folder / "MANIFEST.json").read_text())


class PushTests(DatasetCase):
    def test_staging_has_four_folders_each_with_its_manifest(self):
        code, out = self.push("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(p.name for p in self.stage.iterdir()),
                         ["CITATION.cff", "LICENSES", "README.md", "building-meta", "core-data", "usd-block", "usd-city"])
        self.assertEqual({f: self.manifest(f)["kind"] for f in ("usd-block", "usd-city", "building-meta", "core-data")},
                         {f: f for f in ("usd-block", "usd-city", "building-meta", "core-data")})
        self.assertEqual(self.manifest("usd-block")["file_count"], 5)
        self.assertEqual(self.manifest("usd-city")["file_count"], len(um.list_files(self.src["city"], um.SETS["full"].exclude)))
        # building-meta: 2 archives + index.json + README.md
        self.assertEqual(sorted(f["path"] for f in self.manifest("building-meta")["files"]),
                         ["README.md", "cells/0_-2.tar.gz", "cells/1_-2.tar.gz", "index.json"])
        self.assertEqual(len(self.manifest("building-meta")["shards"]), 4)
        # core-data: exactly tiles, models, textures; not data/, fonts or the Hub client's state
        core = [f["path"] for f in self.manifest("core-data")["files"]]
        self.assertEqual(core, ["models/m.glb", "models/peds24/NOTICE.md", "textures/t.ktx2", "tiles/a.bin", "tiles/b.json"])
        self.assertTrue((self.stage / "core-data" / "README.md").is_file())     # present, but not a manifest file
        self.assertRegex(out, r"usd-block\s+5 files")

    def test_files_are_hard_links_and_the_sources_readme_is_never_touched(self):
        self.push("--dry-run")
        for src, dst in ((self.src["block"] / "city/a.usdc", self.stage / "usd-block/city/a.usdc"),
                         (self.src["data"] / "tiles/a.bin", self.stage / "core-data/tiles/a.bin")):
            self.assertEqual(os.stat(src).st_ino, os.stat(dst).st_ino)
        self.assertEqual((self.src["block"] / "README.md").read_bytes(), b"readme")
        self.assertEqual((self.stage / "usd-block/README.md").read_bytes(), (push_dataset.CARD_DIR / "usd-block.md").read_bytes())

    def test_unpublished_walkers_and_junk_never_enter_the_tree(self):
        (self.src["block"] / "models/peds").mkdir(parents=True)
        (self.src["block"] / "models/peds/BP_Walker_A.usda").write_bytes(b"w")
        (self.src["block"] / "models/peds/RB_Adult_01.usda").write_bytes(b"r")
        self.push("--dry-run")
        on_disk = {p.relative_to(self.stage).as_posix() for p in self.stage.rglob("*") if p.is_file()}
        self.assertIn("usd-block/models/peds/RB_Adult_01.usda", on_disk)
        self.assertNotIn("usd-block/models/peds/BP_Walker_A.usda", on_disk)
        self.assertFalse({"usd-city/export.log", "usd-city/progress.jsonl", "usd-city/export.pid"} & on_disk)
        self.assertFalse(any(".cache" in p for p in on_disk))

    def test_root_card_has_the_numbers_of_the_manifests_and_the_citation(self):
        self.push("--dry-run")
        card = (self.stage / "README.md").read_text()
        self.assertNotIn("@@", card)
        for folder in ("usd-block", "usd-city", "building-meta", "core-data"):
            m = self.manifest(folder)
            self.assertIn(f"| {m['file_count']:,} | {um.human(m['total_bytes'])} |", card)
        self.assertIn("mkturkcan/valdrada", card)
        front = card.split("---\n")[1]                                   # the Hub rejects a card whose license_link is not an https URL
        self.assertIn("license: other\n", front)
        self.assertRegex(front, r"(?m)^license_link: https://\S+$")
        self.assertRegex(front, r"(?m)^license_name: \S+$")
        self.assertNotIn("\t", front)
        self.assertEqual((self.stage / "CITATION.cff").read_bytes(), (push_dataset.REPO_ROOT / "CITATION.cff").read_bytes())
        self.assertEqual((self.stage / "LICENSES/licensing.md").read_text(), "licences")

    def test_a_second_run_updates_links_and_keeps_the_resume_state(self):
        self.push("--dry-run")
        resume = self.stage / ".cache/huggingface/upload/state"
        resume.parent.mkdir(parents=True)
        resume.write_bytes(b"resume")
        (self.src["block"] / "far/c.usdc").unlink()
        (self.src["block"] / "city/a.usdc").unlink()
        (self.src["block"] / "city/a.usdc").write_bytes(b"new content")        # a new inode: the link must follow
        (self.src["data"] / "tiles/c.bin").write_bytes(b"c")
        code, out = self.push("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertFalse((self.stage / "usd-block/far/c.usdc").exists())
        self.assertFalse((self.stage / "usd-block/far").exists())              # no empty folder left behind
        self.assertEqual((self.stage / "usd-block/city/a.usdc").read_bytes(), b"new content")
        self.assertEqual(self.manifest("usd-block")["file_count"], 4)
        self.assertIn("tiles/c.bin", [f["path"] for f in self.manifest("core-data")["files"]])
        self.assertEqual(resume.read_bytes(), b"resume")

    def test_only_restages_the_named_folder_after_a_complete_run(self):
        code, out = self.push("--only", "usd-block", "--dry-run")
        self.assertEqual(code, 2, out)                           # the card needs all four folders' numbers first
        self.push("--dry-run")
        (self.src["data"] / "tiles/c.bin").write_bytes(b"c")
        (self.src["block"] / "city/new.usdc").write_bytes(b"n")
        code, out = self.push("--only", "core-data", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.manifest("core-data")["file_count"], 6)
        self.assertEqual(self.manifest("usd-block")["file_count"], 5)            # not restaged
        code, out = self.push("--only", "nope", "--dry-run")
        self.assertEqual(code, 2, out)

    def test_refuses_sources_that_are_not_what_they_claim_to_be(self):
        (self.src["block"] / "scene.usda").unlink()
        with self.assertRaisesRegex(SystemExit, "scene.usda does not exist"):
            self.push("--dry-run")
        self.assertFalse((self.stage / "usd-block/MANIFEST.json").exists())

    def test_zip_holds_the_staged_block_and_checks_after_unzip(self):
        (self.src["block"] / "models/peds").mkdir(parents=True)
        (self.src["block"] / "models/peds/BP_Walker_A.usda").write_bytes(b"w")
        dest = self.td / "pub.zip"
        code, out = self.push("--zip", str(dest))
        self.assertEqual(code, 0, out)
        with zipfile.ZipFile(dest) as z:
            names = set(z.namelist())
            z.extractall(self.td / "unz")
        listed = {f["path"] for f in self.manifest("usd-block")["files"]}
        self.assertEqual(names, {"usd/" + p for p in listed} | {"usd/MANIFEST.json"})
        self.assertFalse(any("BP_" in n for n in names))
        code, out = run(fetch_usd.main, ["--check", "--dest", str(self.td / "unz" / "usd"), "--deep"])
        self.assertEqual(code, 0, out)

    def fake_api(self, remote: list[str]):
        """A recording stand-in for huggingface_hub.HfApi whose repo already holds `remote`."""
        calls: list[tuple] = []

        class Api:
            def create_repo(self, repo, **kw):
                calls.append(("create_repo", repo, kw))

            def upload_large_folder(self, **kw):
                calls.append(("upload", kw))

            def list_repo_files(self, repo, repo_type):
                return remote

            def delete_files(self, repo, paths, **kw):
                calls.append(("delete", sorted(paths)))

            def create_tag(self, repo, **kw):
                calls.append(("tag", kw["tag"]))

        module = types.ModuleType("huggingface_hub")
        module.HfApi = Api
        return calls, mock.patch.dict(sys.modules, {"huggingface_hub": module})

    def test_upload_is_public_resumable_and_deletes_only_what_the_manifests_do_not_list(self):
        remote = [".gitattributes", "README.md", "CITATION.cff", "LICENSES/licensing.md", "usd-block/scene.usda",
                  "usd-block/MANIFEST.json", "usd-block/README.md", "usd-block/old.usdc", "valdrada-old/x", "core-data/tiles/a.bin"]
        calls, patched = self.fake_api(remote)
        with patched:
            code, out = self.push("--tag", "v1")
        self.assertEqual(code, 0, out)
        kinds = [c[0] for c in calls]
        self.assertEqual(kinds, ["create_repo", "upload", "delete", "tag"])
        self.assertEqual((calls[0][1], calls[0][2]["private"], calls[0][2]["repo_type"]), (um.REPO, False, "dataset"))
        self.assertEqual(calls[1][1]["folder_path"], str(self.stage.resolve()))
        self.assertIsNone(calls[1][1]["allow_patterns"])
        self.assertEqual(calls[2][1], ["usd-block/old.usdc", "valdrada-old/x"])

    def test_upload_of_one_folder_uploads_and_sweeps_that_folder_only(self):
        self.push("--dry-run")
        calls, patched = self.fake_api(["usd-block/old.usdc", "core-data/old.bin", "stray.txt", "README.md"])
        with patched:
            code, out = self.push("--only", "core-data")
        self.assertEqual(code, 0, out)
        self.assertEqual(calls[1][1]["allow_patterns"], ["core-data/*", "README.md", "CITATION.cff", "LICENSES", "LICENSES/*"])
        self.assertEqual(calls[2][1], ["core-data/old.bin"])

    def test_without_a_hub_client_that_can_upload_the_push_stops(self):
        module = types.ModuleType("huggingface_hub")
        module.HfApi = type("HfApi", (), {})
        with mock.patch.dict(sys.modules, {"huggingface_hub": module}):
            code, out = self.push()
        self.assertEqual(code, 2, out)


class FetchTests(DatasetCase):
    """The fetch commands against the staging tree as the Hub: same paths under the folder name, resumable, verified."""

    def setUp(self):
        super().setUp()
        self.push("--dry-run")
        self.asked: list[str] = []

    def hub(self):
        return fake_hub(self.stage, self.asked)

    def test_scene_downloads_into_the_folder_and_verifies(self):
        dest = self.td / "out_usd"
        with self.hub():
            code, out = run(fetch_usd.main, ["--dest", str(dest), "--deep"])
        self.assertEqual(code, 0, out)
        self.assertIn("5/5 files", out)
        self.assertTrue(all(p.startswith("usd-block/") for p in self.asked), self.asked)
        self.assertEqual((dest / "city/a.usdc").read_bytes(), (self.src["block"] / "city/a.usdc").read_bytes())
        self.assertFalse((dest / "usd-block").exists())                       # moved to its place, not left under the repo path
        self.asked.clear()
        with self.hub():                                                       # complete: only the manifest is asked again
            code, out = run(fetch_usd.main, ["--dest", str(dest)])
        self.assertEqual((code, self.asked), (0, ["usd-block/MANIFEST.json"]), out)

    def test_city_district_fetches_only_its_closure_from_usd_city(self):
        dest = self.td / "out_full"
        with self.hub():
            code, out = run(fetch_usd.main, ["--set", "full", "--district", "a", "--dest", str(dest)])
        self.assertEqual(code, 0, out)
        self.assertTrue(all(p.startswith("usd-city/") for p in self.asked), self.asked)
        self.assertNotIn("usd-city/city/9_9.usdc", self.asked)
        self.assertTrue((dest / "tiles/1_2.usda").is_file())
        with self.hub():
            code, out = run(fetch_usd.main, ["--set", "full", "--check", "--district", "a", "--dest", str(dest), "--deep"])
        self.assertEqual(code, 0, out)

    def test_core_lands_in_tiles_models_textures_with_the_manifest_beside_them(self):
        dest = self.td / "data_dl"
        with self.hub():
            code, out = run(fetch_data.main, ["--dest", str(dest), "--only", "textures"])
            self.assertEqual(code, 0, out)
            self.assertEqual(sorted(self.asked), ["core-data/MANIFEST.json", "core-data/textures/t.ktx2"])
            self.assertFalse((dest / "tiles").exists())
            code, out = run(fetch_data.main, ["--dest", str(dest)])
        self.assertEqual(code, 0, out)
        self.assertIn("5/5 files", out)
        self.assertNotIn("core-data/README.md", self.asked)                    # not a manifest file: never downloaded
        self.assertEqual(sorted(p.name for p in dest.iterdir() if p.name != ".cache"),
                         ["MANIFEST.json", "models", "textures", "tiles"])
        (dest / "tiles/a.bin").write_bytes(b"A" * 99)
        code, out = run(fetch_data.main, ["--dest", str(dest), "--check"])
        self.assertEqual(code, 1, out)
        self.assertIn("wrong size: tiles/a.bin", out)
        (dest / "tiles/a.bin").write_bytes(b"B" * 100)                        # same size, other bytes: only --deep sees it
        self.assertEqual(run(fetch_data.main, ["--dest", str(dest), "--check"])[0], 0)
        code, out = run(fetch_data.main, ["--dest", str(dest), "--check", "--deep"])
        self.assertEqual(code, 1, out)
        self.assertIn("wrong sha256: tiles/a.bin", out)
        self.assertEqual(run(fetch_data.main, ["--dest", str(dest), "--only", "docs"])[0], 2)

    def test_buildings_install_the_shards_of_the_requested_cell(self):
        dest, stage = self.td / "shards", self.td / "stage_hf"
        with self.hub():
            code, out = run(fetch_building_meta.main, ["--dest", str(dest), "--stage", str(stage), "--tiles", "5_-5"])
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(p.name for p in dest.iterdir()), ["5_-5.json", "index.json"])
        self.assertTrue(all(p.startswith("building-meta/") for p in self.asked), self.asked)
        self.assertNotIn("building-meta/cells/0_-2.tar.gz", self.asked)
        with self.hub():                                                       # --check still reads the manifest from the repo
            code, out = run(fetch_building_meta.main, ["--dest", str(dest), "--stage", str(stage), "--tiles", "5_-5",
                                                       "--check", "--deep"])
        self.assertEqual(code, 0, out)

    def test_a_folder_of_another_kind_is_refused(self):
        (self.stage / "usd-block/MANIFEST.json").write_text((self.stage / "core-data/MANIFEST.json").read_text())
        with self.hub():
            code, out = run(fetch_usd.main, ["--dest", str(self.td / "x")])
        self.assertEqual(code, 2, out)
        self.assertIn("core-data", out)


if __name__ == "__main__":
    unittest.main()
