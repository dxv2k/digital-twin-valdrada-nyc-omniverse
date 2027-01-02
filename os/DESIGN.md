# Spatial OS, implementation after AIOS (`os/`, package `sos`)

Owner (2027-01-02, verbatim): "after this, base on that, create os folder and proceed your own implelentation,
connect iwth omnivere, benchmark, shoot demo ... feels free to use all gpu, orchestrate more opus5.6 and sonnet 5.6".

Design it implements: deck `docs/spatialos/slides/design.tex` (built PDF `spatialos-design.pdf`, commit 1c55a1b),
design note `/mnt/es3/Nvidia_Omniverse/valdrada/workspaces/spatialos-aios-design.md` (sections 1b, 2, 2b, 3, 4),
AIOS paper `/mnt/es3/Nvidia_Omniverse/valdrada/workspaces/spatialos-papers/pdf/Mei2025-AIOS-LLM-Agent-Operating-System.pdf`.
Owner's architecture: real world ↔ **sampler** ↔ **OS with the digital twin inside** ↔ system calls ↔ applications;
real2sim and sim2real run continuously. Muxer: scheduler decides, reservation table enforces; sensors are multiplexed too.

Branch `dxv2k/spatialos-os` (= `dxv2k/spatialos-nyc` + merged `dxv2k/spatialos-jupedsim`). Worktree
`/mnt/es3/Nvidia_Omniverse/valdrada/workspaces/spatialos-os`. Python: `uv run` (uv.toml cache on ES.3; `uv sync --python 3.13`;
crowd needs `uv run --group crowd`). Old runs (read-only): `/mnt/es3/Nvidia_Omniverse/valdrada/workspaces/spatialos-nyc/runs/`.

## 0. Rules for every worker

- `os/` is new code. Reuse the PoC in `spatialos/` as a library (space table, grid, route planner, world, actors,
  evaluator, crowd, isaac bridge, demo_video tools). Do **not** edit files under `spatialos/`, `tools/`, `configs/`
  except where your slice below names it; put new config in `os/configs/`.
- Each file has one owner (section 3). Need something in another slice's file: message that worker; never edit it.
- Words in code comments, docs and reports: reservation (not claim), cell (not voxel), time step (not tick) where you
  write new text; existing identifiers stay.
- Tests: `os/tests/` (pytest). Each slice adds tests for its behaviour; run only your own tests while working.
  CPU: at most 6 parallel simulation processes in total across all workers; a sweep uses `--jobs` ≤ 4.
- GPU and Omniverse: only slice W6 starts Isaac Sim / Kit (one Kit process on the host at a time, RTX 3090 = GPU 1).
  Others use CPU only.
- Never claim a result you did not run. Every number in a report names the file it came from.
- Commit nothing; the lead (General) commits. Report: files, commands run, results, open problems.

## 1. Layers and packages

```
applications ── sos.sdk (Query/Response, transports) ── sos.adapters (libspace, MAVLink, F3548, Open-RMF)
                          │ system calls
sos.kernel.SpatialOS: syscall records → sos.scheduler (one queue per module, policies) → modules:
   space core (sos.core: wraps spatialos.kernel.Kernel = reservation table + failure monitor + tracks)
   context (sos.managers.context) · memory (sos.managers.memory) · storage (sos.managers.storage)
   device (sos.managers.device) · access (sos.managers.access) · simulate (sos.twin)
   digital twin (sos.twin): state of the city with error; corrected by samples every step (real2sim)
                          │ samples in                         │ decisions out (sim2real: grants, signals)
sos.sampler: analog → digital; sources: radar, UAV reports, count stations, cameras
                          │
real world = simulation (spatialos world + JuPedSim crowd), later Omniverse/Isaac (sos.omni)
```

## 2. Contracts (W1 publishes the exact code API in section 5 within its first milestone)

