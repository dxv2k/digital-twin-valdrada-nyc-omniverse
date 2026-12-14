"""Test support: a stand-in for `huggingface_hub.hf_hub_download` that serves a local folder as the dataset repo."""
from __future__ import annotations

import contextlib
import shutil
import sys
import types
from pathlib import Path
from unittest import mock


@contextlib.contextmanager
def fake_hub(repo_dir: Path, asked: list[str] | None = None):
    """Inside the block, `from huggingface_hub import hf_hub_download` copies `repo_dir/<filename>` to `<local_dir>/<filename>`
    (the Hub client keeps the repo path under its local dir) and appends each filename to `asked`."""
    def hf_hub_download(repo_id, filename, repo_type=None, revision=None, local_dir=None, **_):
        assert repo_type == "dataset"
        src = repo_dir / filename
        if not src.is_file():
            raise FileNotFoundError(filename)
        dst = Path(local_dir) / filename
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        if asked is not None:
            asked.append(filename)
        return str(dst)

    module = types.ModuleType("huggingface_hub")
    module.hf_hub_download = hf_hub_download
    with mock.patch.dict(sys.modules, {"huggingface_hub": module}):
        yield
