# Persistent dev renderer: reload the renderer code without restarting Kit

A cold Kit start is 10-13 minutes (stage open + shader compile) and only one Kit fits in RAM. The dev session keeps ONE Kit
(container `valdrada-kit-dev`) with the static stage open and swaps the renderer *code* and everything the host built on
top of the stage, in seconds. It is for iterating on `valdrada_omni/*.py` and for running checks repeatedly; it is not
acceptance evidence (below).

```
python3 tools/usd/omniverse/kit_session.py start [--port P] [-- kit_host flags]   once; 10-13 min; takes the Kit lock
python3 tools/usd/omniverse/kit_session.py reload [-- kit_host flags]            after editing the code
python3 tools/usd/omniverse/kit_session.py attach --port P                       the renderer joins another core
python3 tools/usd/omniverse/kit_session.py run [--reload] -- <check command>     lock + attach + the check
python3 tools/usd/omniverse/kit_session.py status [--census] | logs [-f] | stop
```

`stop` before any cold-start run (a check without `VALDRADA_KIT_DEV=1`, `run_omniverse.py start`): the dev Kit is a Kit
container, and the cold-start checks wait for the Kit slot to be free.

## What each command does

* **start** waits for the Kit lock and for any other Kit container to exit (`--slot-timeout`), then runs `kit_host.py --dev-session <control dir>` in the container (control dir `/tmp/valdrada-kit-dev-<uid>`,
  override with `$VALDRADA_KIT_CTL`; mounted read-write at the same path) and waits until the host is built. The container runs
  as root by default (the image's way); `--user` runs it as **your uid:gid** instead: one throw-away root container first
  hands the Kit cache volume and `out/spikes` to that uid and deletes root-owned `carb-*` segments in the host's `/dev/shm`
  (a non-root Kit dies with "Failed to create shared memory named carb-RStringInternals-1" on a stale root-owned one), and the
  repository's `entrypoint.sh` takes `HOME` from `$VALDRADA_HOME` (`/tmp/valdrada-home`) because a normal user has no `/root`.
  `--user` is host-tested only (and `import isaacsim` as that user works); no cold start with it has been observed to finish,
  so root stays the default and the 700 control dir below is what keeps other users out. Flags after `--`
  are kit_host's (`-- --aa off`). `--gpu`, `--width/--height`, `--scene`, `--no-actors`, `--instance-label-budget` apply only
  here: a later request that asks for another value is refused with `needs restart`.
* **reload** (the renderer is detached while it runs, nothing is captured meanwhile):
  1. refuses while a capture is in flight, and refuses before changing anything when the flags need a restart, a source does
     not compile, or an overlay names a module that does not exist;
  2. detaches from the core (waiting captures are answered `renderer_exiting`), destroys the capture render product and its
     annotators, puts the **session layer and the root layer back to the snapshot taken right after the stage opened** (every
     prim the host authored goes: `/Sim/*` pools and prims, `/Env`, `/Sun`, `/Moon`, the capture camera; Kit's own `/Render`
     subtree (omni.syntheticdata's pipeline graph) is never touched, the capture product removes its own prim; the night overlay
     sublayer stays composed and is reloaded from disk, because dropping and re-adding it makes Hydra rebuild 4,498 materials,
     ~45 s of the render that follows), puts the carb `/rtx` settings back to
     their post-open values (exposure time, fog, aa, tonemap ... the host's writes), clears the undo stack, drops the old host
     objects and collects them;
  3. re-runs every `valdrada_omni` module that `kit_host` reaches (imports anywhere in the source, lazy ones too) in dependency
     order, leaves first, `__init__` last. The sources are executed from the files again (the repo is mounted live), so an edit
     is picked up at once; `dev_session.py` itself is not part of this (`reload --controller` re-runs it in place);
  4. applies the request's flags and `--env KEY=VALUE`s, runs `kit_host.configure_rtx` and `kit_host.build_host` (the very
     function a cold start runs after the stage opened: look, env, night, pools, capturer, warm-up, Host, client) and starts the
     link. Kit's own RTX values read by `--quality` (high writes nothing) are carried over the reload.

  A failure after step 2 leaves the renderer **detached** (a stand-in is pumped, Kit keeps idling, the half-built host's prims
  and product are removed again), `status` shows `LAST ERROR`, and the next `reload` rebuilds. A refusal changes nothing.
* **attach --port P [--host H]** re-points the running renderer at another core, no code reload, no stage change: stops the
  client, hands every drawn actor back to the pools (`_remove`/`_release`, what the old core's removes would do), clears the
  capturer's cut-test poses and each exposure group's metered EV, builds a new Host and client for the new address. `--ensure`
  (used by the checks' helper) reloads instead when the flags, env or host module differ from the live ones, or when a module
  changed on disk since the last reload.
* **run [--reload] -- CMD**: takes the Kit lock (`flock(2)` on `/tmp/valdrada-kit.lock`, the one `/usr/bin/flock` and the cold
  start use) for the whole check, reloads (`--reload`) or attaches to the port found in CMD (`--port N`, or pass `--port`),
  and runs CMD with `VALDRADA_KIT_DEV=1`, `VALDRADA_KIT_PORT`, `VALDRADA_KIT_CTL` and `VALDRADA_KIT_LOCKED=1`. Pass the check's
  renderer flags as `--renderer-arg=--aa --renderer-arg=off` to make that first step match what the check will ask for.
* **status** shows state, heartbeat, the core address and whether it is connected, the live flags, whether the code on disk is
  newer than what was loaded (`STALE ... -> reload`), the last reload's timings and census, the last error. `--census` runs a
  census in Kit: prim counts per runtime root, `/Render` children, spec counts of both layers, loaded/dirty Sdf layers, live
  instances of the host classes, threads, RSS, GPU memory.
* An edit that is not in the repo yet: `reload --overlay DIR` runs `DIR/<module>.py` in place of the repository's module for that
  reload (copied under the control dir; the next plain reload is back to the repository's files).

## Who may reach it

A request is code that runs in Kit (a reload executes the module sources it names), so the control directory is the only
door and it is shut to everyone but you: `start` creates it with mode 700 (and tightens one of yours that is looser), refuses a
symlink or a directory owned by somebody else, every request is refused host-side unless the directory is a real directory of
yours with no group/other permission, and the Kit side refuses to start on one that is not. Inside Kit a request is accepted
only with an `id` of 12 hex digits (the name of its response file), `overlay` / `controller` sources only from the snapshot
directory `<control dir>/overlay/` (symlinks resolved), and `env` keys only of the form `VALDRADA_*` / `VALDADA_*` (nothing
like `LD_PRELOAD` or `PATH` reaches a subprocess); anything else is a refusal. A request file is created with
`O_CREAT|O_EXCL` (two clients never overwrite each other's), `status --census` takes the lock like every other request, and
the lock file `/tmp/valdrada-kit.lock` is opened read-only (mode 0666 when created) so any user can take it.

A check that calls the helper without `run` (`VALDRADA_KIT_DEV=1` under `flock /tmp/valdrada-kit.lock`) cannot take the lock
its own parent holds: set `VALDRADA_KIT_LOCKED=1` for it, or use `kit_session.py run`. Without that the helper waits at most
`$VALDRADA_KIT_LOCK_TIMEOUT` seconds (default 900) and fails with that explanation.

## Checks

A check that starts its renderer with a container function honours the mechanism by two lines, before `def main(`:

```python
from valdrada_omni import kit_dev  # noqa: E402
kit_dev.install(globals())         # VALDRADA_KIT_DEV=1: the persistent renderer; otherwise nothing changes
```

(`check_actors_parity.py`: `kit_dev.install(globals(), host_module="valdrada_omni.kit_parity_host")`, which also carries the
`VALDRADA_PARITY_*` environment in the request.) With the variable set, `_start_renderer` / `start_renderer` become one
`attach --ensure` request carrying the check's flags, `_wait_kit_slot` is a no-op, `_container_status` / `_container_log_tail`
read the session, and the session container's log is followed into the check's own renderer log file. The check starts its own
core on its own port as before; the renderer connects to it when it comes up. A check that is run against an existing core
(`--attach`, `conformance_api.py`): start the core yourself, `kit_session.py attach --port P`, run the check.

## What a reload does NOT reset

* The SimulationApp: `--gpu`, window size, the Kit process, its extensions' own Python state (omni.replicator orchestrator,
  SyntheticData graphs other than the capture product's, omni.graph), loaded Kit settings outside carb `/rtx` (`/rtx-transient`,
  `/omni/replicator`, `/app` ... except the AA / quality keys `configure_rtx` writes).
* The opened stage (24 tiles, semantic uid budget, label budget, `--scene`) and anything the *stage open* did.
* Compiled shaders, PSO/MDL caches, texture streaming residency, GPU allocator state; Fabric/usdrt internals; the Sdf layer cache
  (prototype layers stay loaded, though never modified). Timing of first captures and tick times are therefore faster than a
  cold start's and not comparable with it.
* Edits made through `os.environ` by the code itself (the request's `--env` values are undone by the next reload).
* An `attach` additionally keeps the env applier's preset/look, the night state, the capture camera and render product and the
  pools' (hidden) prims; it releases actors and resets the capturer's memory, nothing more. Use `reload` for a clean env.

## Measured (2026-12-10, RTX 3090, other jobs sharing the GPU)

| | time |
|---|---|
| cold start (stage open + warm-up render) | 648-1216 s inside Kit (the stage open alone 509 s) |
| `reload` (10 in a row) | 10.0-14.1 s each: teardown 2.1-3.0 s, modules 0.6-0.8 s, build 6.7-9.9 s (mostly the warm-up render) |
| `attach` | 0.06-1.2 s in Kit (about 1 s through the CLI) |

Ten reloads in a row, one `status --census` after each: prim counts under `/Sim /Lights /Env /Sun /Moon /Valdrada /Render /Sky`,
`/Render` children, spec counts of both layers, threads (9) identical to the cold start's every time; the Kit process's GPU memory
6504-6526 MiB (cold 6949 MiB at the first census, flat over the ten), RSS 18.1-18.7 GB flat. `check_pose_change.py` through
`kit_session.py run`: cold-start state 14/14, after a reload (attach path) 14/14, after `run --reload` 13/14 (only the tick-time bar, p50 1.53 s vs 1.5 s, failed);
the 60 capture records of the three runs are identical field by field (ids, rows, areas, plane pixels, uid-table counters).
Old-host retention: Kit keeps the traceback of an exception one of its callbacks raised during a build (omni.kit.property.usd,
`scroll_y_max`), and that traceback's frames hold `build_host`'s locals, i.e. a whole extra Host/Capturer/pool generation. Reload
now clears the finished frames of the host's code and the old parts namespace before the collection; after that the census (all
instance counts, prims, specs, layers, settings, threads) equals the cold start's key for key (`status --census --refs` lists what
holds any extra instance if it ever does not).
Only the tick-time bar (p50 1.5 s) moves with the GPU load of the moment (1.18-1.53 s). Two cold-start runs hours apart differ in 68
plane-pixel fields by a few pixels; the dev session did not add to that.

## Final acceptance runs are cold starts

Everything the session proves is that the code path and the stage state match a cold start's; it cannot prove that a cold start
works (the shader compile, the first render, the warm-up, the stage open all ran once, long ago). Acceptance evidence for a
milestone, parity row or fix is a check run with its own container (`run_omniverse.py start`, or the check without
`VALDRADA_KIT_DEV`) after `kit_session.py stop`. Use the session to get there fast, not instead of it.

## Files

* `kit_session.py` the host CLI; `test_kit_session.py` its host tests (reload order, layer restore, flag planning, the whole
  reload/refusal/failure/attach flow on a real usd-core stage with a fake build, the lock, the checks' helper):
  `cd /tmp && uv run --no-config --no-project --with numpy --with usd-core python tools/usd/omniverse/test_kit_session.py`
* `valdrada_omni/dev_session.py` the in-Kit side (control channel: `request.json` -> `response.<id>.json`, `status.json`, no port)
* `valdrada_omni/kit_dev.py` the checks' helper
* `valdrada_omni/kit_host.py` hook block: `--dev-session DIR`; `main()` is split into `configure_rtx`, `open_scene`,
  `build_host`, `connect_core` (the cold start runs them in that order; the session runs the last three again)
