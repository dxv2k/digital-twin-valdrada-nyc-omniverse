---
title: How to iterate with the dev-kit session
kind: how-to
---

# How to iterate with the dev-kit session

Goal: edit the renderer code in `tools/usd/omniverse/valdrada_omni/*.py` and run a check after each edit without paying
Kit's cold start (648 to 1,216 s inside Kit, see [Measured](#measured)) every time. `tools/usd/omniverse/kit_session.py` starts one Kit container
(`valdrada-kit-dev`) that keeps the static stage open, and a `reload` throws away what the renderer built on top of the
stage, re-reads the Python sources and builds it again in 10 to 14 seconds. A session is not acceptance evidence: a final
run for a milestone, a parity row or a fix is a cold start (see [What a reload does not reset](#what-a-reload-does-not-reset)).

```mermaid
sequenceDiagram
  participant You as kit_session.py (host)
  participant Ctl as control dir /tmp/valdrada-kit-dev-UID
  participant Kit as Kit container (dev_session.py)
  participant Core as core (node)
  You->>Kit: start: docker run, kit_host.py --dev-session DIR
  Kit-->>Core: renderer attaches
  You->>Ctl: reload: write request.json
  Kit->>Kit: detach, restore stage snapshot, re-run valdrada_omni modules
  Kit->>Kit: kit_host.build_host(), probe frame, census
  Kit-->>Ctl: response.ID.json (health ok or degraded)
  Kit-->>Core: renderer attaches again
  You->>Core: run -- check (the check talks to its own core)
```

The control channel is plain files in the control directory (`request.json`, `response.<id>.json`, `status.json`); there is
no network port.

## Before you start

- The image, the USD export and the GPU as for [Run the Omniverse renderer](/how-to/run-omniverse-renderer).
- No other Kit container. The session is a Kit container and holds the Kit lock (`/tmp/valdrada-kit.lock`) while it
  starts. `start` waits for the lock and for other Kit containers to exit (`--slot-timeout`, default 7200 s).
- A GPU that nothing else uses. A session that has been reloaded many times keeps more GPU memory than a fresh one; one
  session died of `ERROR_OUT_OF_DEVICE_MEMORY` after 17 reloads on a shared card.

## 1. Start the session once

```bash
python3 tools/usd/omniverse/kit_session.py start [--port P] [-- kit_host flags]
```

It runs `kit_host.py --dev-session <control dir>` in the container and returns when the host is built (the cold start of [Measured](#measured): 648 to 1,216 s).
The control directory is `/tmp/valdrada-kit-dev-<uid>`, or `$VALDRADA_KIT_CTL`. Flags after `--` are `kit_host`'s, for
example `-- --aa off`. These options apply only at start: `--gpu`, `--width`, `--height`, `--scene`, `--no-actors`,
`--instance-label-budget` (and `--stream`). A later `reload` that asks for a different value is refused with `needs restart`.

## 2. Edit, reload, look

```bash
python3 tools/usd/omniverse/kit_session.py reload [-- kit_host flags]
python3 tools/usd/omniverse/kit_session.py status [--census]
python3 tools/usd/omniverse/kit_session.py logs [-f]
```

A reload does these steps in Kit, in this order:

1. Detach the renderer from the core. Captures that are waiting are answered `renderer_exiting`.
2. Destroy the capture render product.
3. Put the session layer and the root layer back to the snapshot taken right after the stage opened, and restore the carb
   `/rtx` settings to their post-open values.
4. Run every `valdrada_omni` module that `kit_host` reaches again from its file; the repository is mounted live, so an edit
   is used at once.
5. Call `kit_host.build_host`, the function a cold start calls after the stage has opened.
6. Render one raster probe frame and compare the prim counts with the cold start's (the health guard, below).

A reload is refused, and changes nothing, in these cases: a capture is in flight, a flag needs a restart, a source does not
compile, or an overlay names a module that does not exist. If a reload fails after step 1, the renderer stays `detached`,
`status` prints `LAST ERROR`, and the next `reload` builds it again.

To try an edit that is not in the repository yet, `reload --overlay DIR` runs `DIR/<module>.py` in place of the
repository's module for that reload. The next plain reload uses the repository's files again.

## 3. Run a check against the session

```bash
python3 tools/usd/omniverse/kit_session.py run [--reload] -- <check command>
```

`run` holds the Kit lock for the whole check, reloads (`--reload`) or attaches to the port in the command (`--port N`),
and starts the command with `VALDRADA_KIT_DEV=1`, `VALDRADA_KIT_PORT`, `VALDRADA_KIT_CTL` and `VALDRADA_KIT_LOCKED=1`. Pass
the check's renderer flags as `--renderer-arg=--aa --renderer-arg=off` so the first step matches what the check asks for.

A check opts in with two lines before `def main(`:

```python
from valdrada_omni import kit_dev  # noqa: E402
kit_dev.install(globals())         # VALDRADA_KIT_DEV=1: use the persistent renderer; otherwise nothing changes
```

With the variable set, the check's renderer start becomes one `attach --ensure` request carrying its flags (it reloads
instead when the flags differ or a module changed on disk), and the check starts its own core on its own port as before.
`check_m2.py`, `check_m3.py`, `check_outputs_parity.py`, `check_pose_change.py` and `check_actors_parity.py` do this. For a
check that runs against an existing core (`--attach`, `conformance_api.py`), start the core yourself, run
`kit_session.py attach --port P`, then run the check.

`attach --port P [--host H]` points the running renderer at another core without a code reload. It stops the client,
hands every drawn actor back to the pools, clears the capturer's cut-test poses and each exposure group's metered EV, and
builds a new host and client for the new address. Use `reload` when you need a clean environment.

### A degraded session is refused

After every `reload` and `attach` the session renders one raster probe frame and compares the prim counts of its runtime
roots with the cold start's. The state becomes `degraded` when one of these holds:

| Test | Threshold | Source |
|---|---|---|
| median luma of the probe frame in the day preset | below 2 (a working day frame is about 38 to 97) | `PROBE_BLACK_MEDIAN` in `dev_session.py` |
| the probe frame cannot be rendered | any failure | `dev_session.py` |
| prim count of a root differs from the cold start's | more than max(8, 10 %) | `PRIM_TOL_ABS`, `PRIM_TOL_REL` |

`status` then prints `HEALTH: DEGRADED (...)`, and `run`, `reload` and `attach` exit 5 with "cold restart needed"; `run`
does not start the check. `--allow-degraded` exists only to debug the session itself; a result measured with it is never
evidence. A reload judges from scratch, which is how a degraded session is cleared; an attach never clears what a reload
found. The probe costs about 0.3 s per attach, and about 12 s for the first attach after a reload with a core connected,
because it is the first render of the prototypes the core's `hello` made the pools author.

A session reloaded before 2026-12-11 rendered black raster frames from its second reload on (median luma 0), and results
measured on such a session are void. The fix is `DevSession._put_back_open_keys` in `dev_session.py`. Details:
`tools/usd/omniverse/README_dev_session.md`.

## 4. Stop it before an acceptance run

```bash
python3 tools/usd/omniverse/kit_session.py stop
```

Stop the session before any cold-start run (a check without `VALDRADA_KIT_DEV=1`, or `run_omniverse.py`). The cold-start
checks wait for the Kit slot to be free.

## What a reload does not reset

| Kept across a reload | Consequence |
|---|---|
| the SimulationApp: `--gpu`, window size, the Kit process, extension state (Replicator orchestrator, SyntheticData graphs other than the capture product's, omni.graph), Kit settings outside carb `/rtx` | changing them needs `stop` and `start` |
| the opened stage: 24 tiles, the semantic uid budget, the label budget, `--scene` | same |
| compiled shaders, PSO and MDL caches, texture residency, GPU allocator state, Fabric internals, the Sdf layer cache | first-capture times and tick times are faster than a cold start's and not comparable with it |
| after an `attach` also: the env applier's preset and look, the night state, the capture camera and product, the pools' hidden prims | use `reload` for a clean environment |

A session shows that the code path and the stage state match a cold start's. It cannot show that a cold start works: the
shader compile, the first render, the warm-up and the stage open ran once, long ago. For acceptance run the check in its
own container after `kit_session.py stop` (a check without `VALDRADA_KIT_DEV=1`, or `run_omniverse.py`); a run on a session
whose status is not `degraded` is functional evidence only (see [what was measured
where](/explanation/omniverse-status-and-risks#evidence-on-the-final-code)).

## Measured

One RTX 3090 that other jobs shared; figures from `tools/usd/omniverse/README_dev_session.md`.

| Step | Time |
|---|---|
| cold start (stage open plus warm-up render) | 648 to 1,216 s inside Kit (the stage open alone 509 s) |
| `reload`, 10 in a row | 10.0 to 14.1 s each: teardown 2.1 to 3.0 s, modules 0.6 to 0.8 s, build 6.7 to 9.9 s |
| `attach` | 0.06 to 1.2 s in Kit, about 1 s through the CLI |

Over the ten reloads the prim counts, the `/Render` children, the spec counts and the thread count matched the cold start's
after every reload. The Kit process held 6,504 to 6,526 MiB of GPU memory and its resident memory stayed at 18.1 to
18.7 GB. `check_pose_change.py` through `run` passed 14/14 in the cold state and after a reload, and 13/14 after
`run --reload` (only the 1.5 s tick bar failed, p50 1.53 s).

After the black-raster fix (2026-12-11, default flags, a core on :2470), a cold start of 807 s inside Kit followed by five
reloads gave a probe median luma of 97.0 for the cold start and 96.0, 95.0, 95.0, 95.0 and 95.0 for the reloads, the same
`/Sim` prim count before the link (4) and the same `rtx_settings` count each time. Before the fix, reload 2 and every later
one gave a median of 0.0 and `reload` exited 5. This is one measurement series. The cold-start `--quality-flag` A/B path in
`kit_host.py` (`high`, another tier, `high` on a live renderer) runs the same key delete and was neither changed nor tested.

## If it fails

| Symptom | Cause | Fix |
|---|---|---|
| `reload` answers `needs restart` | a start-only flag changed (`--gpu`, `--width`, `--height`, `--scene`, `--no-actors`, `--instance-label-budget`, `--stream`) | `kit_session.py stop`, then `start` with the new flag |
| exit 3, nothing changed | a capture is in flight, a source does not compile, or an overlay names a module that does not exist | wait for the capture or fix the source, then run it again |
| exit 4 | no session is running | `kit_session.py start` |
| exit 5, "cold restart needed" | the health guard found a black probe frame or other prim counts | `reload` judges again; if it stays degraded, `stop` and `start` |
| `status` prints `LAST ERROR` and the renderer is `detached` | a reload failed after step 1 | fix the cause in `logs`, run `reload` again |
| exit 1, "the Kit container died" | Kit crashed, for example `ERROR_OUT_OF_DEVICE_MEMORY` after many reloads on a shared GPU | `docker logs valdrada-kit-dev`, then `stop` and `start` |
| exit 2 | a usage error, for example `run` without a command after `--`, or `attach` without `--port` | read the message |

## Files

| File | Role |
|---|---|
| `tools/usd/omniverse/kit_session.py` | the host-side CLI (`start`, `reload`, `attach`, `run`, `status`, `logs`, `stop`) |
| `tools/usd/omniverse/test_kit_session.py` | its host tests (65 tests); run with `cd /tmp && uv run --no-config --no-project --with numpy --with usd-core python tools/usd/omniverse/test_kit_session.py` |
| `valdrada_omni/dev_session.py` | the in-Kit side that executes requests |
| `valdrada_omni/kit_dev.py` | the helper that checks call (`kit_dev.install`) |
| `valdrada_omni/kit_host.py` | the `--dev-session DIR` option; `main()` is split into `configure_rtx`, `open_scene`, `build_host` and `connect_core` |

Related: [Run the Omniverse checks](/how-to/run-omniverse-checks), [Fix Kit hangs or
crashes](/how-to/fix-kit-hangs-or-crashes) and the [Omniverse status page](/explanation/omniverse-status-and-risks).
