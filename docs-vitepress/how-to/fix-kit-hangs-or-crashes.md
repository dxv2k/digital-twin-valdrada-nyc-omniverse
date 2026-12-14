---
title: How to fix Kit hangs or crashes
kind: how-to
---

# How to fix Kit hangs or crashes

Fixes for an Omniverse renderer (the Isaac Sim / Kit container running `kit_host.py`) that shows no progress, exits
before it attaches to the core, or will not stop. Start with the launcher's own report, then find your log line below.

```mermaid
flowchart LR
  R["run_omniverse.py"] --> D["docker container<br/>host network, repository mounted"]
  D --> K["kit_host.py<br/>SimulationApp 12 s, stage parse 17.5 s"]
  K --> O["stage open: 9 to 12 min, silent"]
  O --> W["warm-up render 13 s"]
  W --> H["render.hello to the core"]
```

## 1. Ask the launcher

```bash
tools/usd/omniverse/run_omniverse.py --status
```

| Exit | Meaning |
|---|---|
| 0 | a renderer is attached to the core |
| 1 | none is attached; the printed lines say why |
| 2 | refused |

When you started the stack with `run_omniverse.py`, its own exit codes are 0 ready, 1 the container died (it prints the
cause and the last log lines), 2 it refused to start and printed the fix; the table in [Connect Python to the Omniverse
renderer](/how-to/run-omniverse-renderer#if-it-does-not-work) lists the causes. `--stop` saves the container's log as
`renderer-<time>.log` in `$TMPDIR/valdrada-omniverse-<uid>/` (`/tmp/valdrada-omniverse-1000/` for user 1000). The
sections below cover what the launcher cannot name.

![Seven failure modes mapped from the symptom to its cause and the command or setting that fixes it](/diagrams/howto-hb-kit-decision.svg)

*Symptom, cause and fix in one table; the sections below expand each row.*

## The renderer is silent for minutes

The stage open takes 9 to 12 minutes in the measured runs (536, 539, 579 and 723 s), and the log prints nothing new
during it. A start that has not sent `render.hello` after a few minutes is usually still opening the stage. Wait; do
not restart. Follow the log to see where it is:

```bash
docker logs -f valdrada-omni-renderer
```

```text
[m0] stage      : opening /workspace/valdrada/out/usd/scene.usda (… MB)
                                   (no new line for minutes: normal)
[m0] stage      : open after … s (loader waited at least 5 s, …)
```

![Timeline from container start to the ready line: 12 s app, 30 s parse, stage open at 9:51, warm-up 13.4 s, ready at 10:05](/diagrams/howto-hb-kit-timeline.svg)

*One measured cold start (`out/spikes/m0/renderer.log`): `SimulationApp ready in 12.0 s`, `stage : parsed in 17.5 s`,
stage open 579.0 s, `warm-up step 13423 ms`, then `renderer   : ready`.*

If the log shows `Failed to initialize rtx::psodb::Context`, Kit's cache path is not writable:

| Setup | Fix |
|---|---|
| Container | `docker/entrypoint.sh` writes `/opt/ov/config/omniverse.toml` and exports `OMNI_CONFIG_PATH=/opt/ov/config`; mount the volume `valdrada-omniverse_omni-cache` at `/opt/ov` |
| Host install | `install.sh` wrote `$OMNI_DIR/omniverse-config/omniverse.toml` and `launch.sh` points `OMNI_CONFIG_PATH` at it; rerun `install.sh` if that directory is gone |

## The renderer container exits instead of connecting

`check_m0.py` reports `FATAL: renderer container is 'exited'; log tail: …`. Run `docker logs <name>` (`m0host`,
`m1host`, `m1walkers`, or `valdrada-omni-renderer` from the launcher) and match the line:

| Log line | Cause | Fix |
|---|---|---|
| `(MISSING; run tools/usd/compose_scene.py first)`, then a traceback | `out/usd/scene.usda`, or the `--scene` path, does not exist | build the exports: [Export the city to USD](/how-to/export-usd) |
| `entrypoint: scene not found: …` | the same missing stage, caught by `docker/entrypoint.sh` | same |
| `FileNotFoundError` for `out/usd/vehicles/vehicles.json` or `out/usd/walkers/manifest.json` | the live vehicle and walker prototypes were not exported | run `vehicles_to_usd.py` and `walkers_to_usd.py`, or start with `--no-actors` (both pools) or `--no-walkers` (walkers only) |
| `Omniverse Kit cannot be run as the root user` | the container lacks `OMNI_KIT_ALLOW_ROOT=1` | compose sets it; add `-e OMNI_KIT_ALLOW_ROOT=1` to a hand-written `docker run` |
| `ImportError: libgomp.so.1` or another missing library | the image is incomplete | `docker compose -f tools/usd/omniverse/docker/docker-compose.yml build` |

A container that is `running` but has not sent `render.hello` is the case above, not a crash. `check_m0.py` waits up to
`--renderer-timeout` (3,600 s by default).

## The whole machine is slow, or a check waits

Two Kit processes on one GPU make the machine unusable, so the checks run one at a time: `check_m0.py` logs `waiting:
Kit container(s) running: …` and polls every 60 s for up to 2,400 s. List and stop the other one:

```bash
docker ps
docker stop <name>
```

## A check never gets a renderer

| Check message | Fix |
|---|---|
| `FATAL: docker image valdrada-omniverse:4.5.0 not found (build tools/usd/omniverse/docker)` | `docker images valdrada-omniverse:4.5.0`; build the image |
| `FATAL: something already listens on 127.0.0.1:<port>; refusing to start a second core` | pass `--port` or stop the other process: [Fix port and uv errors](/how-to/fix-port-and-uv-errors) |
| no message, container `running`, `--renderer-timeout` runs out | on the full stage the cold start can approach 3,600 s; raise `--renderer-timeout` |

## Ctrl-C does not end the process

`kit_host.py` handles SIGINT and SIGTERM. It answers queued captures with `renderer_exiting`, gives Kit's native
shutdown 15 s, then calls `os._exit(0)`, because Kit's shutdown can deadlock. If the container is still there:

```bash
docker stop <name>          # SIGTERM, then Docker's grace period
docker rm -f <name>         # last resort
```

A check killed mid-run leaves its container and core behind. Remove them with the container names above and
`pgrep -af "tools/core/serve.mjs"`.

## The image build fails

`Unable to connect to archive.ubuntu.com` means the Ubuntu mirrors are unreachable. The build already uses
`mirrors.edge.kernel.org`; choose another with the `APT_MIRROR` build argument:

```bash
APT_MIRROR=https://<mirror>/ubuntu \
  docker compose -f tools/usd/omniverse/docker/docker-compose.yml build
```

If nothing here matches, keep the renderer log: it records the stage, the semantic budget, the ground release and the
failing capture. Limits are in [Omniverse status and risks](/explanation/omniverse-status-and-risks); the process
itself is in [Omniverse design](/explanation/omniverse-design).
