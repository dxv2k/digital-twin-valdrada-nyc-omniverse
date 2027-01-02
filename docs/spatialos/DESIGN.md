# Spatial OS PoC: shared contracts (M0–M4)

The spec is `poc-spec-v0.1.md` in this folder. This file fixes what the spec leaves open so that slices
written in parallel fit together. Where the two disagree, the spec wins: report it in `WORKLOG.md`
under "Open issues for the owner".

## 1. Files and owners

| Slice | Files | Tests |
|---|---|---|
| contracts (done) | `spatialos/grid.py` `config.py`, `kernel/limits.py` `errno.py` `signals.py` `calls.py` `params.py`, `kernel/space_table.py` (interface only), `world/base.py`, `lib/transport.py` `lib/libspace.py`, `configs/*.yaml` | `test_m0_grid_config.py` |
| kernel | `kernel/actors.py claims.py space_table.py (DictSpaceTable) tracks.py names.py scheduler.py conformance.py kernel.py eventlog.py`, `modules/predict_cv.py` | `test_m1_*.py`, `test_kernel_*.py` |
| world | `world/stub.py city.py faults.py` | `test_m0_city.py`, `test_world_*.py` |
| route | `lib/route.py` | `test_route_*.py` |
| eval | `eval/evaluator.py metrics.py` | `test_eval_*.py` |
| report | `spatialos/scenario.py sweep.py report.py` | `test_scenario_*.py`, `test_report_*.py` |
| actors + runner | `actors/delivery.py operator.py reactive.py rogue.py`, `spatialos/run.py` | `test_actors_*.py`, `test_m2_*.py` |

Tests live in `tests/spatialos/`. Run: `uv run pytest` (whole suite) or `uv run pytest tests/spatialos/test_x.py`.

## 2. Rules for every slice

- Python 3.10+ syntax, deps: numpy, pyyaml, matplotlib, pytest. `hypothesis` only in the M1 exclusivity test. No scipy, no pandas.
- **No tunable number in code.** Every number the spec marks "default" is read from the config
  (`configs/defaults.yaml`, loaded by `spatialos.config.load_config`). If you need a tunable that is
  missing, add it to `defaults.yaml` with a comment and say so in your final message.
- `Cfg` attribute access is slow. Read config values into locals/attributes at construction; never in a per-tick or per-actor loop.
- **Determinism.** Same seed + config ⇒ identical results. Randomness only from
  `spatialos.config.rng_stream(seed, "<component>")`. Never iterate a `set`/`dict` of strings where order affects results; never use `hash()`, wall time or `id()` in logic.
- **Scale.** `s10k` = 10 × 10 km (500 × 500 × 12 voxels), 10,000 airborne drones, 2,400 ticks, about 60,000 flights. Per-drone work per tick must be a few plain-Python operations (floats and tuples, not small numpy arrays). Anything over all drones at once is vectorised numpy.
- Kernel hard rules (spec 2): the kernel imports nothing from `world/`, `lib/`, `actors/`, `eval/`; single-threaded; never moves a drone; fixed tables, full ⇒ `-EAGAIN`.
- Do not edit files of another slice, the spec, or existing Valdrada code (`core/ sim/ PythonAPI/ renderer/`). If a contract here is wrong or missing, do the most conservative thing, and list it in your final message.

## 3. Units and conventions

