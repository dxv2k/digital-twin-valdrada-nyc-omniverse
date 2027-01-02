# Spatial OS: concepts, and where each one comes from

This table lists every concept of the slide deck (`spatialos-slides.pdf`) and of the report (`spatialos-report.pdf`). Literature checked on 27 and 28 Dec 2026. Citation keys are those of `refs.bib`.

## Terms

The deck and the report use the terms of `glossary.tex`; this file and the code use the older names.

| Term in the deck and the report | Name here and in the code |
|---|---|
| agent (UAV in all runs); client | actor; drone; body |
| cell; time step | voxel; tick |
| reservation; operating system (OS) | claim; kernel |
| observation tower | radar tower (`world.radar`), sensor |
| operator AI; price of a cell | not in the code; `actors/operator.py` and `fleet/dispatch.py` are an operator with fixed rules |
| request, rejected request, withdrawal | `claim`, `-EBUSY`, `SIG_REVOKE` |
| notification | signal |
| loss of separation | intrusion |
| lost link; take-off or landing | `LOST`; `COMMITTED` |
| off-nominal volume (contingent agent, unknown object) | contingency volume, keep-out |
| collision interval | blocking interval |
| landing site | pad |
| withdrawals caused by a hold | hold cascade |
| scenarios S, M, L | `s_small`, `s1k`, `s10k` |

## How a label is given

| Label | Rule |
|---|---|
| **Introduced** | A search with the queries listed below found no source that has the same rule. The parts are known; the combination or the rule is ours. "Not found" is not proof that it does not exist. |
| **Re-used, changed** | A source has the principle. The last column says exactly what we changed. |
| **Re-used** | Taken as it is. |

What we do **not** claim, because prior work has it: exclusive ownership of 4D cells by a central service (IBM patents with priority in 2016, `blomberg2019drone`, `butler2020drone`; AirMatrix, `dai2021airmatrix`), accept or reject of a whole space-time request (`dresner2008multiagent`; EU 2021/664, `eu2021uspace`), freeing space only when it is confirmed empty (railway track circuits, `robinson1872signaling`; `zahed2026resilient`), and the phrase "operating system for airspace" (`altitudeangel2018guardian`, `li2024building`, `flyward2026sky`). "SpatialOS" is also the name of an unrelated product (`russell2015spatialos`).

## The resource: space over time

