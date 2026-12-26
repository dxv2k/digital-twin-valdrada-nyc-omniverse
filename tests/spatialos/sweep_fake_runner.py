"""Stand-in for `python -m spatialos.run` in the sweep tests: records its command line and overlap."""
import json
import os
import sys
import time
from pathlib import Path

out = Path(sys.argv[sys.argv.index("--out") + 1])
active = Path(os.environ["FAKE_ACTIVE_DIR"])
marker = active / out.name
marker.touch()
seen = len(list(active.iterdir()))
time.sleep(float(os.environ.get("FAKE_SLEEP_S", "0")))
seen = max(seen, len(list(active.iterdir())))
marker.unlink()
(out / "argv.json").write_text(json.dumps({"argv": sys.argv[1:], "active": seen}))
print("ran", out.name)
if out.name == os.environ.get("FAKE_FAIL_NAME"):
    sys.exit("boom")
(out / "metrics.json").write_text("{}")