```python
# sos/queries.py  (AIOS App. B.1: one query class per module, one response class)
KINDS = ("space", "state", "storage", "device", "simulate", "access")
@dataclass class Query:    kind: str; op: str; args: dict; agent: int; vendor: int = 0
@dataclass class Response: status: int  # 0 ok, negative errno (spatialos.kernel.errno values; ETIME=62 for time limit)
                           result: Any; signals: int = 0; waited_steps: int = 0

# sos/syscall.py  (AIOS App. A.1: one record per call)
@dataclass class SysCall:  id: int; query: Query; status: str  # "queued" | "running" | "done" | "failed"
                           created_step: int; start_step: int | None; end_step: int | None
                           created_wall: float; start_wall: float | None; end_wall: float | None
                           time_limit_steps: int | None; response: Response | None

# space ops: reserve(route|volumes, flags, wait: bool, latest_start) -> rid ; release(rid, from_step) ; check(volumes)
#            hold() ; query(rid) -> state and granted start
# state ops: read(name, region) ; report(kind, payload) ; estimate(place, time, quantity) -> (value, error)
# storage ops: write, retrieve(region, t0, t1), rollback(name, version), mount(vendor), share(item, vendor), checkpoint
# device ops: register(desc), call(device, params), dock(station), undock
# simulate ops: estimate(place, t, quantity), run(questions) -> estimates with error ; fork: not built (-ENOSYS)
```

Space semantics (the change that matters for RQ1): a `reserve` with `wait=True` that conflicts is **not** rejected.
It stays in the space queue; at each time step the scheduler serves the queue in policy order and the space core
searches the **earliest free start** of the same route (shift over the conflicting intervals, not fixed retries)
up to `latest_start`; the grant returns the shift. Past `latest_start` or `time_limit_steps` → `-ETIME` (counted).
Policies: `fifo`, `counter` (port of `spatialos.kernel.scheduler.CounterScheduler`), `rr` (at most one decision per
agent per round, AIOS 3.3), `rr_slice` (W3: grant on contested cells is a time slice with exit + reserved holding place).

Sampler contract (`sos/sampler/sample.py`): `Sample(place: (x, y, z) | cell id | count-line id, t: float,
quantity: str, value: float, error: float, source: str)`; `Sampler.collect(now) -> list[Sample]`.
Twin contract (`sos/twin/`): `Twin.assimilate(samples)`, `Twin.estimate(place, t, quantity) -> (value, error)`.

## 3. Slices and owners

| Slice | Worker (model) | Owns | Starts |
|---|---|---|---|
| W1 core | OsCore (Opus 5.6) | `os/sos/__init__.py, queries.py, syscall.py, kernel.py, scheduler.py, core.py, run.py, sdk/, adapters/libspace.py`, `os/configs/`, `os/tests/test_core*.py`, pyproject/pytest paths | now |
| W2 sense | OsSense (Opus 5.6) | `os/sos/sampler/, twin/, bench/attention.py`, `os/tests/test_sense*.py` | now |
| W5 io | OsIO (Sonnet 5.6) | `os/sos/managers/storage.py, adapters/mavlink.py, f3548.py, openrmf.py`, `os/tests/test_io*.py` | now |
| W6 omni | OsOmni (Opus 5.6) | `os/sos/omni/`, `os/film/`, may add `tools/demo_video/os_*.py` | now (study + storyboard), shoot after runs |
| W3 managers | OsManagers (Opus 5.6) | `os/sos/managers/context.py, memory.py, device.py, access.py`, policy `rr_slice` in `os/sos/policies_slice.py`, `os/tests/test_managers*.py` | after W1 milestone 1 |
| W4 bench | OsBench (Sonnet 5.6) | `os/sos/bench/uav.py, sweep.py, report.py`, `os/reports/` | after W1 milestone 1 |

## 4. Evaluation (what the benchmark must produce, `os/reports/`)

