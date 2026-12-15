# renderer/

The Omniverse (Isaac Sim 4.5 / Kit 106.5) renderer of Valdrada. The top level holds what starts or runs it; the checks
that prove it and the one-off tools are in two sub-folders; measurement reports are in `docs/reports/`.

```mermaid
flowchart LR
  L["launcher<br/>./start or run_omniverse.py<br/>docker compose up -d"] -->|"starts"| N["core<br/>node core/serve.mjs<br/>TCP 127.0.0.1:PORT"]
  L -->|"docker run / compose"| C["container valdrada-omniverse:4.5.0<br/>docker/entrypoint.sh renderer"]
  C -->|"/opt/isaac/bin/python"| H["valdrada_omni/kit_host.py<br/>SimulationApp, stage open, pools"]
  H --> M["valdrada_omni core modules<br/>client, link, protocol, actors<br/>scene, capture, labels, env, night<br/>pools, walker_pool, writers, stream"]
  M <-->|"render.hello / load / state / capture"| N
  K["kit_session.py<br/>persistent dev Kit"] -.->|"reload the package"| H
```

## What is where

| Path | What it is | When you need it |
|---|---|---|
| `run_omniverse.py` | the launcher behind `./start`: core on the host, renderer in Docker, `--status`, `--stop`, `--attach`, `--stream` | every time you start the renderer without `docker compose` |
| `docker/` | `Dockerfile`, `entrypoint.sh`, `run.sh`, `docker-compose.yml` (the services live in the root `docker-compose.yml`) | building the image `valdrada-omniverse:4.5.0`; the container's start-up modes (`renderer`, `shm-check`, GUI) |
| `valdrada_omni/` | the renderer package: `kit_host.py` (the Kit process) and the modules it imports; `README.md` is its module guide | changing the renderer; `python -m valdrada_omni` runs the transport half without Kit |
| `semantic_classes.json` | the 37-class table read by the core, `capture.py`, `walker_pool.py` and the USD exporters | never edit it without regenerating the labels |
| `kit_session.py` | one persistent dev Kit: reload the package in seconds instead of a 10-minute cold start | iterating on `valdrada_omni/*.py` ([how-to](../docs/how-to/iterate-with-the-dev-kit-session.md)) |
| `load_scene.py` | the Kit start-up script of the GUI window (`docker/run.sh`, service `omniverse`): open the stage, set the look, command channel | opening the scene in an Isaac Sim window |
| `checks/` | acceptance checks, host checks, `kit_dev.py`, `showcase.py`, `conformance_*.py`, and the tests of `run_omniverse.py` and `kit_session.py` | proving a change ([how-to](../docs/how-to/run-omniverse-checks.md)) |
| `dev/` | one-off tools: host install and launch, command-channel scripts, stage censuses, `spikes/`, `probes/` | measuring or inspecting; nothing in the launcher or compose path runs them |

Elsewhere: the tutorial scripts that drive this renderer through the Python API are in `PythonAPI/examples/tutorials/`
(`tutorial_first_frame.py`, `tutorial_frame.py`, `tutorial_labels_depth.py`, `tutorial_drive_record.py`); the milestone,
spike and census reports are in `docs/reports/`.

`valdrada_omni/kit_parity_host.py` stays in the package although only `checks/check_actors_parity.py` uses it:
`kit_session.py --host-module` loads a host module by its package name.
