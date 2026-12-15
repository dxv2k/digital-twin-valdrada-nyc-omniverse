# renderer/experiments/

Measurement spikes and probes; the launcher, the compose services and the container entrypoint run none of them.

| Folder | What it holds | Reports |
|---|---|---|
| `spikes/` | the S1..S4 measurement harnesses (`s1_capture_loop.py` .. `s4_walker_skinning.py`), `spike_instance_cost.py`, the whole-city stream probes (`stream_probes.py`, `run_stream_probes.sh`, `run_stream_e2e.sh`) and `compare_stream_static.py` | `docs/reports/s1_report.md` .. `s4_report.md` |
| `probes/m3_lights/` | the throw-away Kit host of the M3 light probes (`probe_host.py`, `helpers.py`, `cmd/`) | `docs/reports/README_M3.md` |

Paths in each script are counted from its folder (`renderer/experiments/spikes/`, `renderer/experiments/probes/m3_lights/`),
so run them in place. Where each is used: [Omniverse client modules](../../docs/reference/omniverse-client.md).