| RQ | UAV traffic | Human attention |
|---|---|---|
| RQ1 effectiveness | trips completed, losses of separation (spatialos evaluator), without OS (PoC condition B) vs with OS (fifo, counter, rr), same scenarios (s_small, s1k, NYC s1k) and seeds; PoC condition D as the reject-and-retry baseline | error at held-out count places vs number of sampled places (2, 4, 8, 12, 16) and with cameras |
| RQ2 efficiency | trips per hour, system calls per second, wait request → grant (mean, p90); ablation none / fifo / counter / rr / rr_slice; multiplexing: one height / heights / shared cells | samples per second, time from sample to corrected estimate |
| RQ3 scalability | 250, 500, 1,000, 2,000, 5,000, 10,000 UAVs: wall time per step, mean wait, total time | 2 to 16 places, cameras; 1,700 to 10,000 people |
| switch check | a preempted trip keeps route and goal, only later (W3) | – |

## 5. Published API (OsCore; milestone 1)

Run from the repository root with `uv run …` (the package `sos` is installed from `os/pyproject.toml` in editable form).

### 5.1 Conventions

- Space: metres, east-north-up, origin = south-west ground corner of the grid, z up. Cell = (ix, iy, iz), `spatialos.grid.Grid`.
- Time: integer steps, 1 step = `cfg.time.tick_s` = 1.0 s. All steps in calls are absolute (`os.now` = current step).
- Volumes: `(N, 5)` integers `ix, iy, iz, t0, t1`, half-open `[t0, t1)`. Lists or numpy arrays.
- Status: 0 or a negative errno: `-EBUSY` 16, `-ETIME` 62, `-ECANCELED` 125, `-EINVAL` 22, `-EBADF` 9, `-EAGAIN` 11, `-ENOSYS` 38,
  `-ENOENT` 2, `-EPERM` 1, `-EACCES` 13 (`spatialos.kernel.errno`, `sos.queries.ETIME/ECANCELED`).
- Only connected agents may call: a number that never connected, has ended, or is the PoC kernel's own (1) gets `-EPERM`. The vendor is the one given at
  `connect`, whatever a later message says. An agent that names none gets a vendor of its own, 2^31 + its number, which nobody can name (names: 1 to 2^31 - 1).
  In process, calls without an agent (0) are the program's own and act as the operator, vendor 0, unless an access manager is mounted.
- An agent is silent for more than `kernel.link_timeout` (5) steps ⇒ lost: the OS closes space around it. Send `report` in every step; any other
  call and `poll` count as a sign of life too, so a caller waiting for its answer is not lost.
- One agent = one vehicle. An agent's reservations do not conflict with each other: where they overlap the newer one takes the
  cells from the older one. A fleet program that reserves for several vehicles connects one agent per vehicle (same `vendor`).

### 5.2 SDK (`sos.sdk`)

```python
from sos.sdk import Client, InProcess, Http, serve, Query, Response

c = Client(InProcess(os), vendor=1)               # or Client(Http("http://127.0.0.1:8765"), vendor=1)
c.connect() -> int                                # agent id > 0 (then c.agent), or -errno
c.now() -> int
c.reserve(volumes=None, route=None, flags=0, wait=True, latest_start=None, time_limit_steps=None) -> int   # call id
c.poll(call_id) -> Response | None                # the answer once, None while queued; KeyError: unknown or fetched before
c.cancel(call_id) -> Response                     # takes back a queued reservation; its poll then gives -ECANCELED
c.release(rid, from_step=None) -> Response
c.check(volumes) -> Response                      # 0, or -EBUSY with result {"conflicts": [[vid, t0, t1], ...]}
c.query(rid) -> Response                          # {"state", "cells", "start", "end"}
c.hold() -> Response                              # {"rid"}: the cell the agent is in now, until released
c.report(kind, payload) -> Response               # "self": [x, y, z, vx, vy, vz, step]; "detection": [[x, y, z], ...]
c.estimate(place, t, quantity) -> Response        # (value, error), from the twin
c.end(code=0) -> Response
c.submit(Query) -> int ; c.call(Query) -> Response     # everything else; Client fills in agent and vendor
```

