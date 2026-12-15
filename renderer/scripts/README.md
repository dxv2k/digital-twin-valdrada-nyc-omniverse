# renderer/scripts/

Scene inspection and host tools; the launcher, the compose services and the container entrypoint run none of them.

| Script | What it does | Needs |
|---|---|---|
| `uid_census.py` | counts the semantic uids of the exported stage | `usd-core`; no Kit, no GPU |
| `usd_census.py` | census of the exported stage; writes `docs/reports/usd_census.md` | `usd-core`; no Kit, no GPU |
| `load_drone.py`, `highlight_roofs.py`, `semantic_mask.py` | copied to the live command channel (`/tmp/valdrada-kit/cmd.py`) of an open Kit window | a running Kit |
| `install.sh`, `launch.sh` | install Isaac Sim into `~/omniverse` and open a stage in a host window (no Docker) | the host GPU |

Paths in each script are counted from this folder, so run them in place (`python renderer/scripts/uid_census.py`). Where
each is used: [Open the scene in an Isaac Sim window](../../docs/how-to/open-in-omniverse-gui.md) and
[Omniverse client modules](../../docs/reference/omniverse-client.md).
