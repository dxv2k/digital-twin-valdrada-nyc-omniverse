# renderer/tests/

The proof that the renderer works. Two folders, split by what a script needs to run.

| Folder | Needs | Scripts |
|---|---|---|
| `unit/` | nothing but Python (`numpy`, `usd-core`, `node` for the real core): no GPU, no Docker, no Kit; seconds each | `test_run_omniverse.py` and `test_kit_session.py` (the unit tests of `../run_omniverse.py` and `../kit_session.py`); `check_*_host.py` (`actors_parity`, `cull_union`, `env`, `ops`, `outputs`, `pools`, `stream`, `walkers`, `walkers_pool`, `walkers_run`); `check_against_core.py`, `check_ground_classes.py`, `check_unsupported_outputs.py` (a stub renderer on the real headless core) |
| `acceptance/` | the GPU, Docker and an Isaac Sim container, or a core and renderer already up; minutes each | `check_m0.py` .. `check_m3.py`, `check_m1_walkers.py`, `check_outputs_parity.py`, `check_pose_change.py`, `check_step0.py`, `check_actors_parity.py`, `check_stream_e2e.py` (start a real core and a Kit container and assert on the frames); `conformance_api.py`, `conformance_sizes.py` (run against a core and renderer that are already up); `showcase.py`, `showcase_client.py` (the six-view showcase); `kit_dev.py` (lets any check use the persistent dev renderer, `VALDRADA_KIT_DEV=1`) |

Run a script in place: `python renderer/tests/unit/<name>.py` or `python renderer/tests/acceptance/<name>.py`. Every script
puts `renderer/` and `PythonAPI/` on `sys.path` itself and imports its siblings by file name; the three unit scripts that
test an acceptance script's helpers (`check_actors_parity_host.py`, `check_outputs_host.py`, `test_kit_session.py`) also put
`tests/acceptance/` on `sys.path`. The commands, flags and what each proves are in
[How to run the Omniverse checks](../../docs/how-to/run-omniverse-checks.md) and
[the reference](../../docs/reference/omniverse-client.md).