Both transports mean the same by every call. `submit` queues. `poll` gives the answer once. `call` is for what can be answered without a step:
a call its module cannot serve now (a device in use) is taken back with `-EAGAIN`, and a reservation raises `ValueError`, because `step()` decides
those. Only `Http` has `wait(call_id) -> Response`, which blocks until the answer is there; in process the caller is who steps the OS.

Every argument is checked when the call is made: a bad one gives `-EINVAL` with the reason as `result`, and nothing is queued. A module that raises
fails that call only (`-EINVAL` for a wrong argument, `-EIO` for anything else, with a traceback in the log `sos`), never the step. `start` from outside is ignored.

`reserve` takes exactly one of `volumes` and `route = {"points": [[x, y, z], ...], "depart": step, "speed": m/s (optional)}`.
Two points: pad to pad, the planner climbs, cruises on the layer of the heading and descends. More points: consecutive legs,
each purely vertical or purely horizontal. No way around a building, a point outside the city, a departure in the past: `-EINVAL`.
Answer: `result = {"rid", "shift", "start", "end"}`; `shift` = steps later than asked, `start` = granted departure
(`depart + shift`; for `volumes` the first t0), `end` = last t1. `flags`: `CLAIM_EMERGENCY` 1 (served first, never waits).

Server: `server = serve(os, host="127.0.0.1", port=0)`, `server.url`, `server.step()` instead of `os.step()`,
`with server.lock:` around other uses of the OS. Stand-alone: `python -m sos.sdk.server --scenario s_small --port 8765`.
HTTP: `POST /submit | /call` with JSON `{"kind", "op", "args", "agent", "token", "time_limit_steps" (submit)}`, `/poll | /wait` with `{"call", "token"}`, `/now`.
`connect` (with `/call`) returns a secret `token`; every later call and poll of that agent must show it, else `-EPERM` (`submit`: 400, `poll`: 404). `Http` does
this by itself. Whoever connects may name any vendor: the vendor itself is not checked.

### 5.3 Kernel (`sos.SpatialOS`)

```python
os = SpatialOS(cfg, kernel=None, static=None, planner=None, log_path=None, storage_path=":memory:")   # cfg from sos.run.load_os_config(scenario, overrides)
os.now ; os.kernel (the PoC kernel) ; os.space (SpaceCore) ; os.scheduler.queues[kind] ; os.log (CallLog) ; os.vendors[agent]
os.connect(vendor=0) -> agent id
os.submit(query, time_limit_steps=None) -> SysCall ; os.poll(call_id) -> Response | None ; os.call(query) -> Response
os.step() -> dict                                 # statistics of spatialos Kernel.tick()
os.mount(kind, module, ops=None)
os.sampler, os.twin = Sampler, Twin               # both set: twin.assimilate(sampler.collect(now_s)) every step, before the space queue
os.close()
```

A **module** (managers, twin) is any object with `execute(query: Query, now: int) -> Response | None`. `None` = cannot be
served yet, stays queued, asked again next step. `status` must be 0 or negative. Optional: `step(now)`, called once per step after the space
queue; `check(query, now) -> 0 | -errno` on the module mounted for `"access"`, asked before every system call made through
`submit` / `call` (`os.refuse(query)`), and before every claim of a PoC actor. `mount("state", m, ops=("read_memory",))` mounts single operations. Modules with queued calls are served after
the space core in every step, in policy order.

Answered by the kernel itself, without a queue: space `release, check, hold, query, cancel`; state `report`,
`read(name, region)` (PoC name table, `/city/tracks`), `estimate`; access `connect, end`. Mounting does not replace these.