| # | Concept | Origin | Source | What we changed | In the code | Evidence |
|---|---|---|---|---|---|---|
| C1 | **Space-time voxel**: a fixed box of air (20 × 20 × 10 m) for one tick (1 s) is the unit that is handed out | Re-used | AirMatrix blocks `dai2021airmatrix`; air parcels `foina2015airparcel`. A page frame is only a loose analogy (`kilburn1962onelevel`): fixed unit, one owner, but no address translation and no swapping | – | `spatialos/grid.py` | Voxel size was not varied: not yet measured |
| C2 | **Claim**: the set of 4D volumes `(ix, iy, iz, t0, t1)` that one drone holds, named by a small number | Re-used, changed | Operational intent `astm2021f3548`; 4D trajectory `icao2005gatmoc`; file descriptor `ritchie1974unix` | Voxel rows instead of polygons; a claim is exclusive (in NASA's UTM model a volume is not a reservation, `johnson2020conflict`); held through a descriptor | `kernel/claims.py`, `Claim`; `lib/route.py`, `RoutePlanner._tube` | Time buffer 5 → 2 ticks: 180 → 253 drones in the air, 0 intrusions (`appendix-variations.md`) |
| C3 | **Space table**: every voxel and tick has at most one owner | Re-used | Reservation table `silver2005cooperative`; intersection tiles `dresner2008multiagent`; occupancy ≤ 1 `dai2021airmatrix`; exclusive cell locks `blomberg2019drone` | – (implementation: sorted intervals per voxel, bisection) | `kernel/space_table.py`, `DictSpaceTable` | 0 intrusions in all fault-free runs with claims (`report.md`) |
| C4 | **Atomic request with expiry**: a request is granted whole or refused whole; every volume expires | Re-used | Collective request `havender1968avoiding`; lease `gray1989leases`; authorisation free of 4D intersection `eu2021uspace` | – | `kernel/kernel.py`, `_decide_one`; `space_table.py`, `expire` | 97.4 % of the requests refused, 79.8 % of the flights given up at `s1k` (`report.md`) |

## The interface

| # | Concept | Origin | Source | What we changed | In the code | Evidence |
|---|---|---|---|---|---|---|
| C5 | **System-call interface for airspace**: 21 numbered calls, negative error codes, a process-like actor table | **Introduced** | Parts: system calls `ritchie1974unix`, `torvalds1991linux`. Nearest: request/release protocol on 4D volumes `hsieh2020skytrakx`; a design note for a "spatial-exclusion kernel" `chaudhary2026deconflict`; "operating system" as a metaphor `flyward2026sky` | The resource behind the calls is space, not memory or files. The boundary is a Python call in one process, not hardware protection | `kernel/kernel.py`, `syscall`; `kernel/calls.py`, `errno.py` | Decision 302.4 µs median at `s1k` (`report.md`). Whether this interface helps programmers: not yet measured |
| C6 | **Signals delivered with call results**: one bit each, delivered with the result of the drone's next call | Re-used, changed | UNIX signals `ritchie1974unix`, `manpages2026signal` | Meanings (`SIG_HOLD`, `SIG_CONFORM`, `SIG_REVOKE`, `SIG_WEATHER` …); a drone without a handler for `SIG_HOLD` or `SIG_REVOKE` has 5 ticks to call `hold`, then its claim is frozen (a registered handler that does nothing is not caught) | `kernel/signals.py`; `kernel.py`, `raise_signal` | 8,148 `SIG_REVOKE` by holds at `s1k` with lost links (`report.md`). Delay from signal to reaction: not yet measured |
| C7 | **Conflict response with blocking interval**: `check` returns `(voxel, t0, t1)`; the client computes the next free departure | Re-used, changed | Conflict response `interuss2021utmapi`; safe intervals `phillips2011sipp`; ground delay `odoni1987flow` | Blocking intervals come back per voxel in the same answer; the search for a slot is in the client library, not in the kernel | `kernel.py`, `_sys_check`; `lib/route.py`, `next_slot` | 74 % of the delivery flights left at an offered slot (`data/film_delivery_metrics.json`) |

## Faults and physical occupancy

| # | Concept | Origin | Source | What we changed | In the code | Evidence |
|---|---|---|---|---|---|---|
| C8 | **Claim life cycle and conformance**: accepted, activated, non-conforming, contingent, ended | Re-used, changed | `astm2021f3548`; `eu2021uspace` Art. 13 | One arbiter instead of several service suppliers; `REQUESTED` and `CLEARED` added; a non-conforming claim is frozen | `kernel/conformance.py`, `check`, `grace` | The 3 m/s drift fault caused 0 non-conformances (the controller absorbs it), so it does not test the rule (`WORKLOG.md`, issue 18); gusts without a notice caused 3,322 (`data/film_wind_blind_metrics.json`) |
| C9 | **Release on confirmed vacancy**: the space of a lost drone is freed after 10 ticks in a row without a radar object in it; voxels without radar cover after 120 ticks, logged | Re-used, changed | Track circuit `robinson1872signaling`, `cfr2025signal`; cells confirmed vacant `zahed2026resilient`; delayed reuse in memory `mckenney1998rcu`, `michael2004hazard`; lock-delay `burrows2006chubby` | Negative radar evidence for a lost drone; a separate, logged rule where there is no radar | `kernel/conformance.py`, `clear_rule` | With landing after 60 s: 48.9 ticks to clear on average, 164 at most (`s1k`, D). Uncovered releases: 0 in every run, so that rule was never exercised (`report.md`) |
| C10 | **Separate timers for liveness and position**: `last_call` decides whether it is lost; `last_seen` decides how large the closed volume is, R = 20 m + 20 m/s · (now − last_seen), at most 300 m | **Introduced** (the split) | Parts: heartbeat `chandra1996unreliable`, `mavlink2026heartbeat`; off-nominal volumes `astm2021f3548`; reachable sets `mitchell2005reachable` | F3548 uses missing position data for both; we separate liveness of the program from position of the body | `kernel/kernel.py`, `tick` step 3, `_lost`; `conformance.py`, `update_volumes` | The radius rule is the known reachable set of a drone of limited speed (`mitchell2005reachable`, `chen2019robust`); only the split of the two times is without a source. The split against one timer: not yet measured (the option `kernel.contingency_clock` exists, no run finished). The 300 m cap ends the worst-case bound after 14 s |
| C11 | **Occupancy-based protection**: an emergency request takes future space only, never space where a body is or may be | Re-used, changed | Occupied cells stay protected `zahed2026resilient`; approach and route locking `cfr2025signal`; non-preemptible resources `coffman1971deadlocks` | "May be there" also covers hold volumes, frozen claims and take-off and landing columns | `kernel/claims.py`, `Claim.protected`, `HoldProtected`, `KernelProtected` | 15 pair collisions in one of 20 runs with lost links and landing (`data/round1.json`, seed 18), 0 in the other fault runs. Without the rule: not yet measured |
| C12 | **Inferred take-off and landing state** (`COMMITTED`), in which signals wait | **Introduced** (the combination) | Parts: uninterruptible sleep `torvalds1991linux`, `bell1975v6slp`; automatic activation `astm2021f3548`; advisories inhibited near the ground `eurocontrol2025acas` | The state comes from observation, not from a call; it both defers signals and protects the claim | `kernel/kernel.py`, `_ingest`, `syscall` | Not yet measured by itself |
| C13 | **Atomic hold request**: one call, `hold()`, swaps the route for a hover volume (own voxel + free voxel above); **hold cascade** = owners whose claim it cuts | **Introduced** (the call and the count) | Parts: off-nominal volumes may overlap others `astm2021f3548`; holding as an update of an authorisation `easa2022uspace`; domino effect `hoekstra2002freeflight`, `sedov2017decentralized`. Nearest: after an out-of-control report, locks in the area are overridden and the affected flights rerouted (`blomberg2019drone`, `butler2020drone`, process 800); flights interrupted by emergency preemption are counted (`zahed2026resilient`, Table IV); cascades of replanning after brief nonconformance (`sabet2026tactical`) | One atomic call; the rest of the route is free after 3 ticks; the owners cut are signalled and counted | `kernel/kernel.py`, `_sys_hold`, `_revoke_for_hold` | 8,148 cascades per run at `s1k` with lost links; flights completed 1,786 → 289 (`report.md`); 312 of 5,074 holds overshot their voxel (`WORKLOG.md`) |
| C14 | **Keep-out volume for an unknown object**, computed by a module | Re-used, changed | Moving geofence `zhu2016geofencing`; security hooks `wright2002lsm`; policy apart from mechanism `levin1975policy` | The prediction is a replaceable module; the kernel only inserts the volume and signals the owners | `modules/predict_cv.py`; `kernel.py`, `_update_keepouts` | 0 collisions with rogue objects over 20 seeds (`WORKLOG.md`); flights completed 1,786 → 974 at `s1k` (`report.md`) |
| C15 | **Weather restriction with replacement period** | Re-used, changed | Dynamic restriction `eu2021uspace`, `easa2022uspace`; make-before-break `awduche2001rsvpte`; NOTAM `faa2026notam` | Old claims stay valid until the closing time so that owners can swap them; then the kernel cuts what is left; depends on the wind limit of the drone's class | `kernel/weather.py`; `kernel.py`, `_update_weather`, `_cut_weather`; `lib/route.py`, `amend` | Intrusions 23 → 0, collisions 162 → 0 against the same wind without a notice, one seed (`data/film_wind*_metrics.json`) |

## Supporting concepts (appendix of the deck)

| # | Concept | Origin | Source | What we changed | In the code | Evidence |
|---|---|---|---|---|---|---|
| C16 | Actor table, parent and child, reaper | Re-used, changed | `ritchie1974unix`, `ieee2024posix`, `torvalds1991linux` | An ended actor is also collected when its parent is alive but silent for 60 ticks. From reading its code, Linux 0.01 never frees a child that was already a zombie when its parent ended | `kernel/actors.py`; `kernel.py`, `_reaper` | Unit test only |
| C17 | Counter scheduler | Re-used, changed | `torvalds1991linux` (`counter = counter/2 + priority`); feedback scheduling `corbato1962ctss` | The counter falls per decided request, not per clock tick | `kernel/scheduler.py`, `CounterScheduler` | All runs used it; against arrival order: not yet measured |
| C18 | Cruise layer by heading, empty layers between | Re-used | Semicircular rule `icao1990annex2`; Metropolis layers `sunil2016structure` | – | `grid.py`, `cruise_layer_for_heading` | 94.2 % of the flights end up in the top layer at `s1k` (B), because buildings block the lower ones (`nyc.md`) |
| C19 | Planning and ground delay in the client library | Re-used | Ground holding `odoni1987flow`; first free departure `sacharny2019lane`, `bertram2021fastmdp` | – | `lib/libspace.py`, `lib/route.py`, `actors/delivery.py` | Ground delay 206.4 s on average at `s1k`, D (`report.md`) |
| C20 | Pads as voxels, charging bays as a counted queue | Re-used | Counting semaphore `dijkstra1968cooperating`; vertiport capacity `vascik2019vertiport`, `guerreiro2020vertiport` | A free bay is announced by a signal instead of waking a sleeper | `kernel/stations.py` | First conflict in a pad column: 42.0 % of the refusals at `s1k` (`nyc.md`) |
| C21 | Geofence that can only shrink and is inherited | Re-used | `chroot` `bell1979v7chroot`; UAS geofence `stevens2015geofencing` | – | `kernel.py`, `_sys_geofence` | Unit test only |
| C22 | Names for pads, zones, sensors | Re-used | `ritchie1974unix`, `pike1992namespaces` | Simpler: path-like keys in one flat table, no hierarchy | `kernel/names.py` | – |
| C23 | Fixed tables; a full table is an error | Re-used | `torvalds1991linux` | – | `kernel/limits.py` | Peak 1,074,931 of 8,388,608 intervals at `s10k` (`report.md`) |
| C24 | Voxel-seconds as the unit of use | Re-used | m³·s `carraminana2025fair`; `times` `ieee2024posix` | – | `kernel.py`, `_sys_usage` | Counted per drone, not in the reports: not yet measured |
| C25 | Event log | Re-used | Append-only trace. Not a write-ahead log (`mohan1992aries`): nothing is recovered from it | – | `kernel/eventlog.py` | Source of all kernel counts |
| C26 | Last-second avoidance in the drone (stop at a predicted miss) | Re-used | `kuchar2000review`, `kuchar2007tcas` | – | `actors/reactive.py` | Without claims it does not help enough: 10,143 pair collisions (C) against 9,188.3 (B) at `s1k`. With claims it changes nothing at `s1k`: D = E (`report.md`) |
| C27 | The kernel sees observations only; a separate evaluator sees the truth | Re-used | Surveillance by reports and radar `astm2021f3548`, `eu2021uspace` | – | `kernel/tracks.py`; `eval/evaluator.py` | – |

## Planned, not built

| # | Concept | Origin | Source | State |
|---|---|---|---|---|
| V | **Value of a cubic metre**: flow (how many objects can pass) + attention (how many people look at it) + position in the network (how many routes must cross it) | The question is the professor's. The parts are re-used: betweenness `freeman1977betweenness`; isovist `benedikt1979isovist`; audience of a billboard `zhang2018billboard`; a cost per airspace cell without bids exists, `carraminana2025fair` | Prices by auction `leet2024safe`, `seuken2022market`, `skorup2019auctioning` | No code, no data, no result |

## Related work that solves the same conflict in another way

Kamm, Terpin and D'Andrea, `kamm2026contact`: all trajectories are bent together. Central, in one batch, with known starts, goals and a common horizon; double-integrator motion; no obstacles; most experiments in the plane. One million robots in 525.4 s. We share the space-time view (their figure 1 draws trajectories as tubes in space-time; our claims are volumes in space-time). We do not bend paths: the kernel grants, refuses or holds, online, as requests arrive, and with faults. A planner of this kind inside `libspace` is future work; nothing of it is built.

## Failure handling in the related schemes

Read in the documents on 28 Dec 2026; basis of the gap table in the deck and the report. Failure of the owner is not a new topic; the gap is the combination.

| Scheme | What happens when a body fails |
|---|---|
| `astm2021f3548` | States Nonconforming and Contingent, off-nominal volumes, notification of relevant suppliers. How the volume grows is not specified |
| `blomberg2019drone`, `butler2020drone` | Out-of-control report: locks in the affected area overridden, affected flights rerouted |
| `dai2021airmatrix` | The server compares planned with actual block use; the planning algorithm has no failure case |
| `dresner2008multiagent` | Section 5: after a crash no further reservation is granted; restart is left to future work. Simulated on 3 and 6 lanes |
| `zahed2026resilient` | Keep-out cone of 3 to 15 m radius below the failure, local replanning, release of cells confirmed vacant. The specifications are design requirements, not verified |
| `hsieh2020skytrakx` | A violation is reported; the safety proof assumes that none occurs |
| `ma2017delay` | Random delays only |
| `kamm2026contact` | None |

## Searches behind the four "Introduced" labels

| # | Queries |
|---|---|
| C5 | "airspace operating system" drones kernel system call · "operating system for drones" airspace time-space reservation UTM kernel · "space as a resource" kernel robots system calls · UTM volume reservation system call claim release errno · patents: operating system airspace drone system calls reserve 4D volume kernel · "sky operating system" OR "airspace OS" 4D reservation · kernel abstraction physical space lock like memory allocation · arXiv 2025/2026 operating system physical space agents claim volumes leases · low-altitude operating system spatiotemporal resources (English and Chinese) |
| C10 | lost-link contingency volume radius grows with time since last position · heartbeat timeout distinct from position timeout, declared lost while tracked by radar · patent uncertainty region expands with time since last position · MAVLink heartbeat failsafe vs position report timeout · reachable set reservation lost drone grows over time · uncertainty circle radius r0 + vmax (t − t_last) · failed drone lost communication expanding sphere |
| C12 | detect take-off and landing state from telemetry, suppress alerts during landing · TCAS/TAWS alert inhibition near the ground · TASK_UNINTERRUPTIBLE signals deferred · automatic activation of an operational intent on movement |
| C13 | hover in place request atomically replaces flight plan reservation, notify displaced drones · cascading holds knock-on effect UTM simulation · patent hover release remaining airspace after time · make-before-break reservation replan · F3548 replan activated operational intent |

Not opened, only metadata or abstract seen: `levin1975policy`, `mohan1992aries`, `kilburn1962onelevel`, `mitchell2005reachable`, `zhu2016geofencing`, `stevens2015geofencing`, `hoekstra2002freeflight`, `kuchar2000review`, `kuchar2007tcas`, `odoni1987flow`, `vascik2019vertiport`, `guerreiro2020vertiport`, `phillips2011sipp`, `freeman1977betweenness`, `benedikt1979isovist`, `zhang2018billboard`, `altitudeangel2018guardian`, `sabet2026tactical`. `mavlink2026heartbeat` and `eurocontrol2025acas` were seen as search extracts. ASTM F3548-21 is sold by ASTM; its state names were read in the open API and in a preview copy.

## Works added on 28 Dec 2026 for the operator side (round 4)

`carraminana2025fair`: opened again for the cost of airspace by place and time (tokens per flight). `verschuur2025chokepoints`: abstract, and the author correction of 2026; its loss figures were corrected, so none is quoted. `he2024pricing`, `pang2020risk`: abstract only.

## Works added on 28 Dec 2026 (round 1 of the review), read before citing

`pradeep2026contingent`, `pradeep2025wind`, `kuo2024safety`, `chen2019robust` (arXiv version), `munoz2026residual`, `sacharny2022lane`, `evans2020fairness`, `liu2024capacity`, `liu2025rejection`, `bulusu2017threshold`. Named by the review but not read, and therefore not cited: NASA/TM-20205006337 (Rios et al., 2020) and 10.1109/TITS.2020.3019397 (Ho et al., 2022).