- Time: kernel tick `now` (int). Continuous time `t` (float, seconds) = ticks × `tick_s`; tick `k` covers `[k, k+1)`.
- A volume `(ix, iy, iz, t0, t1)` is valid during ticks `t0 ≤ now < t1`.
- Volume arrays: `(N, 5) int32` (`spatialos.grid`). Positions: `(x, y, z)` metres, plain floats in per-actor code.
- Box of voxels: `(ix0, iy0, iz0, ix1, iy1, iz1)`, upper bounds exclusive.
- Drone ids in the world are **flight ids** (`fid`, from the scenario's trip list), not actor ids (actor slots are reused). Rogue objects use ids ≥ 1,000,000,000.

## 4. Kernel (`spatialos.kernel.kernel.Kernel`)

```python
Kernel(grid: Grid, static: np.ndarray, params: KernelParams, limits: Limits = Limits(),
       event_path: str | None = None, keep_events: bool = False, clock = time.perf_counter)

k.now: int                       # starts at 0; tick() increments first
k.init_credentials               # opaque token; connect(token) by an unconnected caller makes a child of init
k.syscall(actor_id, nr, *args) -> (result, pending_signals)      # the only way actors talk to the kernel
k.tick() -> dict                 # TickStats, below
k.register_module(m)             # spec 4.8
# driver interface (trusted, not actor calls)
k.push_detections(positions (M,3), radial_velocity (M,), tower_id (M,))   # queued, ingested by the next tick
k.add_pad(pad_id: int, position) ; k.add_zone(zone_id, box, kind) ; k.add_sensor(sensor_id, position, range_m)   # boot; -EAGAIN when names full
k.authority_clear(claim_id) -> 0 | -EBADF            # init clears a claim by authority (4.4)
k.close()                        # flush the event log
# read-only introspection for tests and the evaluator
k.space: SpaceTable ; k.events (EventLog; .records is the list of event dicts when keep_events)
k.actor_state(actor_id) -> ActorState ; k.claim_state(claim_id) -> ClaimState
k.claim_id_of(actor_id, cd) -> claim_id | 0 ; k.claims_of(actor_id) -> list[claim_id]
k.decision_times: list[float]    # wall seconds per decided claim request
```

`tick()` returns `{"now", "wall_s", "decided", "accepted", "rejected", "queue_len", "intervals", "actors", "claims", "tracks", "unknown_tracks"}` (counts are table occupancy after the tick).

### 4.1 Calls: arguments and results

`syscall(actor_id, nr, *args)`. `actor_id` 0 = not connected (only `connect` allowed, else `-EPERM`). A `FREE`/`DOWN` caller gets `-EPERM` (a `DOWN` actor may not call). Wrong argument count or types ⇒ `-EINVAL`. Unknown `nr` ⇒ `-ENOSYS`. Every call by a live actor updates its `last_call = now` and `usage.calls`.

| # | Call | Result |
|---|---|---|
| 1 | `connect(cred)` | new actor id. Caller 0: `cred` must be `k.init_credentials` (else `-EPERM`), parent = init. Caller > 0: parent = caller, `cred` ignored. Child inherits the parent's geofence. `-EAGAIN` when the actor table is full. |
| 2 | `end(code=0)` | 0 |
| 3 | `collect(child_id=-1)` | `(child_id, code, usage_dict)` or `-ECHILD` |
| 4 | `my_id()` | actor id |
| 5 | `claim(target, flags=0)` | `cd` (0 … NR_OPEN−1). Immediate errors: `-ENOSYS` (`CLAIM_SHARED`), `-EINVAL` (bad volumes, flag bit outside `CLAIM_USER_FLAGS`, empty, more than `MAX_VOLUMES_PER_CLAIM`, outside the world, `t0 ≥ t1`, `t0 < now`, `t1 > now + MAX_HORIZON`), `-EPERM` (outside geofence), `-ENOENT` (unknown name), `-EAGAIN` (no free descriptor or claim slot). |
| 6 | `release(cd, from_tick=None)` | 0 or `-EBADF` |
| 7 | `check(target)` | `0`, or `(-EBUSY, [(vid, t0, t1), …])` with the stored interval that is in the way (static voxel: `t1` = 2³¹ − 1), or another `-errno` as for `claim` |
| 8 | `query(name_or_cd)` | claim: `{"state", "owner", "n_volumes", "t0", "t1", "flags"}`; name: its record (dict). `-EBADF`, `-ENOENT`. |
| 9 | `read(name_or_cd, region=None)` | claim: `(state, volumes (N,5) array)`. `/city/tracks`: list of track tuples inside `region` (a box in **metres** `(x0, y0, z0, x1, y1, z1)`, each side ≤ `tracks_region_max_m`, else `-EINVAL`). Other names: the record. |
| 10 | `report(kind, payload)` | 0. `REPORT_SELF`: `(x, y, z, vx, vy, vz, tick)`. `REPORT_DETECTION`: iterable of `(x, y, z)`. |
| 11 | `flush()` | 0 |
| 12 | `geofence(box)` | 0; `-EPERM` if the box is not inside the current geofence; `-EINVAL` if malformed |
| 13 | `hold()` | `cd` of the hold claim; `-EINVAL` if the actor has never been observed |
| 14 | `signal(actor_id, sig)` | 0; `-EPERM` unless caller is init or an ancestor of the target; `-EINVAL` bad signal or target not alive |
| 15 | `on_signal(sig, on)` | 0; `-EINVAL` bad signal |
| 16 | `alarm(ticks)` | 0 |
| 17 | `time()` | `now` |
| 18 | `usage()` | `{"calls", "claims_accepted", "claims_rejected", "voxel_seconds", "signals"}` |

Track tuple: `(track_id, actor_id, x, y, z, vx, vy, vz, last_tick)`; `actor_id` 0 = unknown track.
Name records: pad `{"kind": "pad", "id", "position": (x, y, z)}`; zone `{"kind": "nofly"|"corridor", "id", "box"}`; sensor `{"kind": "sensor", "id", "position", "range"}`.

### 4.2 Decisions the spec leaves open (K-rules)

| # | Topic | Rule |
|---|---|---|
| K1 | Rejected claim | A `REQUESTED` claim refused at the tick keeps its descriptor holding the error. The next `query(cd)` or `read(cd)` returns that negative code (`-EBUSY`, or a module's veto code) and frees the descriptor. |
| K2 | `LOST` | An actor is `LOST` when it has made **no call** for more than `link_timeout` ticks (`now − last_call > link_timeout`, spec 5.2 "that silence"). `last_seen` = last tick with a report or an associated radar detection; it drives the contingency radius only. A `LOST` actor that calls again returns to `FLYING`; its claims stay `CONTINGENT` until resolved (K8). |
| K3 | Conformance | Per actor, not per claim. Observation = this tick's SELF report, else this tick's associated detection; no observation this tick ⇒ no change. The actor conforms if its observed voxel lies in a volume valid at `now` of **any** of its claims in `ACCEPTED/ACTIVATED/NONCONFORMING`. On the ground at a pad (observed `iz == ground_layer` in a pad column) ⇒ always conforming. A claim is checked only once its first volume has become valid. `ACCEPTED → ACTIVATED` at the first observation inside one of its own valid volumes. Outside ⇒ every started claim of the actor → `NONCONFORMING` (frozen), `SIG_CONFORM` raised once. Back inside within `conform_grace` ⇒ `ACTIVATED`. Otherwise ⇒ `CONTINGENT`. An airborne actor whose started claims have no valid volume left is also outside. Only a claim's own planned volumes count for conformance, not the time the kernel reserves for a frozen claim (K8). |
| K4 | Who owns a voxel-tick | One owner per voxel and tick, always. Classes: **ordinary** claims; **protected** claims = flag `HOLD`, `EMERGENCY`, `KEEPOUT`, `CONTINGENCY` or `NOFLY`, or state `NONCONFORMING`/`CONTINGENT` (frozen), or owner in state `COMMITTED`. (a) An ordinary request conflicting with anything ⇒ `-EBUSY`. Overlap with the requester's **own** other claims is not a conflict: on acceptance the new claim takes those intervals from its own older claims. (b) A user `EMERGENCY` request is refused (`-EBUSY`) against static voxels and protected claims; otherwise accepted, and it takes (cuts out) the overlapping intervals of ordinary claims; their owners get `SIG_REVOKE`. (c) Kernel-made claims (keep-out per unknown track, contingency volume per `CONTINGENT` claim; owner init) take from ordinary claims and are clipped around protected claims and static voxels; owners of cut claims get `SIG_HOLD` and `SIG_REVOKE`, owners of the claims it is clipped around `SIG_HOLD`, in the tick the overlap arises (also when it arises because the volume's end moves on). (d) `hold()` takes its volumes from everything except static voxels, `NOFLY`, other actors' `HOLD` claims, user `EMERGENCY` claims, frozen claims and claims of `COMMITTED` owners (clipped around those); the voxel the holder is in at that moment it takes from a `COMMITTED` owner as well, since a hovering drone cannot give way (rule A4b is how that owner notices); owners of cut claims get `SIG_REVOKE` (a **hold cascade**; logged with cause `hold`). |
| K5 | Hold | `hold()` is answered immediately. Volume: voxel of the actor's last observation plus `(ix, iy, iz+1)` if `iz+1` is a free layer, for `[now, now + hold_ttl)`; extended every tick to `now + hold_ttl` while the actor is `HOLDING` (extension follows K4d). All the caller's other started or accepted claims are released from `now + hold_release_after` onward (volumes with `t0 ≥` that tick are dropped; started ones run out). Its `REQUESTED` claims are cancelled. Calling `hold()` while `HOLDING` returns the same descriptor. `HOLDING → FLYING` when the hold claim is released. `hold()` clears a pending SIG_HOLD/REVOKE deadline (K7) and resolves the actor's `NONCONFORMING`/`CONTINGENT` claims (K8). |
| K6 | Default actions | Run only when the signal's bit is not in `handlers_mask` at the time the signal is raised. |
| K7 | Unhandled `SIG_HOLD`, `SIG_LAND`, `SIG_REVOKE` | Deadline `now + conform_grace`. If the actor has not called `hold()` by then, its started claims → `NONCONFORMING` (reason `signal_ignored`); they do not return to `ACTIVATED` by position; after another `conform_grace` → `CONTINGENT`. `init` is exempt. |
| K8 | Leaving `CONTINGENT` | Actor alive and observed: resolved when it calls `hold()` (it is then inside its hold volume) or is observed on the ground at a pad ⇒ `ENDED → CLEARED` at once. Actor `LOST` or `DOWN`: all volumes stay frozen, plus the contingency volume (5.4), until no radar object that is unassociated **or associated with that actor** has been inside them for `clear_ticks` consecutive ticks (covered voxels). Voxels outside every sensor's range are released `uncovered_timeout` ticks after the claim became `CONTINGENT`; each such release is logged (`uncovered_release`). When a `LOST` actor's last claim is `CLEARED` the kernel ends the actor (`DOWN`, exit code −1). A `LOST` actor that holds no claim (conditions A–C) is ended the same way once it has not been seen for `clear_ticks` ticks at a place with radar coverage, or has been `LOST` for `uncovered_timeout` ticks, so that its slot is not kept for ever. For the clear rule a detection above the world or below the ground (noise) counts in the top or ground voxel of its column. **Frozen claims keep their voxels** (spec 4.4): every interval of a `NONCONFORMING` or `CONTINGENT` claim that has started stays reserved past its planned end: while `NONCONFORMING` until the grace period ends, once `CONTINGENT` to `now + contingency_horizon`, renewed when half of that is used. The reservation takes space as kernel volumes do (K4c; keep-out and contingency volumes give way to it), and where a protected claim is in the way it tries again every tick. Recovery to `ACTIVATED` restores the planned volumes. If the claim has no volume left while its drone is in the air, the drone's observed voxel is reserved. `release` by an airborne actor that is outside its claim does not clear it: the claim goes `CONTINGENT` (reason `released_outside`). |
| K9 | `end()` | Actor → `DOWN`, parent gets `SIG_CHILD`. Claims: if the actor's last observation is on the ground at a pad, or it was never observed, or the claim was never `ACTIVATED` ⇒ `ENDED → CLEARED` at once. Otherwise (ended in the air) ⇒ `CONTINGENT`, cleared by K8. `REQUESTED` claims are removed. |
| K10 | Claim by name | `claim("/city/pads/<id>")` = the pad's column voxels (all layers), `claim("/city/zones/<id>")` = the zone box, for `[now, now + hold_ttl)`. The spec gives no time span; no PoC actor uses this. |
| K11 | `COMMITTED` | The spec has no call that sets it. The kernel infers it from each SELF report: actor in a pad column, `iz > ground_layer`, horizontal speed < `committed_max_hspeed` ⇒ `COMMITTED`; otherwise back to `FLYING` (`HOLDING` and `LOST` are not changed by this rule). While `COMMITTED`, signals other than `SIG_END` stay pending (not returned by calls). |
| K12 | Contingency volume | Per `CONTINGENT` claim, a kernel claim (flags `EMERGENCY|CONTINGENCY`, owner init): every voxel column whose footprint is within `R = r0 + v_max·tick_s·(now − last_seen)` (≤ `r_max`) of the last known position (latest of report and associated detection), all layers, `[now, now + contingency_horizon)`. Recomputed every tick (K4c). Where several of these volumes overlap, one of them holds the voxel, whichever had it first. When it goes away, actors that were sent `SIG_HOLD` because of it get `SIG_RESUME`. Same for keep-outs. `SIG_RESUME` is sent to an owner as soon as the kernel volume has left every voxel that owner was held for (not only when the whole volume disappears), and when a frozen claim recovers. |
| K13 | Tracks | Each tick: detections are associated to the nearest actor (state `FLYING/HOLDING/COMMITTED/LOST`, with a report) whose last reported position, extrapolated at its reported velocity to `now`, is within `assoc_gate_m`. Every such actor has one track `(actor_id > 0)` = its last report. Unassociated detections are clustered (same object seen by several towers: within `assoc_gate_m`) and matched to existing unknown tracks by predicted position (gate `assoc_gate_m + v_max·tick_s` for a track with no velocity yet); velocity by finite difference, lightly smoothed. Unknown tracks live `track_ttl` ticks after their last detection. Table full ⇒ extra detections dropped, `table_full` logged. `read("/city/tracks", region)` must cost O(tracks in region) (grid hash rebuilt once per tick). |
| K14 | Queue | Decision order: user `EMERGENCY` requests first (arrival order), then the scheduler policy. At decision, volumes already past (`t1 ≤ now`) are dropped and `t0` is clipped to `now`; nothing left ⇒ `-EINVAL`. `on_claim_request` module hooks run first and may veto. A user request that would take the space table over `nr_intervals` gets `-EAGAIN` (`table_full`, table `space`); a request that also conflicts gets `-EBUSY`. Volumes the kernel makes itself are not refused. |
| K15 | Reaper / usage | Spec 4.5. `voxel_seconds` = Σ over accepted volumes of `(t1 − t0)·tick_s` at acceptance. |
| K16 | Boot | `add_zone(kind="nofly")` inserts a frozen `NOFLY` claim owned by init for all time. Sensors define radar coverage per voxel (within range of any sensor). |

### 4.3 Event log

JSON lines, one object per event: `{"t": now, "kind": str, "actor": int, "claim": int, "detail": {...}}`
(`actor`/`claim` 0 when not applicable; `claim` is the kernel-wide claim id, not a descriptor). Kinds are the `EV_*` constants in `kernel/calls.py`. Buffered; written by `flush()`, automatically every `event_buffer` lines, and by `close()`.

| kind | actor | detail |
|---|---|---|
| `actor_connect` | new actor | `parent` |
| `actor_state` | actor | `from`, `to` (state names), `reason` |
| `actor_end` | actor | `code`, `airborne` (bool) |
| `actor_reaped` | actor | `by` (collector id), `reparented` (bool), `code` |
| `claim_request` | requester | `n`, `flags`, `t0`, `t1` |
| `claim_decision` | requester | `result` (0 or −errno), `flags`, `n`, `waited` (ticks queued), `conflicts` (first ≤ 4 `[vid, t0, t1]`). **User requests only**: kernel-made claims and `hold()` do not emit it. |
| `claim_state` | owner | `from`, `to` (state names), `reason`, `flags` |
| `claim_release` | owner | `from_tick` (or null), `n` |
| `hold` | holder | `vid`, `n`, `cascades` (owners sent SIG_REVOKE) |
| `signal` | target | `sig` (number), `name`, `cause` ∈ `hold, emergency, keepout, contingency, authority, conform, alarm, child, resume, deadline`, `by` (actor id or 0) |
| `track_new`, `track_drop` | 0 | `track`, `x`, `y`, `z` |
| `keepout` | 0 | `track`, `n` (first insertion per track only) |
| `uncovered_release` | owner | `n` |
| `table_full` | caller or 0 | `table` |

## 5. Route planner (`spatialos.lib.route`)

```python
class Route:                       # __slots__
    volumes: np.ndarray            # (N, 5) int32, sorted by t0
    t_depart: int                  # tick the drone leaves its start point
    t_arrive: float                # time the plan reaches its end point
    cruise_iz: int                 # cruise layer used (-1 for a pure descent)
    start: tuple ; end: tuple      # (x, y, z)
    def state_at(self, t: float) -> tuple[float, float, float, float, float, float]   # planned x,y,z,vx,vy,vz; at rest at start before t_depart, at rest at end after t_arrive
    def phase_at(self, t: float) -> str        # "ground" | "climb" | "cruise" | "descend" | "done"
    def shifted(self, dt: int, now: int | None = None) -> "Route"   # same path dt ticks later, no re-voxelisation

class RoutePlanner:
    def __init__(self, grid: Grid, static: np.ndarray, lib_cfg)    # lib_cfg = cfg.lib
    def plan(self, origin_xyz, dest_xyz, t_depart: int, speed=None, now=None, layer=None) -> Route | None
    def plan_from(self, pos_xyz, dest_xyz, t_depart: int, speed=None, now=None) -> Route | None
    def plan_descent(self, pos_xyz, t_depart: int, now=None) -> Route
    def unimpeded_time(self, origin_xyz, dest_xyz, speed=None) -> float
```

| # | Rule |
|---|---|
| L1 | Path of `plan`: column up over the origin from `z = 0` to the centre height of the cruise layer at `column_speed`; straight horizontal line at that height at `speed` (default `cruise_speed`); column down over the destination to `z = 0`. |
| L2 | Time profile: each leg starts and ends at rest, trapezoidal speed with acceleration `plan_accel` (not in the spec: the drone cannot change velocity instantly, and a plan it cannot fly would put it outside its own claim at every corner). |
| L3 | Cruise layer: `layer=None` ⇒ `grid.cruise_layer_for_heading(heading_deg(origin, dest))`; if any voxel of the tube is static, try the next cruise layer up, wrapping, each once; all blocked ⇒ `None` (spec 8.1 step 6). `layer=<iz>` ⇒ exactly that layer, **no static test** (condition A, "direct"). |
| L4 | Tube: every voxel whose box intersects the ball of radius `r_buf_m` around some point of the path. The result must be a superset of the exact set (sampling may add voxels, never miss one). Voxels outside the world are dropped. |
| L5 | Interval of a voxel: `t0 = floor(t_entry) − t_buf`, `t1 = floor(t_exit) + 1 + t_buf`, where `t_entry/t_exit` are the first/last times the ball touches the voxel. One row per voxel (a path that re-enters a voxel later gets the hull). With `now` given: `t0 = max(t0, now)`, rows with `t1 ≤ now` dropped. |
| L6 | `plan_from(pos, …)`: vertical move from `pos` to the cruise layer centre, then as L1. Used after a hold. `plan_descent`: straight down from `pos` to `z = 0` at `column_speed` (SIG_LAND). |
| L7 | `unimpeded_time` = duration of the L1/L2 profile at the heading-rule layer, ignoring static voxels (the evaluator's "unimpeded direct-flight time"). |
| L8 | Cost: one `plan` of a 5 km route (about 1,600 volumes) in a few milliseconds, vectorised; `shifted` in microseconds per 1,000 rows. `state_at` is called once per drone per tick: plain floats, no numpy. |

## 6. World (`spatialos.world`)

| # | Rule |
|---|---|
| W1 | `StubWorld(cfg, grid, static=None)` implements `world/base.py` (spec 9.2). Additions to the spec interface: `own_state`, `has`, `towers`. `own_state` must be O(1) plain floats (e.g. positions cached as Python lists once per `step`). |
| W2 | Dynamics per substep: setpoint clipped to `v_max`; `a = clip((setpoint − v) / lag_tau_s, accel_max)` (vector norm); `v += a·dt`; `p += (v + wind + bias)·dt`. `z` is clamped at 0 (ground). `true_states` velocity = `v + wind + bias`. |
| W3 | Wind: per-drone Ornstein–Uhlenbeck horizontal velocity, stationary std `wind_sigma`, correlation time `wind_tau_s`; `wind_sigma = 0` ⇒ exactly zero and no random draws. |
| W4 | Radar: towers on a square grid, spacing `spacing_m`, first tower at half a spacing from the west/south edge, height `height_m`. Every object within `range_m` (3D) of a tower is detected by that tower with probability `p_detect`, with independent Gaussian position noise `pos_sigma_m` per axis. Radial velocity = true velocity projected on the tower→object line. Vectorised over drones × towers without building the full 10,000 × 289 matrix (bin drones by tower cell). |
| W5 | `set_bias(drone_id, v_xyz)` (fault injection only): constant velocity added to the drone's motion. `freeze_setpoint` is not needed: a lost-link actor simply stops being stepped. |
| W6 | `city.py`: `generate_city(cfg, grid, rng) -> static bool [NX, NY, NZ]` (random boxes, heights `height_min_m..height_max_m`, footprint sides `box_min_m..box_max_m`, added until `coverage` of ground voxels is under a building; a voxel is static if a building occupies any part of it); `place_pads(cfg, grid, static, rng) -> (P, 3) float` pad positions at **voxel centres** of free ground voxels (`z = 0`), pairwise ≥ `pad_min_sep_m` apart, raises if it cannot place `n_pads`; `load_or_generate_city(cfg, grid, rng)` honours `city.static_occupancy`. `static_occupancy.npz` round trip via `spatialos.grid.save/load_static_occupancy`. |
| W7 | `faults.py`: `FaultInjector(cfg, world, rng)`, stepped once per tick by the runner **before** actors: `step(now, airborne_fids) -> None`; `link_lost(fid) -> bool` (the runner skips stepping that actor); `force_lost_link(fid)`, `force_drift(fid)` for tests; `events` = list of `(tick, kind, fid)`. Lost link: the drone keeps its last setpoint for `coast_s`, then brakes and hovers: the vehicle's own position loop (gain `actor.track_gain`) keeps it at the point where it stopped, or the wind would carry it hundreds of metres over a run; with `autoland_after_s` set it then descends there at column speed and is removed at the ground. Drift: `set_bias` with a random horizontal direction, `bias_mps`, for `duration_s`. Rates are per airborne flight-hour, Bernoulli per drone per tick. A drone gets at most one fault of each kind. |

### 6.1 NYC and Isaac Sim (`spatialos.isaac`, spec M5)

| # | Rule |
|---|---|
| I1 | `static_occupancy.npz` made from USD has the spec's keys (`origin` = grid corner in ENU metres of the stage) and `top_m`, `land`, `pad_ok`. When the city file has `pad_ok`, `place_pads` uses only those cells. |
| I2 | `Sim(cfg, out_dir, make_world=StubWorld)`: `make_world(cfg, grid, static)` is the only thing that differs between a run with StubWorld and one with IsaacWorld. |
| I3 | `IsaacWorld(StubWorld)`: same motion, wind, own state and random streams. `radar_detections()`, which the runner calls once per tick after the last substep, is the lockstep point: push positions, step Kit `isaac.frames_per_tick` frames, read the sensors. |
| I4 | Kit modules are imported inside functions. Everything that does not draw (voxeliser, overlay selection, radar clustering, frames) runs and is tested without Isaac Sim. |
| I5 | `isaac.radar: rtx`: towers `0 … isaac.rtx_radar.towers − 1` carry RTX radars; their stub detections are dropped. Returns at the known map are dropped, the rest is clustered on a 5 m grid. |

## 7. Actors (`spatialos.actors`) and runner (`spatialos.run`)

```python
@dataclass
class Flight: fid: int; t_spawn: int; origin_pad: int; dest_pad: int; origin: tuple; dest: tuple; operator: int

class DeliveryActor:      # spec 8.2
    def __init__(self, lib: LibSpace, world: World, planner: RoutePlanner, flight: Flight, cfg, recorder, *, claims: bool, reactive: bool, direct_random_layer: bool, rng)
    def step(self, now: int) -> None        # once per tick
    done: bool                              # program finished (end() called)
class Operator:           # connects drones as children, collects on SIG_CHILD
    def __init__(self, lib: LibSpace, ...) ; def launch(self, flight) -> DeliveryActor ; def step(self, now) -> None
class RogueDriver:        # spec 9.3 rogue: never connects; drives world objects with ids >= 1_000_000_000
    def step(self, now) -> None ; def spawn_now(self, start_xyz, velocity_xyz) -> int
```

`recorder` (the evaluator) receives: `flight_spawned(fid, t, unimpeded_s)`, `flight_departed(fid, t)`, `flight_arrived(fid, t)`, `flight_ended(fid, t, code, reason: str)`, `flight_layer(fid, iz)`.

| # | Rule |
|---|---|
| A1 | The operator connects a drone's actor at its spawn tick (the actor table holds 16,384; a run has about 60,000 flights). The drone is spawned in the world on its origin pad at the same tick and removed when its actor ends on the ground. |
| A2 | Exit codes: 0 arrived; 1 gave up (no route / `MAX_GROUND_DELAY` exceeded / `-EINVAL`, `-EAGAIN`), with the reason logged through `recorder.flight_ended`; 2 landed after `SIG_LAND`; 3 after `SIG_END`. |
| A3 | Conditions without claims (A–C): depart at the spawn tick + 1, fly the planned profile, `connect` and `report` as usual, never `claim`. Condition A: `planner.plan(layer=random cruise layer)`. |
| A4 | Claims (D, E): plan once for departure at `now + t_buf + 1`, `claim`; next tick `query(cd)`; on `-EBUSY` claim `route.shifted(delay)` with delays 5, 10, 20, 40 … (total delay ≤ `max_ground_delay`), then give up. Take off at the planned tick of the accepted route. |
| A4b | Columns: while `COMMITTED` no signal but `SIG_END` arrives, so in the take-off and landing columns the actor `check`s every tick that the part of its claim it needs within the next `t_buf` ticks is not somebody else's; if it is, `hold()`. |
| A5 | Setpoint every tick: `v_plan + track_gain·(p_plan − p)`, norm capped at `track_speed_factor × speed` (`conform_speed_factor × speed` after `SIG_CONFORM`, until back on the plan). The planned state is read at the drone's **plan clock** `tau`, not at wall time: on schedule `tau = t`; a drone that fell behind (reactive stop) keeps following the same path with its clock running faster by `catchup_share` of the speed margin until `tau = t` again, and the clock waits while the planned point is further ahead than the vehicle lag explains. It never flies straight at "where the plan says it should be now": that shortcut leaves the claim and goes through buildings. |
| A6 | Reactive layer (C, E; spec 8.3): tracks within `reactive_range_m` from `read("/city/tracks", box)`; ignore own track, tracks below `ground_exclusion_m`, and do nothing while self is below it; track position extrapolated to now; CPA over `reactive_lookahead_s`; predicted miss inside `d_h_m` and `d_v_m` and own actor id higher than the track's (unknown track = id 0) ⇒ speed along the path zero this tick; across the path the drone keeps station on its planned line (a hovering drone would otherwise drift with the wind off its column). |
| A7 | Runner loop per tick (spec 10): `world.step` × `substeps` with `evaluator.sample` after each; `kernel.push_detections(*world.radar_detections())`; faults step; rogue step; operators and actors step; `kernel.tick()`. Outputs per run: `config.yaml`, `metrics.json`, `events.jsonl`, `timeline.csv`. |

```python
# spatialos/run.py
class Sim:
    def __init__(self, cfg, out_dir=None)     # builds city, pads, kernel (+names, sensors, modules), world, planner, evaluator, operators, trips, faults
    kernel; world; evaluator; faults; rogue; planner; grid; static; pads; flights; actors (dict fid -> DeliveryActor)
    def step_tick(self) -> dict               # one loop iteration; returns the timeline row
    def run(self, ticks=None) -> dict         # whole run (warm-up + measured, or `ticks`); returns metrics; writes outputs if out_dir
def main(argv=None)                           # python -m spatialos.run --scenario s1k --condition E --scheduler counter --seed 1 --out runs/s1k_E_1 [--set a.b=c ...]
```

`timeline.csv` columns: `tick, airborne, actors_alive, tick_wall_s, world_wall_s, eval_wall_s, actors_wall_s, decided, accepted, rejected, queue_len, intervals, actors, claims, tracks, unknown_tracks`.

## 8. Evaluator (`spatialos.eval`) and `metrics.json`

```python
class Evaluator:
    def __init__(self, cfg, grid, static)
    def sample(self, t_s: float, ids, positions, velocities) -> None      # every 0.1 s substep (spec 9.6)
    def mark_rogue(self, drone_id) -> None
    flight_spawned / flight_departed / flight_arrived / flight_ended / flight_layer       # recorder interface, section 7
    def airborne_count(self) -> int                                        # as of the last sample
    def finalize(self, events_path_or_records, timeline_rows, decision_times, wall: dict) -> dict   # the metrics.json content
```

| # | Rule |
|---|---|
| E1 | Pair checks with a spatial hash, vectorised (10,000 drones × 10 substeps per tick must cost well under 100 ms per tick). Drones below `ground_exclusion_m` are excluded. An **episode** starts when a pair comes inside the threshold and ends when it leaves; one episode counts once. |
| E2 | Intrusion: horizontal distance < `d_h_m` **and** vertical < `d_v_m`. Pair collision: 3D distance < `collision_m`. Static collision: episode of a drone inside a static voxel; rogues fly straight through buildings and are left out of it entirely. `intrusions_rogue` and `collisions_rogue` = the intrusions and pair collisions with at least one rogue in the pair (they are in the totals too). |
| E3 | Only the measured window counts (`warmup_s ≤ t < warmup_s + measure_s`): episodes by start time, flights by arrival/end time, events by tick. Flight-hours = Σ airborne time (above `ground_exclusion_m`) of non-rogue drones in the window. |
| E4 | Delay = (arrival − spawn) − `unimpeded_s`. Ground delay = departure − spawn. |
| E5 | From the event log: rejected ratio = `claim_decision` with `result < 0` ÷ all `claim_decision`; hold cascades = `signal` events with `sig = SIG_REVOKE` and `cause = "hold"`; non-conformance count = `claim_state` → `NONCONFORMING`, duration until it leaves that state; time to clear = tick(`CLEARED`) − tick(`CONTINGENT`) per claim; claims `CONTINGENT` and not cleared by the end are counted in `not_cleared`. |

`metrics.json`:

```json
{"scenario": "s1k", "condition": "E", "seed": 1, "scheduler": "counter", "faults": "none",
 "metrics": {"flights_spawned", "flights_completed", "flights_rejected", "flights_other", "flight_hours",
   "intrusions", "intrusions_per_1000fh", "collisions_pair", "collisions_static", "collisions",
   "intrusions_rogue", "collisions_rogue",
   "delay_mean_s", "delay_p95_s", "ground_delay_mean_s", "ground_delay_p95_s", "completed_per_hour",
   "claims_decided", "claims_rejected", "rejected_ratio", "holds", "hold_cascades",
   "nonconformance_count", "nonconformance_mean_ticks", "contingent_count",
   "time_to_clear_mean_ticks", "time_to_clear_max_ticks", "not_cleared", "uncovered_releases",
   "mean_airborne", "peak_airborne", "peak_intervals", "peak_actors", "peak_claims", "peak_tracks",
   "queue_len_mean", "queue_len_max", "cruise_layer_counts": {"4": 0, "6": 0, "8": 0, "10": 0},
   "end_reasons": {"<reason>": count}},
 "wall": {"tick_ms_median", "tick_ms_p99", "tick_ms_max", "tick_overruns", "decision_us_median",
   "decision_us_p99", "rtf", "wall_s", "world_s", "eval_s", "actors_s", "kernel_s"}}
```

Everything under `"metrics"` must be identical for the same seed and config; everything that depends on wall time goes under `"wall"`. `"faults"` is `"none"` or the `+`-joined names of fault kinds with a non-zero rate; `lost_link` is named `lost_link_autoland` when `faults.lost_link.autoland_after_s` is set.

## 9. Scenario, sweep, report

```python
# spatialos/scenario.py
def generate_trips(cfg, pads (P,3), planner_unimpeded: Callable[[origin, dest], float], rng) -> list[Flight]
#   random pad pairs >= trip_min_m apart; Poisson arrivals, rate = airborne_target / mean unimpeded trip duration,
#   over warmup_s + measure_s; t_spawn integer ticks >= 1, ascending; fid = 1, 2, ...; operator = fid % n_operators.
# spatialos/sweep.py
#   python -m spatialos.sweep --scenarios s1k s10k --conditions A B C D E --seeds 1 2 3 [--out runs] [--jobs 4]
#        [--faults lost_link lost_link_autoland drift rogue] [--set a.b=c ...] [--skip-existing]
#   lost_link_autoland (not in the spec): lost_link rate + faults.lost_link.autoland_after_s = sweep.autoland_after_s
#   one subprocess per run (python -m spatialos.run ...), at most --jobs at once (default 4, never more than 4),
#   run directory runs/<scenario>_<condition>_<seed> (fault runs: runs/<scenario>_<condition>_<fault>_<seed>).
# spatialos/report.py
#   python -m spatialos.report runs/ > report.md      [--plots-dir DIR]
#   one table: rows condition × scenario, columns = metrics averaged over seeds (and the kernel timings);
#   fault table: per fault type, intrusions, hold cascades, time to clear; two PNG plots:
#   intrusions_vs_condition.png, tick_time_vs_airborne.png (from timeline.csv: kernel tick time against airborne count).
```

## 10. Two-tier delivery (film v2, branch `dxv2k/spatialos-nyc`)

One drone = one kernel actor for the whole run: it registers once and flies many times.

### 10.1 State machines

```mermaid
stateDiagram-v2
  direction LR
  state "drone" as D {
    [*] --> CONNECTED: connect
    CONNECTED --> REGISTERED: register
    REGISTERED --> REQUESTED: claim(route)
    REQUESTED --> REQUESTED: -EBUSY, ask for the next free slot
    REQUESTED --> GRANTED: decision 0
    GRANTED --> FLYING: t_depart
    FLYING --> AMENDED: SIG_WEATHER, new claim granted
    AMENDED --> FLYING: old claim released
    FLYING --> LANDED: on its pad or roof
    LANDED --> REQUESTED: way back
    LANDED --> QUEUED: dock, all bays taken
    LANDED --> CHARGING: dock, bay free
    QUEUED --> CHARGING: SIG_SLOT
    CHARGING --> REGISTERED: undock
  }
```

```mermaid
stateDiagram-v2
  direction LR
  state "landing pad (a voxel in the space table)" as P {
    [*] --> FREE
    FREE --> CLAIMED: a granted route ends here
    CLAIMED --> OCCUPIED: touchdown
    OCCUPIED --> FREE: end of the claimed interval
  }
  state "charging bay (count per station)" as B {
    [*] --> EMPTY
    EMPTY --> TAKEN: dock() = 0
    TAKEN --> TAKEN: undock(), first of the queue gets SIG_SLOT
    TAKEN --> EMPTY: undock(), queue empty
  }
```

### 10.2 What is new, and why the existing fields do not serve

| Needed by | Checked first | New |
|---|---|---|
| Registration panel; class limits when the kernel decides on wind | `Actor` has no identity (`id` is a slot number, reused) | `Actor.reg` (the registered record). The altitude limit of the class is **not** new: it is `Actor.geofence` |
| Pad slots | the space table already gives a voxel to one owner per tick | nothing: a pad slot is the pad's voxel in the route's claim, kept until the drone is off the pad |
| Charging queue panel | names table holds records, no counters; claims are space, not bays | `Station.taken`, `Station.queue` beside the station's name record |
| Landing on a roof | the pad record has `position` with z, and the kernel ignored it | nothing stored: the landing layer is the voxel of the pad's own z |
| Weather notice | `/city/zones` no-fly zones have no start, end or wind limit | name record `/city/weather/<id>` with `box, t0, t1, wind` |

All of it is memory of one run; no stored data changes.

### 10.3 Kernel: calls 19 to 21, signals 9 and 10

| # | Call | Result |
|---|---|---|
| 19 | `register(record)`, a plain `dict` with the plain strings `serial` (1 to 64 characters), `class` (a key of `KernelParams.classes`), `home` (station name) | receipt: `{"id", "serial", "class", "home", "ceiling_m", "max_wind_mps", "payload"}`. `-EINVAL` malformed, unknown class or the caller holds claims, `-ENOENT` unknown station, `-EEXIST` serial in use by a live actor or caller already registered. Sets the caller's geofence to the world below `ceiling_m` (cut with the one it has). |
| 20 | `dock(station_name)` | `0` a bay is yours; `n > 0` place in the queue (1 = next). `-ENOENT`, `-EPERM` not registered or not last observed on the ground at one of the station's own pads (K18), `-EEXIST` already docked or queued |
| 21 | `undock()` | `0`; `-EBADF` neither docked nor queued. The first of the queue gets the bay and `SIG_SLOT` |

| Signal | Raised |
|---|---|
| `SIG_WEATHER` = 9 | a notice closes space in one of the actor's accepted claims while it is claimed. Raised once per notice |
| `SIG_SLOT` = 10 | the bay the actor queued for is its own now |

`errno`: `EACCES` 13, `EEXIST` 17. Driver interface: `add_station(station_id, position, bays, pads=()) -> 0 | -errno` (name `/city/stations/<id>`, record `{"kind": "station", "id", "position", "bays", "pads"}`; `pads`: ids of pads added before, else `-ENOENT`; `query` adds `"taken"` and `"queued"`), `add_weather(box, t0, t1, wind) -> notice id > 0 | -errno` (voxel box, ticks, m/s).

| # | Rule |
|---|---|
| K17 | **Weather.** From the notice on, a request with a volume in the box during `[t0, t1)` by an actor whose class has `max_wind_mps < wind` (or that is not registered) gets `-EACCES`, from `claim`'s decision and from `check`. `EMERGENCY` requests are exempt. Accepted claims are left alone until `t0` so that their owners can replace them; at `t0` the kernel takes the part still inside the box from every claim of such an actor that is not protected (K4) and raises `SIG_REVOKE`, cause `weather`. If the voxel an airborne owner is in was in that part, the claim gets it back for `[now, now + conform_grace + 1)` before requests are decided. A claim that is protected at `t0` because its owner is `COMMITTED` or because it is `NONCONFORMING`/`CONTINGENT` is remembered and tried again every tick until `t1`; its `SIG_REVOKE` comes then. Kernel, hold and `EMERGENCY` claims are never touched. At `t1` the notice ends and its name goes. |
| K18 | **Pads with a height.** "On the ground at a pad" = observed in the voxel layer of the pad's own position and, for a pad above layer 0, at most `kernel.on_pad_max_m` from the pad's height. In the column from that layer up but not on the ground, `COMMITTED` as in K11. Claim by name: the column from that layer up. A column has one pad: `add_pad` on a second one is `-EINVAL`. |
| K19 | **Bays** are given back when the actor ends, is lost or undocks. FIFO. An actor can take one only from the ground at a pad of that station (call 20). |

Events: `register` (actor; `serial, class, home`), `dock` (actor; `station, result`), `undock` (actor; `station, next`), `weather` (`id, phase` ∈ `notice, start, end`, `box, t0, t1, wind, actors`: ids sent `SIG_WEATHER` or, at `start`, `SIG_REVOKE`; a claim cut later than `t0` shows in its `signal` event only).

Open: `class` and `serial` are what the actor says; there is no check against a register of owners.

### 10.4 Route (`spatialos.lib.route`)

| # | Rule |
|---|---|
| L9 | `RoutePlanner(grid, static, lib_cfg, layers=None)`: a planner per class with its own cruise layers (heading rule over that list) and speeds (`lib_cfg` with the class's `cruise_speed`, `column_speed`). |
| L10 | Start and end heights are those of the points given (roofs), not 0. |
| L11 | `plan_path(points, t_depart, now=None) -> Route \| None`: consecutive vertical or horizontal legs, rest to rest; `None` on a static voxel. The last vertical leg is `descend`, the first `climb`, others `shift`. `route.points` gives them back. |
| L12 | `amend(route, tau, now, closed, dest=None) -> list[Route]`: the same flight with another end. All candidates share the profile of `route` up to a corner that the drone can still stop at, avoid `closed` (list of `(box, t0, t1)`, voxels and ticks) and buildings, and come sorted by arrival. Ways: straight on in another layer of the class outside the box, around the box to either side, both to `dest` if given. Same `t_depart`: the drone's plan clock runs on. |
| L13 | `next_slot(lib, route, now, max_delay) -> (delay, first_conflict)`: smallest free delay, found by moving past the end of the claims that `check` names. |
| L14 | `route.held(first=0, last=0) -> Route`: the same route whose first and last voxel (the pads) are claimed that many ticks longer before departure and after arrival. |

### 10.5 World and evaluator

| # | Rule |
|---|---|
| W8 | `StubWorld.set_landing(positions (P, 3))`: the floor in these columns is the position's z. Drones rest there. Everywhere else 0. |
| W9 | `StubWorld.add_gusts(box_m, t0_s, t1_s, mean_xy, sigma, tau_s)`: more wind for drones inside the box; own random stream `gusts`. The kernel does not see it. |
| E6 | `Evaluator.set_landing(positions)`: "below `ground_exclusion_m`" is measured from the floor of the column. |

### 10.6 Fleet (`spatialos.fleet`)

`stations.py` places warehouses, sub-stations and houses; `dispatch.py` gives parcels to idle drones and pads to flights; `drone.py` is the drone's program; `sim.py` is `FleetSim(Sim)`; `python -m spatialos.fleet.sim --scenario film_delivery --seed 1 --out runs/film/delivery` writes the files of a run (section 7) plus `fleet.jsonl` and `trace.npz`.

`fleet.jsonl`, one object per line `{"t": tick, "kind", "drone", ...}`:

| kind | more fields |
|---|---|
| `registered` | `serial, class, home` |
| `request` | `claim, from, to` (names), `class, n, t0, delay` |
| `refused` | `claim, code, offer` (ticks or null) |
| `granted` | `claim, t_depart, t_arrive, layer, tries` |
| `departed`, `landed` | `at` (name) |
| `delivered` | `house, parcels`: small on a roof |
| `stocked` | `station, parcels, stock`: big at a sub-station |
| `dock`, `charging`, `charged` | `station, place` |
| `amended` | `notice, way` ∈ `layer, around, divert, back`, `old, new` (claim ids) |
| `waits` | `notice, where` ∈ `hold, roof, station` |

`trace.npz`:

| Array | Content |
|---|---|
| `t`, `off`, `drone`, `pos` | sample k at `t[k]` seconds: rows `off[k]:off[k + 1]`; drone number, float32 metres |
| `drones` | row d = drone number d: class (0 small, 1 big), home station (row of `stations`) ; row 0 unused |
| `serials` | string per drone, same rows |
| `stations` | kind (0 warehouse, 1 sub-station), x, y, z |
| `pads` | station, role (0 big, 1 departure, 2 arrival), x, y, z |
| `houses` | x, y, z, station |
| `claims` | claim id, drone, tick granted, tick cleared (-1), `va, vb` rows of `volumes`, `pa, pb` rows of `points`, `t_depart`, `t_arrive` (rounded up) |
| `volumes` | ix, iy, iz, t0, t1 int32 as granted |
| `points` | corners of the route, metres |
| `stock` | tick, station, parcels, taken bays, queue length: one row at every change |