`simulate` (`sos/simulate.py`, mounted by default): `estimate {place, t, quantity}` and `run {questions: [...]}` are answered by the twin in `os.twin`, with an error;
`t` in the future is a forecast. Without a twin: `-ENOSYS`. `fork` (a second twin with changes) is **not built**: `-ENOSYS`. `sos.run` mounts no twin, and of
the managers only storage (and the context manager with `rr_slice`).

Order inside one step: agents call → PoC kernel: reports and detections in, failure monitor, expiry → `twin.assimilate` →
space queue → modules' `step` → other queues.

### 5.4 Space core (`os.space`)

- `os.space.waiting() -> Iterator[SysCall]`: queued reservations in order of arrival. `call.query.args`: `volumes` as asked,
  `start`, `latest_start`, `route` (the Route object when it was planned by the OS or by a PoC actor).
- `os.space.earliest_shift(w, shift, own=()) -> int` (`w = os.space.waiting_of(call)`): smallest free shift, exact: each stored
  interval `[a, b)` in a cell wanted for `[r0, r1)` excludes the shifts `a - r1 < s < b - r0`; the answer is the first step outside
  their union. Static cells are not looked at here; the decision refuses them with `-EBUSY`.
- `os.space.admit(w) -> (result, conflicts, n_cells, shift) | None`: one decision; `None` = stays queued. A policy class with a
  method `admit(self, core, w)` replaces it (this is where `rr_slice` goes).
- `os.space.on_decided: list[Callable[[SysCall, Response], None]]`: called for every decided reservation, granted or refused, before its
  record is written; may add keys to `response.result`. A policy class with `attach(self, os)` is given the OS at the end of its set-up.
- A reservation that finds no free start up to `latest_start` stays queued: space may be given back. It is searched again only
  after that happened in one of its cells. `-ETIME` once its earliest possible start is past `latest_start`, or after `time_limit_steps`.
- `os.grant_ahead_steps` (default 0): a request that cannot start when it asked to stays queued until this many steps before the start
  it can have, and the policy decides who gets a start first. `null`: granted as soon as any free start is known, minutes ahead; on
  s_small (seed 1) that gave 480 completed trips instead of 539 and a mean wait for departure of 421 steps instead of 209. A request with a start in the
  future and nothing in its way is granted at once in both cases.
  An application that must tell its user the delay at once (Open-RMF, MAVLink) runs with `null`.
- Without `latest_start`: `os.max_wait_steps` (600) after the start asked for.
- With the memory manager mounted, a waiting reservation over its vendor's quota stays queued until `latest_start`; with `wait=false`, or if it
  is larger than the whole quota, it gets `-EAGAIN`.
- An agent that holds in the air is granted a later start only if the cell it hovers in is free for it until then.
- Reservation states, failure monitor, signals: unchanged from the PoC (`docs/spatialos/DESIGN.md` 4). `Response.signals` has the agent's
  pending signals (bit set) in the first answer it fetches.

- **Shared cells** (experimental, off; `sos/shared.py`): `os.shared_cells: {enabled, max_holders}`. Statistical multiplexing: a cell may be
  granted to up to `max_holders` UAVs of different vendors at one time if all cross it in level flight, that is entered after the climb, left before
  the descent, and in no column used by either. Only waiting reservations with a planned route share. Columns, holding cells, emergencies and
  closures of the failure monitor stay exclusive, and an agent is conforming in a shared cell it holds. Nothing separates the UAVs in there: the
  evaluator counts what happens. Answer and `syscalls.jsonl` get `shared_cells`, `metrics.json` "os" gets `granted_sharing`, `cells_shared`. Not with
  `rr_slice` nor the memory manager; both are refused with `ValueError` when they are set up.
- One height only: `grid.cruise_layers=[10]`.

### 5.5 Scheduler (`sos.scheduler`)

