# renderer/checks/

The proof that the renderer works. `check_m0.py` .. `check_m3.py`, `check_outputs_parity.py`, `check_pose_change.py`,
`check_step0.py`, `check_actors_parity.py`, `check_m1_walkers.py` start a real core and a Kit container and assert on the
frames (GPU, Docker, minutes); `check_*_host.py`, `check_against_core.py`, `check_ground_classes.py`,
`check_unsupported_outputs.py` and `check_walkers_host.py` need no Kit (a stub renderer or an in-memory `usd-core` stage);
`conformance_*.py` run against a core and renderer that are already up; `showcase.py` and `showcase_client.py` build the
six-view showcase; `kit_dev.py` lets any check use the persistent dev renderer (`VALDRADA_KIT_DEV=1`); `test_run_omniverse.py`
and `test_kit_session.py` are the unit tests of `../run_omniverse.py` and `../kit_session.py` (they stay here, with the
other scripts you run by hand, and run with `python renderer/checks/test_*.py`). Every script puts `renderer/` and
`PythonAPI/` on `sys.path` itself and imports its siblings by file name, so run it as `python renderer/checks/<name>.py`;
the commands, flags and what each proves are in [How to run the Omniverse checks](../../docs/how-to/run-omniverse-checks.md)
and [the reference](../../docs/reference/omniverse-client.md).
