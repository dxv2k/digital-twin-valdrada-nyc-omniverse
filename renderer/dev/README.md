# renderer/dev/

One-off tools for measuring and inspecting; the launcher, the compose services and the container entrypoint run none of
them. `install.sh` and `launch.sh` install Isaac Sim into `~/omniverse` and open a stage in a host window (no Docker);
`load_drone.py`, `highlight_roofs.py` and `semantic_mask.py` are copied to the live command channel
(`/tmp/valdrada-kit/cmd.py`) of an open Kit window; `uid_census.py` and `usd_census.py` read the exported stage with
`usd-core` (no Kit, no GPU; `usd_census.py` writes `docs/reports/usd_census.md`); `spikes/` holds the S1..S4 measurement
harnesses, the stream probes and `spike_instance_cost.py` (their reports are `docs/reports/s*_report.md`); `probes/m3_lights/`
is the throw-away Kit host of the M3 light probes. Paths in each script are counted from this folder
(`renderer/dev/` or `renderer/dev/spikes/`), so run them in place. Where each is used: [Open the scene in an Isaac Sim
window](../../docs/how-to/open-in-omniverse-gui.md) and [Omniverse client modules](../../docs/reference/omniverse-client.md).
