---
title: How to fix Kit hangs or crashes
kind: how-to
---

# How to fix Kit hangs or crashes

Start with `tools/usd/omniverse/run_omniverse.py --status` (what runs, whether the renderer is attached) and its exit code: 2
means it refused to start and printed the fix, 1 means the container died and it printed the cause and the last log lines
([Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer#if-it-does-not-work) has the table). `--stop`
keeps the container's log as `renderer-<time>.log` in `$TMPDIR/valdrada-omniverse-<uid>/` (`/tmp/valdrada-omniverse-1000/`
for user 1000). The sections below are for what it cannot name.

Most of these are not bugs in the client: Kit compiles for minutes on a cold cache, two Kit processes make the machine
unusable, and a bad stage path or a missing export kills the process before it ever connects. Work through the
symptom you have.

![Eight failure modes mapped from the symptom to its cause and the command or setting that fixes it](/diagrams/howto-hb-kit-decision.svg)

*The decision table this page expands. The two most common rows are the cold-cache compile — black viewport, high CPU,
idle GPU — and a container that exits before `render.hello`: read `docker logs` and match the line below.*

## The viewport stays black at 0 FPS

Kit is compiling shaders into the cache volume. On a cold cache the first frame takes **5 to 10 minutes**, and the
process shows high CPU with the GPU idle; that is compilation, not a hang. Later starts reuse the `omni-cache` volume
(container) or `$OMNI_DIR/.ov/cache` (host install). Let it finish once and do not restart it.

![Timeline from container start to the ready line: 12 s app, 30 s parse, stage open at 9:51, warm-up 13.4 s, ready at 10:05](/diagrams/howto-hb-kit-timeline.svg)

*The measured cold start from `out/spikes/m0/renderer.log`: `SimulationApp` 12.0 s, parse 17.5 s, `stage open after
579.0 s` while assets load, a 13,423 ms warm-up render, then `renderer : ready`. The log lines are the ones to watch;
if they stop advancing, wait, and do not restart the container.*

If it never leaves 0 FPS and the log shows `Failed to initialize rtx::psodb::Context`, Kit's cache path is unwritable:

- Container: `entrypoint.sh` writes `/opt/ov/config/omniverse.toml` and exports `OMNI_CONFIG_PATH`; make sure the
  `omni-cache` volume is mounted at `/opt/ov`.
- Host install: `install.sh` wrote `$OMNI_DIR/omniverse-config/omniverse.toml` and `launch.sh` points
  `OMNI_CONFIG_PATH` at it. Rerun `install.sh` if that directory was deleted.

## The renderer container exits instead of connecting

The check reports `FATAL: renderer container is 'exited'; log tail: …`. Read `docker logs <name>`; these are the
documented causes:

- `(MISSING; run tools/usd/compose_scene.py first)` from the stage line, then a traceback: `out/usd/scene.usda` does
  not exist (or the `--scene` path is wrong inside the mount). Build the exports: [Export the city to
  USD](/how-to/export-usd).
- `FileNotFoundError` for `out/usd/vehicles/vehicles.json` or `out/usd/walkers/manifest.json`: the live prototypes
  were never exported. Run `vehicles_to_usd.py` and `walkers_to_usd.py`, or start with `--no-actors` to skip both pools
  (`--no-walkers` skips only the walkers).
- `Omniverse Kit cannot be run as the root user`: the container needs `OMNI_KIT_ALLOW_ROOT=1`. The compose service
  sets it; a hand-written `docker run` must pass it.
- `ImportError: libgomp.so.1` or another missing library: the image is incomplete. Rebuild it:
  `docker compose -f tools/usd/omniverse/docker/docker-compose.yml build`.
- On the viewing path, `entrypoint: scene not found: …` means the same missing stage, caught one step earlier.

A container that is still `running` but has not sent `render.hello` after several minutes is the cold-cache case
above, not a crash. The check waits up to `--renderer-timeout` (3,600 s by default).

## The whole machine becomes unusably slow

More than one Kit/Isaac process is running. Stop the extra one (`docker ps`, then `docker stop <name>`); the checks
serialise themselves and log `waiting: Kit container(s) running: …`, for up to 2,400 s. Run one Kit process at a
time.

## A check never gets a renderer

- Confirm the image exists: `docker images valdrada-omniverse:4.5.0`. The check stops with
  `FATAL: docker image valdrada-omniverse:4.5.0 not found (build tools/usd/omniverse/docker)`.
- Confirm a free port. The check stops with
  `FATAL: something already listens on 127.0.0.1:<port>; refusing to start a second core`; pass `--port` or stop the
  other process. See [Fix port and uv errors](/how-to/fix-port-and-uv-errors).
- A cold cache can approach the 3,600 s renderer timeout on the full stage: pre-warm Kit once (start it, let the first
  frame render, stop it) or raise `--renderer-timeout`.

## Ctrl-C does not end the process

`kit_host.py` handles SIGINT/SIGTERM, answers waiting captures with `renderer_exiting`, gives Kit's native teardown
15 s and then calls `os._exit(0)`, because Kit's shutdown can deadlock. If the container is still there:

```bash
docker stop <name>          # SIGTERM, then Docker's grace period
docker rm -f <name>         # last resort
```

A check killed mid-run leaves its container and core behind; clean up with the names it used (`m0host`, `m1host`,
`m1walkers`) and `pgrep -af "tools/core/serve.mjs"`.

## The image build fails

`Unable to connect to archive.ubuntu.com` means the default Ubuntu mirrors are unreachable from your network. The
build already falls back to `mirrors.edge.kernel.org`; choose another mirror explicitly:

```bash
APT_MIRROR=https://<mirror>/ubuntu \
  docker compose -f tools/usd/omniverse/docker/docker-compose.yml build
```

## Requests fail with ERR_NETWORK_CHANGED

A crash-looping Docker container is creating and deleting network interfaces. Find it (`docker ps -a`) and stop it.
This was documented for the web client and is not reproduced in the Omniverse path; treat it as the usual cause when
it appears.

If none of this matches, the renderer log is the evidence to keep: it records the stage, the semantic budget, the
ground release and the failing capture. What the limits are is [Omniverse status and
risks](/explanation/omniverse-status-and-risks); the process's own behaviour is [Omniverse
design](/explanation/omniverse-design).
