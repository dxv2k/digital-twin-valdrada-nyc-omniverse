# Spatial OS proof of concept: implementation spec

Version 0.1, 26 Dec 2026. Written to be handed to a coding agent. It is self-contained: nothing outside this file is needed to start.

(Owner's spec, pasted in chat 2026-12-26, stored verbatim.)

## 0. How to use this spec

- Build the milestones in section 12 in order. Each has acceptance tests; do not start the next until they pass.
- Milestones M0 to M4 need only a CPU and Python. M5 and M6 need a machine with Isaac Sim.
- Every number marked "default" is a proposal and must live in the config file, not in code.
- Where this spec says "verify", the API named has not been checked against the installed version. Read the installed documentation or shipped examples before writing that code.
- If a requirement is contradictory or cannot be met, stop and report it. Do not silently change the design.

## 1. What we are proving

An operating-system-style kernel can hand out shared urban airspace to many drones safely.

- **Claim to test:** with the kernel, 1,000 and then 10,000 concurrently airborne drones fly with far fewer losses of separation than without it, at an acceptable cost in delay, and the kernel keeps up with real time.
- **Result wanted:** one table comparing five conditions (section 9) at two scales, plus the kernel's own timing.
- **Model:** Linux 0.01. Small, fixed tables, one process, no locks. We measure where it breaks instead of designing for scale up front.

### Non-goals for this version

No pricing or valuation of space. No LLM agents. No PX4 or real autopilot. No distributed or multi-process kernel. No optimal multi-agent path planning. No authentication beyond the parent and child rule in section 5.

## 2. Architecture

Four layers, top to bottom. Each talks only to the one below it.

| Layer | What it is | Linux counterpart |
|---|---|---|
| Actor programs | One program per drone, plus fleet operators. Not trusted. | User programs |
| Client library `libspace` | One function per kernel call. Route building, signal handlers. | C library |
| Kernel `spatialos.kernel` | The only holder of the map of who has which space. | Kernel |
| World | The physical city: drones, obstacles, sensors. Stub in stage 0, Isaac Sim later. | Hardware |

Beside them sits the **evaluator**. It reads ground truth from the world and the kernel's event log. The kernel never sees ground truth.

Hard rules:

1. **The kernel imports nothing from the world, Isaac Sim or Omniverse.** Pure Python 3.10+ and numpy.
2. **The kernel is single-threaded.** One call is handled at a time; a tick is atomic. No locks.
3. **The kernel never moves a drone.** It grants, refuses and signals. Actors command their own drones.
4. **The kernel learns about the world only through observations** pushed by drivers: radar detections and actors' own reports.
5. **All tables are fixed size.** A full table returns an error; it never grows and never crashes.

## 3. Units, space and time

- Coordinates: metres, east-north-up, z up, origin at the south-west ground corner of the world.
- Voxel: 20 × 20 × 10 m (default). Index `(ix, iy, iz)`. Packed id `vid = (ix * NY + iy) * NZ + iz`.
- World height 120 m, so `NZ = 12`.
- Kernel tick: 1.0 s (default `TICK_S`). Kernel time `now` is an integer tick count.
- World integration step: 0.1 s (10 substeps per tick).

### Altitude layers (default)

| iz | Height | Use |
|---|---|---|
| 0 | 0 to 10 m | Ground and pads |
| 1 to 3 | 10 to 40 m | Vertical columns over pads only |
| 4, 6, 8, 10 | 40-50, 60-70, 80-90, 100-110 m | Cruise, one layer per heading sector |
| 5, 7, 9, 11 | the layers between | Kept free: hold and contingency only |

Heading sector to cruise layer: 0-90° → iz 4, 90-180° → iz 6, 180-270° → iz 8, 270-360° → iz 10 (heading of the straight line from origin to destination, clockwise from north).

### Static obstacles

A boolean array `static[NX, NY, NZ]`, true where a building occupies any part of the voxel. Loaded from `static_occupancy.npz` (keys: `occ`, `origin`, `voxel_size`). Stage 0 generates a synthetic city (random boxes, heights 10 to 90 m, 25% ground coverage). Stage 1 produces the same file from the USD scene.

## 4. Kernel data structures

All limits are constants in `kernel/limits.py`, defaults shown.

### 4.1 Actor table

`NR_ACTORS = 16384`. One record per slot:

| Field | Meaning |
|---|---|
| `id` | Slot index. Actor 0 is unused. Actor 1 is `init`, the authority, created at boot. |
| `parent` | Actor id of the parent. |
| `state` | `FREE`, `FLYING`, `HOLDING`, `COMMITTED`, `DOWN`, `LOST` |
| `priority`, `counter` | Scheduler fields. Default 15 and 15. |
| `signals` | 32-bit bitmap of pending signals. |
| `handlers_mask` | Which signals the actor has registered handlers for. |
| `alarm` | Tick at which `SIG_ALARM` is raised, or 0. |
| `geofence` | Optional box in voxel indices. All later claims must lie inside. |
| `claims[NR_OPEN]` | `NR_OPEN = 20` claim descriptors (small ints) → claim ids. |
| `last_report` | Last self-reported position, velocity, tick. |
| `last_seen` | Last tick with any observation (report or associated radar track). |
| `usage` | Accounting: calls, claims accepted and rejected, voxel-seconds reserved, signals received. |
| `exit_code` | Set by `end`. |

Actor states:

| State | Meaning | Linux counterpart |
|---|---|---|
| `FLYING` | Connected and active, on the ground before departure or in the air. | RUNNING |
| `HOLDING` | Hovering in a hold volume, waiting for a signal. | INTERRUPTIBLE |
| `COMMITTED` | In a manoeuvre that must not be interrupted (take-off, landing column). Signals other than `SIG_END` stay pending. | UNINTERRUPTIBLE |
| `DOWN` | Ended. Record kept until collected. | ZOMBIE |
| `LOST` | No observation for `LINK_TIMEOUT` ticks. | none |

### 4.2 Claims

`NR_CLAIMS = 65536`. A claim is a set of 4D volumes held by one actor.

- `Volume4D = (ix, iy, iz, t0, t1)`, voxel-aligned, `t0 < t1` in ticks, half-open `[t0, t1)`.
- `MAX_VOLUMES_PER_CLAIM = 4096`. `MAX_HORIZON = 3600` ticks ahead of `now`.
- `mode`: `EXCLUSIVE` only. `SHARED` is a stub that returns `-ENOSYS`.
- `flags`: `EMERGENCY` (served first, may revoke others), `HOLD` (created by `hold`).

Claim life cycle:

| State | Enters when | Leaves when |
|---|---|---|
| `REQUESTED` | `claim` is queued. | Decided at the next tick: accepted, or removed with `-EBUSY`. |
| `ACCEPTED` | No conflict found; volumes inserted. | First observation of the actor inside a volume valid at `now`. |
| `ACTIVATED` | Actor observed inside. | Release, end of last volume, or non-conformance. |
| `NONCONFORMING` | Actor observed outside every volume valid at `now`. `SIG_CONFORM` raised. | Back inside within `CONFORM_GRACE` (default 5 ticks) → `ACTIVATED`. Otherwise → `CONTINGENT`. |
| `CONTINGENT` | Grace expired, or the actor is `LOST`. | Resolved (actor seen inside a hold volume or landed) → `ENDED`. |
| `ENDED` | `release`, natural expiry, revocation completed, or contingency resolved. | Space confirmed clear. |
| `CLEARED` | See 4.4. Volumes removed. Slot freed. | — |

A normal flight goes `REQUESTED → ACCEPTED → ACTIVATED → ENDED → CLEARED`.

Two exceptions to the conformance rule:

- An actor reported on the ground at a pad is never non-conforming. Conformance checking of an `ACCEPTED` claim starts when its first volume becomes valid.
- If the actor never departs, the volumes expire by time and the claim goes to `ENDED`.

### 4.3 Space table

Interface `SpaceTable` (so the implementation can be replaced later):

```
conflicts(volumes, ignore_claim=None) -> list[(vid, t0, t1)]   # first 16 only
insert(claim_id, volumes)
remove(claim_id)
expire(now)            # drop intervals with t1 <= now, unless frozen
freeze(claim_id)       # intervals of this claim never expire by time
unfreeze(claim_id)
occupied_at(vid, t) -> claim_id | STATIC | 0
size() -> number of stored intervals
```

Version 0.1 implementation: `dict[vid] -> list[(t0, t1, claim_id)]`, each list sorted by `t0`, overlap test by bisection, plus the `static` array. This is deliberately the simplest thing; section 10 measures it.

Rules:

- A request conflicts if any of its volumes overlaps in time, in the same voxel, an interval of a different claim, or the voxel is static.
- Acceptance is all-or-nothing.
- Intervals expire by time, except those of claims in `NONCONFORMING` or `CONTINGENT`, which are frozen.

### 4.4 When space is freed

Ended is not the same as free.

- Normal end (actor reported on its destination pad, or released while observed inside remaining volumes that then expire): clear immediately.
- `CONTINGENT` or `LOST`: keep every volume plus a contingency volume (5.4) until radar shows no unassociated object inside it for `CLEAR_TICKS` (default 10) consecutive ticks.
- Voxels with no radar coverage cannot be confirmed clear. They are released after `UNCOVERED_TIMEOUT` (default 120 ticks). **Open design question; log every such release.**
- `init` may clear a claim by authority.

### 4.5 Reaper

A `DOWN` actor's record stays until its parent calls `collect`. If the parent is `DOWN`, `LOST`, `FREE`, or does not collect within `REAP_TTL` (default 60 ticks), the actor is re-parented to `init` and collected at the next tick. This fixes the zombie leak of Linux 0.01.

### 4.6 Names

A small fixed namespace of lasting objects, `NR_NAMES = 8192`:

- `/city/pads/<id>` → a pad: position, column voxels.
- `/city/zones/<id>` → a box of voxels with a kind (`nofly`, `corridor`).
- `/city/sensors/<id>` → a tower: position, range.
- `/city/tracks` → the current track list.

No-fly zones are inserted in the space table at boot as claims owned by `init`.

### 4.7 Tracks

`NR_TRACKS = 32768`. Built each tick from radar detections.

- Associate each detection to the nearest actor's last reported position, extrapolated at constant velocity, within `ASSOC_GATE` (default 15 m).
- Unassociated detections become **unknown tracks**, kept for `TRACK_TTL` (default 5 ticks) after last detection.
- For each unknown track the kernel asks loaded modules (4.8) for keep-out volumes and inserts them as an `EMERGENCY` claim owned by `init`, refreshed each tick.

### 4.8 Modules

Optional objects registered at boot with `kernel.register_module(m)`. Hooks, all optional:

```
on_tick(kernel)
on_unknown_track(track) -> list[Volume4D]
on_claim_request(actor, volumes) -> None | errno     # may veto
```

Ship one module, `modules/predict_cv.py`: for an unknown track, keep-out = voxels within 30 m of its constant-velocity path over the next 10 ticks. Prediction lives here, not in the kernel core. The `on_claim_request` hook is where scoring or valuation can be added later.

## 5. Kernel calls

Eighteen calls. Each has a fixed number. Every call returns `(result, pending_signals)`; a negative result is an error code. Pending signals are cleared from the bitmap once returned.

| # | Call | Does | Copied from |
|---|---|---|---|
| 1 | `connect(parent_credentials) -> actor_id` | Creates an actor record as a child of the caller. Used by an operator for each drone, and by an operator itself as a child of `init`. | fork |
| 2 | `end(code)` | Actor → `DOWN`. Its claims → `ENDED`. Parent gets `SIG_CHILD`. | exit |
| 3 | `collect(child_id=-1) -> (child_id, code, usage)` | Parent collects one `DOWN` child and frees its slot. `-ECHILD` if none. | waitpid |
| 4 | `my_id() -> actor_id` | | getpid |
| 5 | `claim(target, flags=0) -> cd` | Queues a request. `target` is a list of `Volume4D` or a name. Decided at the next tick; until then `read(cd)` gives `REQUESTED`. | open |
| 6 | `release(cd, from_tick=None)` | Gives back the claim, or only its volumes starting at or after `from_tick`. | close |
| 7 | `check(target) -> 0 or -EBUSY + conflicts` | Dry run of `claim`, answered immediately. | access |
| 8 | `query(name_or_cd) -> metadata` | State, owner, volume count, time span; for a name, its record. | stat |
| 9 | `read(name_or_cd, region=None) -> data` | For a claim: state and remaining volumes. For `/city/tracks`: tracks within `region` (a box, at most 400 m on a side). | read |
| 10 | `report(kind, payload)` | `kind=SELF`: own position, velocity, tick. `kind=DETECTION`: objects the actor's own sensors saw. Both are queued as observations for the next tick. | write |
| 11 | `flush()` | Forces the event log to disk. | sync |
| 12 | `geofence(box)` | Restricts the caller's future claims to the box. Can only shrink. Inherited by children connected afterwards. | chroot |
| 13 | `hold() -> cd` | Atomically replaces the caller's active claim with a hold claim (5.3). Actor → `HOLDING`. | pause |
| 14 | `signal(actor_id, sig)` | Raises a signal on another actor. Allowed for `init`, and for an ancestor of the target. Otherwise `-EPERM`. | kill |
| 15 | `on_signal(sig, on: bool)` | Tells the kernel the actor handles this signal. Unhandled `SIG_LAND` and `SIG_END` are enforced by the kernel's default action (5.2). | signal |
| 16 | `alarm(ticks)` | `SIG_ALARM` after that many ticks. 0 cancels. | alarm |
| 17 | `time() -> now` | Also the cheapest check-in for pending signals. | time |
| 18 | `usage() -> counters` | The caller's accounting record. | times |

Any other call number returns `-ENOSYS`.

### 5.1 Error codes

| Code | Meaning |
|---|---|
| `-EBUSY` | Space conflict. |
| `-EAGAIN` | A table is full. |
| `-EINVAL` | Malformed argument, volume outside the world, time in the past or beyond the horizon. |
| `-EPERM` | Not allowed: outside geofence, signalling a non-descendant. |
| `-EBADF` | Unknown claim descriptor. |
| `-ENOENT` | Unknown name. |
| `-ECHILD` | No child to collect. |
| `-ENOSYS` | Not implemented. |

### 5.2 Signals

One bit each. A signal carries no data; the actor calls `read` or `query` to learn more.

| Bit | Signal | Raised when | Default action if not handled |
|---|---|---|---|
| 1 | `SIG_HOLD` | The actor's claim overlaps a contingency or keep-out volume, or an authority asks. | Kernel marks the claim `NONCONFORMING` after `CONFORM_GRACE` if the actor has not called `hold`. |
| 2 | `SIG_RESUME` | The cause of a hold is gone. | Ignored. |
| 3 | `SIG_LAND` | Authority order. | As `SIG_HOLD`. |
| 4 | `SIG_END` | Authority terminates the actor. Cannot be blocked, even in `COMMITTED`. | Actor → `DOWN`; claims → `CONTINGENT`. |
| 5 | `SIG_CONFORM` | Actor observed outside its claim. | Ignored (the grace timer runs). |
| 6 | `SIG_REVOKE` | Part of the actor's future claim was taken by an `EMERGENCY` or hold claim. | As `SIG_HOLD`. |
| 7 | `SIG_ALARM` | Alarm tick reached. | Ignored. |
| 8 | `SIG_CHILD` | A child ended. | Ignored. |

Delivery: only on the return of the actor's next call. An actor that makes no call gets no signal; that silence is what `LINK_TIMEOUT` (default 5 ticks) detects.

### 5.3 Hold

`hold()` must be safe for everyone else:

1. Hold volume = the voxel the actor was last observed in, plus the voxel directly above it in the adjacent free layer, from `now` to `now + HOLD_TTL` (default 30 ticks). Extended each tick while the actor is `HOLDING`.
2. The actor's previous claim is released from `now + 3` ticks onward.
3. If the hold volume overlaps another claim's future volumes, that claim's owner gets `SIG_REVOKE`. Count these as **hold cascades**.
4. The expected manoeuvre is: climb 10 m into the free layer, hover. The cruise lane is then clear behind it.

### 5.4 Contingency volume

For a `CONTINGENT` claim: all voxels within `R = 20 m + V_MAX × (now − last_seen)`, capped at `R_MAX` (default 300 m), around the last known position, all layers, valid `now` to `now + 60`. Recomputed each tick. Owners of overlapping claims get `SIG_HOLD`.

## 6. The tick

`kernel.tick()` does, in this order:

1. `now += 1`.
2. Ingest queued observations. Update `last_report`, `last_seen`, tracks, associations (4.7).
3. Actors with no observation for `LINK_TIMEOUT` → `LOST`.
4. Conformance check for every `ACCEPTED`, `ACTIVATED`, `NONCONFORMING` claim (4.2).
5. Contingency and keep-out volumes: recompute, insert, raise signals (5.4, 4.7).
6. Claim transitions: end, clear, expire (4.4). Reaper (4.5).
7. Alarms.
8. Module `on_tick` hooks.
9. Decide queued `claim` requests in scheduler order (section 7), up to `CLAIMS_PER_TICK` (default 2000) or `CLAIM_BUDGET_S` (default 0.5 s of wall time), whichever comes first. The rest stay queued.
10. Append every state change and decision to the event log (JSON lines: `t, kind, actor, claim, detail`).

All other calls are answered immediately when they arrive, between ticks.

## 7. Scheduler

Decides the order in which queued claim requests are served. Two policies, chosen in config:

- `fcfs`: arrival order.
- `counter` (default), copied from Linux 0.01:
  1. `EMERGENCY` requests first.
  2. Then the request whose actor has the largest `counter`; ties by arrival order.
  3. After an actor's request is decided, `counter -= 1`, not below 0.
  4. When every actor with a queued request has `counter == 0`, set `counter = counter // 2 + priority` for all actors.

An `EMERGENCY` request that conflicts with ordinary claims is accepted; the overlapped claims lose those volumes and their owners get `SIG_REVOKE`. It is refused only against static voxels or another `EMERGENCY` claim.

## 8. Client library and scripted actors

### 8.1 `libspace`

- One Python function per call, same names.
- `Transport` interface with `InProc` (direct function call; used in stages 0 and 1). A socket transport is out of scope until needed for external actors.
- `check_in()`: calls `time()`, runs registered handlers for each pending signal.
- `plan_route(origin_pad, dest_pad, t_depart, speed) -> list[Volume4D]`:
  1. Vertical column over the origin from iz 0 to the cruise layer, at 3 m/s.
  2. Straight line in the cruise layer chosen by heading, at `speed` (default 15 m/s).
  3. Vertical column down over the destination.
  4. Every voxel whose box intersects a tube of radius `R_BUF` (default 8 m: half the separation distance plus 3 m navigation error) around the path is included.
  5. Each voxel's interval is its entry time minus `T_BUF` to its exit time plus `T_BUF` (default 5 ticks).
  6. If the line crosses a static voxel, try the next cruise layer up in the same sector rule (wrap), then fail.

### 8.2 Scripted delivery actor

1. `connect`, register handlers, wait for its spawn tick.
2. `plan_route`, then `claim`. On `-EBUSY`: retry with departure delayed by 5, 10, 20, 40 … ticks, up to `MAX_GROUND_DELAY` (default 600). Then give up and `end(1)`.
3. When `ACCEPTED`: take off at the planned tick. State `COMMITTED` in the columns, `FLYING` in cruise.
4. Every tick: `check_in`, `report(SELF, …)`, send a velocity setpoint to its drone toward the point where the plan says it should be now.
5. Signals:
   - `SIG_CONFORM`: steer to the planned point at up to 1.3 × cruise speed.
   - `SIG_HOLD`, `SIG_REVOKE`: call `hold`, perform the hold manoeuvre, then every 5 ticks try to `claim` a new route from the current position; on success, resume.
   - `SIG_LAND`: `claim` with `EMERGENCY` a column from the current voxel to the ground, descend, `end(2)`.
   - `SIG_END`: stop commanding, `end(3)`.
6. On arrival: `release`, `end(0)`.

A fleet operator actor connects its drones as children and calls `collect` on `SIG_CHILD`.

### 8.3 Reactive layer (used in conditions C and E)

Each tick the actor reads `/city/tracks` within 100 m. For each track, compute the closest point of approach over the next 10 s at constant velocity. If the miss distance is under `D_H` horizontally and `D_V` vertically, the actor with the higher id sets its speed to zero until the prediction clears. No lateral manoeuvre in this version.

## 9. World, sensors, scenarios, evaluator

### 9.1 `World` interface

```
reset(seed)
spawn(drone_id, position)
set_velocity_setpoint(drone_id, v_xyz)
step(dt)                                 # advances all drones
true_states() -> ids, positions, velocities   # evaluator only
radar_detections() -> list[(position, radial_velocity, tower_id)]
remove(drone_id)
```

### 9.2 `StubWorld` (stage 0)

- Point mass per drone. Velocity follows the setpoint with a first-order lag (time constant 0.5 s), acceleration limit 5 m/s², speed limit `V_MAX` 20 m/s.
- Disturbance: per-drone wind as a slowly varying random velocity, standard deviation `WIND_SIGMA` (default 0.5 m/s; 0 disables).
- Radar towers on a square grid, spacing 600 m, height 30 m, range 500 m. Each tick each object in range is detected with probability 0.95, position noise 2 m standard deviation. No line-of-sight test in stage 0.
- Vectorised with numpy. No per-drone Python loop in `step`.

### 9.3 Fault injection

| Fault | Effect | Default rate |
|---|---|---|
| Lost link | Actor stops making calls; drone keeps flying its last setpoint for 20 s, then hovers. | 0 (set per scenario) |
| Drift | Drone gets a constant 3 m/s lateral bias for 30 s. | 0 |
| Rogue | An object that never connects flies a straight line across the world at a cruise layer. | 0 |

### 9.4 Scenarios

| Name | World | Pads | Airborne target | Purpose |
|---|---|---|---|---|
| `s_small` | 1 × 1 km | 40 | 50 | Tests and debugging |
| `s1k` | 4 × 4 km | 400 | 1,000 | First scale |
| `s10k` | 10 × 10 km | 2,500 | 10,000 | Second scale |

- Pads are placed at random on free ground voxels, at least 100 m apart.
- Trips: random pad pairs at least 500 m apart. Poisson arrivals with rate = airborne target ÷ mean trip duration.
- Run: 600 s warm-up, then 1,800 s measured.

### 9.5 Conditions

| Id | Routes | Kernel claims | Reactive layer |
|---|---|---|---|
| A | Direct, random cruise layer | no | no |
| B | Layers by heading | no | no |
| C | Layers by heading | no | yes |
| D | Layers by heading | yes | no |
| E | Layers by heading | yes | yes |

In A to C actors still `connect` and `report`, so tracks exist, but never `claim`.

### 9.6 Evaluator

From ground truth at every 0.1 s substep, using a spatial hash. Drones below 2 m (on a pad) are excluded from pair checks, and a drone is removed from the world when its actor ends on the ground.

| Metric | Definition |
|---|---|
| Intrusions | Pair episodes closer than `D_H = 10 m` horizontally and `D_V = 5 m` vertically. Per 1,000 flight-hours. |
| Collisions | Pair episodes closer than 1.5 m, and drones inside static voxels. |
| Delay | Arrival time minus the unimpeded direct-flight time: mean and 95th percentile. |
| Ground delay | Departure minus spawn. |
| Completed flights per hour | |
| Rejected ratio | Rejected ÷ decided claim requests. |
| Hold cascades | Count of `SIG_REVOKE` caused by hold claims. |
| Non-conformance | Count and mean duration. |
| Time to clear | Ticks from `CONTINGENT` to `CLEARED`. |

From the kernel:

| Metric | Definition |
|---|---|
| Tick time | Wall time of `tick()`: median, 99th percentile, maximum. |
| Tick overruns | Ticks taking longer than `TICK_S`. |
| Claim decision time | Per request: median and 99th percentile. |
| Queue length | Requests left queued at the end of each tick. |
| Table sizes | Intervals in the space table, actors, claims, tracks: peak values. |
| Real-time factor | Simulated seconds ÷ wall seconds for the whole loop. |

## 10. Runner and outputs

Loop for each tick:

1. `world.step` (10 substeps); evaluator samples ground truth at each substep.
2. Sensors → observations queued to the kernel.
3. Every actor steps once (check-in, report, calls, setpoint).
4. `kernel.tick()`.

Command line:

```
python -m spatialos.run --scenario s1k --condition E --scheduler counter --seed 1 --out runs/s1k_E_1
python -m spatialos.sweep --scenarios s1k s10k --conditions A B C D E --seeds 1 2 3
python -m spatialos.report runs/ > report.md
```

Each run writes `config.yaml` (resolved), `metrics.json`, `events.jsonl`, `timeline.csv` (per-tick kernel timings and counts). `report.md` holds one table: rows are condition × scenario, columns are the metrics above averaged over seeds, plus two plots (intrusions versus condition; tick time versus airborne count).

Same seed and config must give identical `metrics.json`, excluding wall-time fields.

Performance rule: write it simply first, measure, then fix only the top hotspot shown by a profiler. If `s10k` cannot run in real time, report the measured numbers and the hotspot. That is a valid result, not a failure.

## 11. Repository layout

```
spatialos/
  kernel/      limits.py errno.py actors.py claims.py space_table.py tracks.py
               names.py signals.py scheduler.py conformance.py kernel.py
  modules/     predict_cv.py
  lib/         libspace.py transport.py route.py
  actors/      delivery.py operator.py rogue.py reactive.py
  world/       base.py stub.py city.py faults.py
  eval/        evaluator.py metrics.py
  isaac/       bridge.py isaac_world.py voxelize_usd.py overlay.py     # M5 onward
  run.py sweep.py report.py
configs/       defaults.yaml s_small.yaml s1k.yaml s10k.yaml
tests/
```

Dependencies: numpy, pyyaml, pytest, matplotlib. Nothing else in `kernel/`.

## 12. Milestones and acceptance tests

### M0: skeleton
Config loading, grid maths, synthetic city, `static_occupancy.npz` round trip.
- Voxel ↔ position conversions are exact inverses on voxel centres.

### M1: kernel core
Actor table, claims, space table, tick, signals, scheduler, names, event log.
- **Exclusivity (property test):** after any random sequence of claims and releases, no two accepted claims overlap in any voxel and time.
- All-or-nothing: a request with one conflicting volume inserts nothing.
- Unknown call numbers and `SHARED` mode return `-ENOSYS`.
- Filling each table returns `-EAGAIN`; the kernel keeps running.
- `geofence` cannot be widened; a claim outside it returns `-EPERM`.
- `signal` from a non-ancestor returns `-EPERM`.
- Reaper: a `DOWN` actor whose parent is gone is collected within `REAP_TTL + 1` ticks.
- `counter` scheduler: with two actors of priority 15 and 5 each queuing many requests, service counts over 1,000 decisions are in ratio about 3:1.

### M2: one condition end to end
`libspace`, delivery actor, `StubWorld`, evaluator, runner. Scenario `s_small`, condition D.
- All flights complete or are rejected with a logged reason.
- With `WIND_SIGMA = 0` and no faults: **zero intrusions and zero collisions.**
- With `WIND_SIGMA = 0.5`: zero collisions; any intrusion is a bug in buffers, to be explained.
- Determinism test passes.

### M3: all conditions and scale
Conditions A to E, reactive layer, sweep, report.
- `s1k` runs for all five conditions and three seeds; `report.md` is produced.
- Target: `s1k` condition E at real-time factor ≥ 1 on one CPU core. If missed, profile and fix the top hotspot, repeat up to three times, then report.
- `s10k` condition E: run and report whatever the numbers are.

### M4: faults and conformance
Lost link, drift, rogue; contingency volumes; hold; clearing.
- Lost link: claim is `CONTINGENT` within `LINK_TIMEOUT + CONFORM_GRACE + 1` ticks; no volume of it is freed before the clear rule is met; every actor whose claim overlaps gets `SIG_HOLD` in the same tick.
- Drift: `SIG_CONFORM` raised within 2 ticks of leaving the claim; back to `ACTIVATED` if the actor recovers in grace.
- Rogue: keep-out claim exists within 2 ticks of first detection; overlapping actors are signalled; with condition E, zero collisions with the rogue in `s_small` over 20 seeds.
- Hold: a holding drone causes no intrusion with traffic behind it in the same lane.
- Report gains a fault table: per fault type, intrusions, hold cascades, time to clear.

### M5: Isaac Sim as the city (needs GPU machine)
Everything runs inside one Isaac Sim standalone Python script; the kernel is imported unchanged.
- `voxelize_usd.py`: reads a USD stage, handles `metersPerUnit` and up-axis, writes `static_occupancy.npz`. Any correct method is acceptable (triangle-box tests on mesh points, or a mesh library). Verify by overlaying occupied voxels on the scene.
- `IsaacWorld` implements `World`: drone motion still comes from the `StubWorld` dynamics; positions are pushed each tick to one instanced prim set (a point instancer with one small prototype mesh). **Verify** the fastest supported way to update many instance transforms in the installed version.
- Lockstep: the runner advances one kernel tick, then steps Isaac Sim a fixed number of frames, then reads sensors. Isaac Sim never advances on its own clock.
- Radar: a few RTX radar prims on towers replace the stub radar inside their range. **Verify** the radar API, the need to enable Motion BVH, and the point-cloud annotator against the installed version's radar documentation and shipped standalone examples. Cluster returns on a 5 m grid into detections.
- Fallback: if RTX radar is unavailable or too slow, keep the stub radar and add a line-of-sight test by ray cast against the scene. Record which was used.
- Overlay: draw the claimed voxels nearest the camera (at most 5,000) and colour drones by actor state.
- Acceptance: `s_small` condition E runs with the same metrics, within noise, as stage 0 when the stub radar is used; a recorded video or image sequence of `s1k`; a measurement of frame rate versus instance count at 1,000, 5,000 and 10,000.

### M6: a few drones with real dynamics (outline)
- Replace 5 to 20 drones with rigid bodies driven by a simple velocity controller. No autopilot.
- Measure response time to `SIG_HOLD` and `SIG_LAND`, and non-conformance under overshoot.
- Detailed spec to be written after M5 results.

## 13. Open decisions (defaults chosen, change in config)

| Decision | Default | Why it is open |
|---|---|---|
| Voxel size | 20 × 20 × 10 m | Trades capacity against table size. |
| Separation | 10 m horizontal, 5 m vertical | Depends on drone size and navigation error. |
| Tick | 1 s | Trades reaction time against kernel load. |
| Free layers | Every second layer | Halves cruise capacity; published results suggest it pays for itself in safety. |
| Clearing without radar coverage | Timeout 120 ticks | No sensing means no proof of clear. |
| Hold manoeuvre | Climb into free layer | Alternative: hover in lane. |
| Scheduler accounting | Per actor | Per operator would be fairer between fleets. |
| State names | As listed | Proposal, not a standard. |

## 14. Definition of done for the first hand-in

M0 to M4 pass, and `report.md` exists with the five-condition table for `s1k` and `s10k`, the fault table, and the two plots. That is the result to show; M5 adds the picture.