`Policy` (fifo), `CounterPolicy`, `RoundRobinPolicy`: `add(call)`, `remove(call)`, `round() -> Iterator[SysCall]` (each queued call
once, in order; a subclass overrides `_order(calls)`), `decided(call)`, `agent_started(agent)`. Constructor keywords: `account`
("vendor", the default of `os.account`, or "agent": whose counter and whose turn; a UAV has one request at a time, so with "agent" `counter` and
`rr` serve in order of arrival), `priority`, `counter`. `register_policy(name, cls)`; `--policy rr_slice` imports `sos.policies_slice`, which must
register it. `CounterPolicy.set_priority(account, priority)`.

`fifo` is not strict: a request that cannot start yet does not hold up later ones that can (backfilling). The order decides who gets a start that several want.

### 5.6 Runs (`sos.run`)

```
uv run python -m sos.run --scenario s1k --policy fifo --seed 1 [--out DIR] [--ticks N] [--set os.account=vendor ...]
```

Policies: `fifo | counter | rr | rr_slice`, condition D. `none` = without the OS: condition B (no reservations); with
`--condition D` the PoC kernel that refuses and lets the actors ask again. Default directory `os/runs/<scenario>_<policy>_<seed>` (`noneD` for the latter).
Scenarios: `os/configs/<name>.yaml`, else `configs/<name>.yaml`; OS settings: `os/configs/os.yaml`.

Files: `config.yaml, metrics.json, events.jsonl, timeline.csv` as in the PoC (DESIGN 7, 8), plus `syscalls.jsonl` and `storage.sqlite`. `metrics.json` gets `"os"`:
`policy, account, grant_ahead_steps, syscalls {kind.op: n}, syscalls_total, decisions, checkins, granted, timed_out, queued_steps, shift_steps` (`mean, p50, p90, max`),
and under `"wall"`: `syscalls_per_s, decisions_per_s, ms_per_decision, step_ms_mean, os_step_ms_mean`. `decisions` = reservations granted or refused, the work of
the OS; `checkins` = signs of life, reports and looking for an answer, which depend on how often actors poll. `ms_per_decision` counts all work on the space queue, searches in vain included. Wait request → grant = `queued_steps`; granted departure − departure asked for = `shift_steps`. Both cover granted reservations of the whole run,
warm-up included; the PoC metrics cover the measured time only.

`syscalls.jsonl`: a line with `id` is one call: `id, kind, op, agent, vendor, created_step, start_step, end_step, created_wall, start_wall,
end_wall` (seconds since start), `status` (0 or -errno), `shift` (granted reservations). Calls answered at once (reports, check-ins, queries: millions per run) come as
`{"kind", "op", "step", "n"}`, one line per step and op; `--set os.record_all=true` gives every call made through the SDK its own line.

`storage.sqlite` (`os.storage.enabled`, default true): the storage manager is mounted by default and gets the grants, releases and events of
every step in one transaction (`sos/history.py`). Query it with the `storage` operations, or open the file with `StorageManager(path)`. A
reservation is stored as boxes around `os.storage.cells_per_box` (32) cells each, so a query by region finds it with a margin of a few cells;
1 stores every cell. Events carry the position of their agent. Not in it: cells cut from a running reservation by an emergency or a closure
(the event is), and the exits of `rr_slice`.

`os.sleep_waiting` (default true): a PoC actor that waits on its pad is stepped only when its answer or a signal is there, and every
`link_timeout` steps. Same metrics as stepping it always, checked on s_small and s1k seed 1.

In Python: `run = sos.run.make_run(scenario, policy, seed, condition=None, out_dir=None, overrides=())`, `run.run(ticks=None)`. `OsSim` keeps
the PoC `Sim` names (`grid, static, pads, cfg, evaluator, actors, flights, kernel`) and adds `run.os`, `run.scan` (last radar scan) and
`run.observers` (`after_step(run)` after every step).

PoC actors run unmodified through `sos.adapters.libspace.LibspaceTransport(os, planner, max_delay)`, a `spatialos.lib.transport.Transport`:
the claim call becomes a waiting reservation and the actor's Route is moved in place to the granted start.
