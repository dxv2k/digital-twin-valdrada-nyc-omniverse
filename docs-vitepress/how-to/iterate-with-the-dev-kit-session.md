---
title: How to iterate with the dev-kit session
kind: how-to
---

# How to iterate with the dev-kit session

A cold Kit start takes 10 to 13 minutes (stage open and shader compile), and only one Kit fits in RAM. The dev session
keeps one Kit running with the static stage open and swaps the renderer *code*, and everything the host built on top of
the stage, in 10 to 14 seconds. Use it to edit `tools/usd/omniverse/valdrada_omni/*.py` and to run a check repeatedly.
It is **not acceptance evidence**: a final run for a milestone, a parity row or a fix is a cold start (see [What a
reload does not reset](#what-a-reload-does-not-reset)).

## Before you start

- The image, the USD export and the GPU as for [Run the Omniverse renderer](/how-to/run-omniverse-renderer).
- No other Kit container: the session is a Kit container (`valdrada-kit-dev`) and holds the Kit lock
  (`/tmp/valdrada-kit.lock`) while it starts. `start` waits for the lock and for other Kit containers to exit.
- A GPU that nothing else uses. A session that has been reloaded many times keeps more GPU memory than a fresh one, and
  one session died of `ERROR_OUT_OF_DEVICE_MEMORY` after 17 reloads on a shared card.

## 1. Start the session once

```bash
python3 tools/usd/omniverse/kit_session.py start [--port P] [-- kit_host flags]
```

This runs `kit_host.py --dev-session <control dir>` in the container and waits until the host is built (10 to 13 min;
control dir `/tmp/valdrada-kit-dev-<uid>`, override with `$VALDRADA_KIT_CTL`). Flags after `--` are `kit_host`'s, for
example `-- --aa off`. `--gpu`, `--width/--height`, `--scene`, `--no-actors` and `--instance-label-budget` apply only here:
a later request for another value is refused with `needs restart`.

## 2. Edit, reload, look

```bash
python3 tools/usd/omniverse/kit_session.py reload [-- kit_host flags]
python3 tools/usd/omniverse/kit_session.py status [--census]
python3 tools/usd/omniverse/kit_session.py logs [-f]
```

A reload detaches the renderer (waiting captures are answered `renderer_exiting`), destroys the capture product, puts
the session and root layers back to the snapshot taken right after the stage opened, restores the carb `/rtx` settings,
re-runs every `valdrada_omni` module `kit_host` reaches, and calls `kit_host.build_host` again, the function a cold start
runs after the stage opened. The sources are read from the repository mounted live, so an edit is picked up at once.

A reload is refused, and changes nothing, while a capture is in flight, when a flag needs a restart, when a source does
not compile, or when an overlay names a module that does not exist. If a reload fails after it started, the renderer is
left `detached`, `status` shows `LAST ERROR`, and the next `reload` rebuilds.

To try an edit that is not in the repository yet, `reload --overlay DIR` runs `DIR/<module>.py` in place of the
repository's module for that reload; the next plain reload is back to the repository's files.

## 3. Run a check against the session

```bash
python3 tools/usd/omniverse/kit_session.py run [--reload] -- <check command>
```

`run` takes the Kit lock for the whole check, reloads (`--reload`) or attaches to the port in the command (`--port N`),
and runs the command with `VALDRADA_KIT_DEV=1`, `VALDRADA_KIT_PORT`, `VALDRADA_KIT_CTL` and `VALDRADA_KIT_LOCKED=1`. Pass
the check's renderer flags as `--renderer-arg=--aa --renderer-arg=off` so the first step matches what the check asks for.

A check honours the session through two lines before `def main(`:

```python
from valdrada_omni import kit_dev  # noqa: E402
kit_dev.install(globals())         # VALDRADA_KIT_DEV=1: the persistent renderer; otherwise nothing changes
```

With the variable set, the check's renderer start becomes one `attach --ensure` request carrying its flags, and the check
starts its own core on its own port as before. `check_m2.py`, `check_m3.py`, `check_outputs_parity.py`,
`check_pose_change.py` and `check_actors_parity.py` do this. For a check run against an existing core (`--attach`,
`conformance_api.py`), start the core yourself, run `kit_session.py attach --port P`, then run the check.

`attach --port P [--host H]` re-points the running renderer at another core without a code reload: it stops the client,
hands every drawn actor back to the pools, clears the capturer's cut-test poses and each exposure group's metered EV,
and builds a new host and client for the new address. Use `reload` when you need a clean environment.

### A degraded session is refused

Until 2026-12-11 every reload after the first left the raster renderer black without any message. The cause was the
`high` quality tier: on every reload `configure_rtx` put six `/rtx` keys (ambient-occlusion min/max samples, indirect
diffuse bounces and fetch samples, reflection bounces and samples per pixel) back to "Kit's own value" by *deleting*
them. At a cold start the keys do not exist yet and the renderer creates them later, so it is harmless; on a reload the
teardown had just restored the stage-open snapshot, where the keys exist, and the delete removed them again. The first
reload still rendered, the second and every later one gave a black raster frame (median luma 0; the path-traced frame
was fine). Everything measured on such a session measured a black renderer: the first conformance weather rows (luma
0.0), the `check_m3` lamp A/B, the night-lens runs. All of those runs are void.

The fix (`DevSession._put_back_open_keys` in `dev_session.py`) writes back every key the stage-open snapshot has and the
tier deleted; the cold-start path in `kit_host.py` is unchanged. A guard now makes the defect visible. After every
`reload` and `attach` the session renders one raster probe frame and compares its prim census with the cold start's. A
black probe frame in the day preset (median luma below 2; a working day frame is 38 to 97), a probe frame that could
not be rendered, or a census that left the cold start's by more than max(8, 10 %) makes the state `degraded`
(`status` prints `HEALTH: DEGRADED (...)`). `run`, `reload` and `attach` then exit 5 with "cold restart needed" and `run`
does not start the check; `--allow-degraded` is only for debugging the session itself, and a result measured with it
is never evidence. A reload re-judges from scratch (it is how a degraded session is cleared); an attach never clears
what a reload found. The probe costs about 0.3 s per attach, and about 12 s for the first attach after a reload with a
core connected (it is the first render of the prototypes the core's `hello` made the pools author). Details:
`tools/usd/omniverse/README_dev_session.md`.

## 4. Stop it before an acceptance run

```bash
python3 tools/usd/omniverse/kit_session.py stop
```

Stop the session before any cold-start run (a check without `VALDRADA_KIT_DEV=1`, or `run_omniverse.py start`): the
cold-start checks wait for the Kit slot to be free.

## What a reload does not reset

- The SimulationApp: `--gpu`, the window size, the Kit process, its extensions' own Python state (the Replicator
  orchestrator, SyntheticData graphs other than the capture product's, omni.graph) and Kit settings outside carb `/rtx`.
- The opened stage (24 tiles, the semantic uid budget, the label budget, `--scene`) and anything the stage open did.
- Compiled shaders, PSO and MDL caches, texture streaming residency, GPU allocator state, Fabric internals and the Sdf
  layer cache. First-capture times and tick times are therefore faster than a cold start's and not comparable with it.
- An `attach` also keeps the env applier's preset and look, the night state, the capture camera and product and the
  pools' hidden prims.

A session shows that the code path and the stage state match a cold start's. It cannot show that a cold start works:
the shader compile, the first render, the warm-up and the stage open ran once, long ago. Acceptance evidence is a check
run with its own container after `kit_session.py stop`; a run on a session whose status is not `degraded` is functional
evidence only. The 2026-12-11 results on the final code (`check_m3.py`, `conformance_api.py`, the Unreal gates, the
actor checks) are of that second kind: see [what was measured where](/explanation/omniverse-status-and-risks#evidence-on-the-final-code).

## Measured

On one RTX 3090 that other jobs shared, in one session:

| Step | Time |
|---|---|
| Cold start (stage open plus warm-up render) | 648 s inside Kit (711 s wall); an earlier start took 1,216 s |
| `reload`, 10 in a row | 10.0 to 14.1 s each: teardown 2.1 to 3.0 s, modules 0.6 to 0.8 s, build 6.7 to 9.9 s |
| `attach` | 0.06 to 1.2 s in Kit, about 1 s through the CLI |

Over the ten reloads the prim counts, the `/Render` children, the spec counts and the thread count matched the cold
start's after every reload, the Kit process held 6,504 to 6,526 MiB of GPU memory and its RSS stayed at 18.1 to 18.7 GB.
`check_pose_change.py` through `run` passed 14/14 in the cold state and after a reload, and 13/14 after `run --reload`
(only the 1.5 s tick bar, p50 1.53 s). A reload that raised in a Kit callback once kept a whole extra host alive through
the callback's traceback; reload now clears those frames, and two reloads after that fix showed the census equal to the
cold start's, key for key (that fix was not re-run through the full ten-reload loop).

After the black-raster fix (2026-12-11, default flags, a core on :2470) a cold start of 807 s inside Kit followed by five
reloads gave a probe median luma of 97.0 for the cold start and 96.0, 95.0, 95.0, 95.0 and 95.0 for the reloads (0.98 to
0.99 of the cold start's), the same `/Sim` prim count before the link (4) and the same `rtx_settings` count every
time. Before the fix, reload 2 and every later one gave a median of 0.0 and `reload` exited 5. Only one measurement
series was made after the fix; the cold-start `--quality-flag` A/B path in `kit_host.py` (`high`, another tier, `high`
on a live renderer) runs the same key delete and was neither changed nor tested.

## Files

- `tools/usd/omniverse/kit_session.py`: the host CLI. `tools/usd/omniverse/test_kit_session.py` holds its host tests
  (65 checks, including the health guard, its refusals and the key put-back; run with `cd /tmp && uv run --no-config
  --no-project --with numpy --with usd-core python tools/usd/omniverse/test_kit_session.py`).
- `valdrada_omni/dev_session.py`: the in-Kit side; the control channel is files (`request.json`,
  `response.<id>.json`, `status.json`), no network port.
- `valdrada_omni/kit_dev.py`: the checks' helper.
- `valdrada_omni/kit_host.py`: the `--dev-session DIR` hook; `main()` is split into `configure_rtx`, `open_scene`,
  `build_host` and `connect_core`.

Related: [Run the Omniverse checks](/how-to/run-omniverse-checks), [Fix Kit hangs or
crashes](/how-to/fix-kit-hangs-or-crashes) and the [Omniverse status page](/explanation/omniverse-status-and-risks).
