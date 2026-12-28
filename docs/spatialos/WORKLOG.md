# Spatial OS PoC: worklog

Branch `dxv2k/spatialos-poc`, from `origin/develop` at `e4f0659`. Spec: `poc-spec-v0.1.md`. Contracts: `DESIGN.md`.

## Open issues for the owner

Each entry: spec section, what conflicts or is missing, the options, and the option taken to keep going.

| # | Spec | Issue | Options | Taken (most conservative) |
|---|---|---|---|---|
| 1 | §0 vs §4 | §0: every default "must live in the config file, not in code". §4: "All limits are constants in `kernel/limits.py`". | (a) table sizes in code only; (b) in config only; (c) constants in `limits.py`, optional `limits:` override in config. | (c). Table sizes are the constants of `limits.py`; all other defaults are in `configs/defaults.yaml` and have no fallback in code. |
| 2 | §4.1 vs §5.2, M4 | `LOST` = "no observation for `LINK_TIMEOUT`", and an associated radar track counts as an observation (§4.1). But §5.2 says `LINK_TIMEOUT` detects the silence of an actor that makes no call, and M4 wants `CONTINGENT` within `LINK_TIMEOUT + CONFORM_GRACE + 1` ticks of a lost link. A coasting drone stays radar-associated for about 20 s, so the §4.1 reading misses the M4 bound. | (a) LOST on no observation of any kind; (b) LOST on no call. | (b): `LOST` when no call for more than `LINK_TIMEOUT` ticks. `last_seen` (report or associated detection) only drives the contingency radius. DESIGN K2. |
| 3 | §4.1 | No call puts an actor in `COMMITTED`. | (a) add a call; (b) add a field to `report`; (c) kernel infers it. | (c): in a pad column above the ground layer and slower than `kernel.committed_max_hspeed` (2 m/s) horizontally. DESIGN K11. |
| 4 | §9.1 | The `World` interface has no way for an actor to read its own position, which it must `report`. | add `own_state(drone_id)`. | Added `own_state`, `has`, `towers` to the interface (`world/base.py`). Stage 0 returns the truth (no navigation error). |
| 5 | §5 call 5 | `claim(name)`: no time span is given for a claim by name. | — | `[now, now + HOLD_TTL)`. No PoC actor claims by name. DESIGN K10. |
| 6 | §5.3, §5.4, §7 | What happens where a hold, a contingency volume, a keep-out and existing claims overlap is not fully specified (who keeps the voxel). §7 says an `EMERGENCY` request "is refused only against static voxels or another `EMERGENCY` claim". | (a) §7 literally: an `EMERGENCY` request cuts hold claims, frozen claims and columns in use; (b) protect those. | (b). One owner per voxel and tick; DESIGN K4. **Deviation from §7:** an `EMERGENCY` request is also refused (`-EBUSY`) against hold claims, `NONCONFORMING`/`CONTINGENT` (frozen) claims, no-fly zones, keep-outs, contingency volumes and claims whose owner is `COMMITTED`, because a drone is or may be physically there. This can refuse a `SIG_LAND` column; the actor then tries further along its route. A hold always keeps the voxel its drone is in. |
| 7 | §8.1 | A plan with instant velocity changes at the column/cruise corners cannot be flown (5 m/s² limit): the drone would leave its claim at every corner. | (a) fly it anyway and count non-conformance; (b) plan with speed ramps. | (b): trapezoid profile with `lib.plan_accel` = 2.5 m/s² (config). Also `actor.track_speed_factor` = 1.1 so a drone can catch up with its plan against wind. DESIGN L2, A5. |
| 8 | §9.3 | Fault rates have no unit; a lost-link drone "then hovers" with no end. A drone hovering for ever keeps a 300 m contingency volume for ever, so "time to clear" is never measured. | (a) hover for ever (spec); (b) autoland. | (a) is the default. `faults.lost_link.autoland_after_s` (null by default) adds (b) as a labelled extra run. Rates are per airborne flight-hour (rogue: per hour). |
| 9 | §3 city, §8.1 step 6 | Buildings are 10–90 m (layers iz 0–8). A cruise tube at iz 4, 6 or 8 also touches the layer below and above (8 m radius, 10 m layers), so any building above 30 / 50 / 70 m on the line blocks it. Measured on the default city (seed 1, first 400 trips): the heading rule ends on **iz 10 for 70 % of `s_small` routes, 92 % of `s1k`, 99 % of `s10k`**. "One layer per heading sector" collapses to one layer. | (a) keep the spec city and rule; (b) lower the city; (c) route around buildings. | (a). The layer actually flown is counted per run (`cruise_layer_counts`). |
| 10 | §3 layers, §8.1 step 4 | `R_BUF` = 8 m is more than half a layer (5 m): every cruise claim also takes the "kept free" layers above and below it, so traffic in adjacent cruise layers conflicts through the shared free layer, and a hold volume's free-layer voxel is usually already claimed by someone else (a hold cascade by construction). | (a) follow §8.1 step 4 exactly; (b) clip the tube to the cruise layer. | (a). |
| 11 | §4.2, §9.4 | A straight route longer than about 12.8 km (45° heading) needs more than `MAX_VOLUMES_PER_CLAIM` = 4096 volumes; the `s10k` diagonal is 14.1 km. | (a) reject (`-EINVAL`); (b) raise the limit; (c) split the route over several claims (not atomic). | (a). Such flights end with exit code 1 and the reason logged. |
| 12 | §8.2 step 2, §1 | "retry with departure delayed by 5, 10, 20, 40 … ticks": is the retry itself immediate (only the planned departure moves), or does the actor wait before asking again? | (a) immediate retries, departure at first plan + 5, 10, 20 … 320; (b) back off in real time, or ask for more slots. | (a), the literal reading. All 8 attempts are made within about 9 ticks of the spawn; a flight that finds none of those 8 slots free gives up (`max_ground_delay`). First conflicting volume of the refused requests (seed 1, D): a pad column in 62 % (`s_small`), 41 % (`s1k`), 23 % (`s10k`), cruise space on iz 9–10 in the rest. **Consequence, measured (see `reports/report.md`): with claims the airborne target of §1 and §9.4 is not reached.** `s_small`: 21 airborne on average against a target of 50, 61.6 % of the flights given up; `s1k`: 180 against 1,000, 79.8 %; `s10k`: 732 against 10,000, 89.3 %. The conditions with claims (D, E) are therefore compared with A–C at a fraction of the traffic. Option (b) is a question for the owner: it changes the capacity result. |
| 13 | §8.2 step 4, §8.3 | "a velocity setpoint toward the point where the plan says it should be now": a drone that the reactive layer stopped is behind its plan; flying straight at the planned point cuts the corner of the path (measured in `s10k` C before the fix: 293 drones inside buildings in 200 s). And "sets its speed to zero": a hovering drone with a zero setpoint drifts with the wind (46 more in `s1k` C, drifting off the take-off column into the next building). | (a) literal; (b) follow the path with a plan clock, keep station across the path while stopped. | (b). DESIGN A5, A6. Static collisions in B–E are now 0. |
| 14 | §8.3 | The reactive rule (higher id stops, no lateral manoeuvre) does not help when both drones are on the same line: every pad column is one vertical line shared by all take-offs and landings of that pad, so the lower-id drone flies into the stopped one. Measured `s1k`, 500 s: B 7,300 intrusions / 2,730 collisions; C 5,322 / 3,117. | — | As specified. Reported in the results. |
| 15 | §5 call 2, §5.2 `SIG_END` | `end(code)`: "Its claims → `ENDED`"; unhandled `SIG_END`: "claims → `CONTINGENT`". Neither says what happens to the space of an actor that ends in the air, or on the ground. | (a) literal; (b) by where the drone is. | (b), DESIGN K9: `end()` and the default action of `SIG_END` both end the actor; a claim is cleared at once if the actor is on a pad or the claim was never activated, and goes `CONTINGENT` (kept until radar shows it empty, §4.4) if the actor is in the air. The exit code of an actor ended by the default action is −4. |
| 16 | §6 step 9 vs §10 | `CLAIM_BUDGET_S` is wall time; §10 wants identical `metrics.json` for the same seed and config. When the budget stops the decisions of a tick, which requests are decided in which tick depends on the machine load. | (a) keep the budget; (b) drop it and rely on `CLAIMS_PER_TICK`. | (a). `report.md` lists every run that left requests queued at the end of a tick (`queue_len_max > 0`): such a run is not reproducible bit for bit. In the final sweep: the six `s10k` D/E runs (up to 19–90 requests left queued in their worst tick); none at `s_small` or `s1k`. |
| 17 | §5.3 point 1 vs point 4 | Point 1: the hold volume is the voxel the actor was last observed in plus the one above, "extended each tick while the actor is `HOLDING`". Point 4: after the climb "the cruise lane is then clear behind it". The lane voxel stays in the hold volume for as long as the hold lasts, so the lane is not clear. | (a) keep both voxels; (b) give the lane voxel back once the drone is observed in the upper one. | (a). Traffic behind a holding drone is revoked (a hold cascade) instead of passing under it. |
| 18 | §9.3 drift | The default drift (3 m/s lateral for 30 s) never pushes a drone out of its claim: the position loop of the delivery actor absorbs it (steady offset 3 m at gain 1 /s, inside the 8 m tube). The drift rows of the fault table show no non-conformance. | — | As specified. The conformance tests use a 12 m/s bias. |
| 19 | §10 "one table" | `report.md` has two tables with the same rows (condition × scenario): the evaluator's metrics, and the kernel's timings and table sizes. One table would have 35 columns. | — | Two tables. |
| 20 | §2 rule 5 | The space table of §4.3 is a dict of lists with no size given. | (a) unbounded; (b) add a limit. | (b): `NR_INTERVALS` = 8,388,608 in `limits.py`; a claim that would exceed it gets `-EAGAIN`. Volumes the kernel makes itself (hold, contingency, keep-out) are not refused. Peak measured: 1,074,931 intervals (`s10k` D/E). |
| 21 | §8.3, M4 rogue | Nothing moves a holding or `COMMITTED` drone out of a rogue's way (no lateral manoeuvre; signals are deferred in columns). "Zero collisions with the rogue over 20 seeds" is a measured result, not a guarantee. | — | As specified. |
| 22 | §4.7, §5.4 | Once a lost drone stops coasting, its radar detections are no longer within `ASSOC_GATE` of "its last reported position, extrapolated at constant velocity", so it becomes an unknown track and `last_seen` stops: the contingency radius grows to `R_MAX` (300 m) and stays, although radar sees the object standing still. Also, the 15 m gate is wider than the 10 m separation: an unknown object within 15 m of a known drone gets no track of its own. | (a) spec; (b) associate with the last radar track. | (a). |
| 23 | §5.3 point 1 | The hold volume is "the voxel the actor was last observed in" (20 m long), but a drone at 15 m/s needs about 30 m to stop (5 m/s² limit, 0.5 s lag). It always overshoots its hold voxel and has to fly back before what is left of its old claim runs out. Measured in `s1k` D with lost links (seed 1): 312 of 5,074 holds were found outside their hold volume, went `NONCONFORMING` and then `CONTINGENT` (319), each putting a 20 m contingency volume around the holder and holding its neighbours (5,610 `SIG_HOLD`), until the actor called `hold()` again. | (a) spec; (b) put the hold volume where the drone can stop. | (a). No intrusion or collision came from it; it multiplies holds in fault runs. |
| 24 | §9.3 lost link, §4.4 | With the spec's lost link (hovers for the rest of the run) the airspace jams: every lost drone keeps a 300 m volume for ever, traffic around it holds, holding drones stay airborne and are themselves exposed to the fault rate. `s1k` E at 0.1 lost links per flight-hour: 303 flights completed against 1,786 without the fault, 552 drones airborne on average (most of them holding), 25 claims never cleared, kernel tick median 284 ms. No pair collision in any fault run; 0–2 intrusions per run; "static collisions" are lost drones themselves (traced in two `s_small` runs: one lost drone hovering on the edge of a building voxel for 685 s = 14 episodes; with autoland, three lost drones landing straight down onto a building). | — | As specified; the autoland variant is shown beside it. |
| 25 | §4.2, §4.4 | "On the ground at a pad" is not defined. | (a) by height; (b) by voxel. | (b): observed in the ground layer (0–10 m, "Ground and pads" in the §3 table) of a pad column. A drone that is lost while hovering below 10 m over its pad is therefore treated as landed and its claims are cleared at once; the radar keep-out around the unknown object still closes the space. |
| 26 | §3 layers, §8.1 step 6 | Midtown is far higher than the 90 m of the synthetic city: 16 % of the cells of `nyc_s1k` and 43 % of `nyc_small` hold a building higher than 100 m, and the planner only flies straight lines at one height. Measured: 95 % of the trips of `nyc_small` and `nyc_s1k`, 64 % of `nyc_s10k`, have no free line in any of the four layers. | (a) spec layers; (b) layers above the roofs (configuration); (c) a planner that goes around buildings or uses more layers. | (a) and (b), both reported and labelled. (b) = 405 / 425 / 445 / 465 m, the lowest tested heights with fewer than 5 % blocked trips in `nyc_s1k`. (c) is a question for the owner: it changes the library, not the kernel, and it decides whether drones fly between the towers or only over them. |
| 27 | §9.4 `s_small` | 40 pads at least 100 m apart on open ground do not fit in the 1 × 1 km around Times Square (34 to 37 do). | (a) fewer pads; (b) pads closer together; (c) another square. | (c): the nearest square to the east where 40 fit (48th Street to Central Park). Pad count, separation and traffic stay those of the spec. |
| 28 | §9.4 pads | Pads on rooftops, the obvious place in Midtown, cannot be used: the kernel ends a flight only when the drone is seen in the ground layer of a pad column (issue 25), the planner's columns go down to z = 0 and the stage 0 world has its floor there. | (a) open ground only; (b) a landing height per pad in kernel, library and world. | (a). (b) is a kernel change. Climbing from the street to 405 m takes 135 s each way at 3 m/s; from a roof it would be shorter. |
| 29 | §9.2 radar | Towers of 30 m with 500 m range do not reach layers at 405 to 465 m between two towers. Nor is there a free site for a mast on every point of the 600 m grid. | (a) 30 m; (b) higher in the high variant. | (b): 235 m, which covers the ground to 480 m. No line of sight is tested by the stub radar (spec), so a tower may stand inside a building's outline. |
| 30 | §9.4 warm-up | With the high layers a trip takes 345 s (`nyc_small_high`), 436 s (`nyc_s1k_high`) or 632 s (`nyc_s10k_high`) on average, of which 290 s are the two columns. The warm-up is 600 s, and by Little's law fewer flights are needed for the same number in the air. | — | Spec values kept. Flight counts of the high variant are therefore not comparable with the others, rates per flight-hour are. |
| 31 | §M5 acceptance | "Same metrics, within noise, as stage 0": motion still comes from `StubWorld` (spec), so the result is equal bit for bit by construction once lockstep and random streams are right. | — | Checked as equality of `metrics` and of `events.jsonl`, 3 seeds. It proves the lockstep, not the physics; physics is M6. |
| 32 | §M5 radar | The RTX radar of Isaac Sim 4.5 is a car radar model. With its floors for weak echoes removed it returns drones up to 320 m away, but one tower sees a third as many as the stub radar of that tower, and four towers take 9 s per tick and return 22 objects with no drone in the air. The kernel makes a keep-out around every unknown object, so ghosts would stop traffic. | (a) RTX radar on all towers; (b) stub with line of sight; (c) stub. | (c) for all results, (b) and one tower of (a) measured beside it (`reports/nyc.md`, Radar). |
| 33 | film v2, issue 28 | Landing on roofs. | (a) ground only; (b) a landing height per pad. | (b) for the film's scenarios: a pad's own z is its landing layer (DESIGN K18, L10, W8, E6). Only roofs whose top is at most 1.5 m under a voxel boundary are used, so that the drone stands on the boundary and not in a static voxel. Pads at z = 0 behave as before, byte for byte. |
| 34 | film v2 | A drone says its own class and serial at `register`. Nobody checks them, so a small drone can call itself big and get the higher wind limit. | (a) trust; (b) a list of owners and serials given by the authority. | (a). (b) needs a decision about who keeps that list. |
| 35 | film v2 | The wind limit of a class is a number in the configuration (small 10 m/s, big 15 m/s). Measured in the simulation: the controller of the small drone starts to leave its 8 m tube at 6 to 8 m/s of steady wind. | (a) keep 10; (b) lower the limit; (c) wider tubes in wind. | (a): no notice between 6 and 10 m/s is sent in the film. A real limit must come from the drone. |
| 36 | film v2 | A notice 60 s ahead is shorter than a big drone's climb (81 s to 405 m). | (a) longer warning; (b) the drone finds a way out. | (b): up and out over the area, or back down if there is time. One small drone was in its last 5 m to the ground when the wind began; the kernel took its claim at that moment (K17) and it landed 10 s later without one, with nobody near. |
| 37 | film v2 | About 1,500 of the 10,000 drones are in the air at the same time, not 10,000. The air over the sub-stations is the limit: 54 % of the requests are refused at first and get a later slot (78 s later on average). | – | Said as "10,000 drones registered" in the film, with the number in the air beside it. |
| 38 | film v2, solved in v3 | "Open ground" for pads means land without a building or a tree near the centre (as in the runs before). Streets count as open, so some sub-stations lie partly on a road. | (a) as is; (b) leave the road surface out in the voxeliser. | (a). (b) moves every pad of every NYC run. |
| 39 | review round 1 of the slides | With 20 seeds, `s1k` D with lost link and landing (60 s) has 15 pair collisions, all in seed 18 (3 intrusions there), where seeds 1 to 3 had none; 73 static collisions, in the 18 runs that record the drone all by drones with a lost link. Traced in the event log of seed 18: drone 5168 held a cell near a drone with a lost link. The off-nominal volume of that drone closed the cell; from then on the hold of 5168 got no volume (`n` = 0), and `hold()` still returned a descriptor. The drone asked again every 6 ticks, each time with its own present position as the target, and moved into the neighbouring cell, which belonged to the hold of drone 4125. Both stayed there for the last 561 time steps of the run (tick 1839 to 2400). It is the only pair with overlapping holds in that run, and there is none in the other 27 fault runs, so the 15 collisions and the 3 intrusions are attributed to it; positions are not logged, so this is an inference from the log. `s1k` D with lost link and hover: 14 intrusions in 5 seeds, 12 of them in seed 4. Data: `slides/data/round1.json`, collected by `slides/round1.py`. | (a) deny a hold that gets no volume, or give it the nearest free one; (b) leave the rule and report it. | (b): no more runs for now; the rule is future work. |
| 40 | review round 1 of the slides | Two options were added for planned comparisons and have tests, but no finished run: condition F (`spatialos/baseline.py`, first-come-first-served 4D volumes per flight, `baseline.segment_s`) and `kernel.contingency_clock: report` (radius from the last own report only). | — | Named as future work in the deck. |

## Results (final sweep, 2026-12-26)

93 runs in `runs/main` (not in git): `s_small`, `s1k`, `s10k` × A–E × seeds 1–3, plus fault runs `s_small`, `s1k` × D, E × 4 fault kinds × 3 seeds. Tables and plots: `reports/report.md`. Config-only variations (equal traffic, low-rise city, `t_buf`): `reports/appendix-variations.md`.

| Milestone | Result |
|---|---|
| M0 | pass |
| M1 | pass |
| M2 | pass: `s_small` D, zero intrusions and zero collisions with wind 0 and 0.5, deterministic |
| M3 | pass: `s1k` all five conditions × 3 seeds, `report.md`; `s1k` E real-time factor 18.6 on one core (target ≥ 1, no hotspot fix needed); `s10k` E run and reported: real-time factor 3.0, tick median 158 ms, p99 250 ms, max 1.08 s (3.3 overruns per run on average) |
| M4 | pass: lost link, drift, rogue (zero collisions with the rogue over 20 seeds, condition E, `s_small`), hold, fault table |

Hotspots (cProfile, 700 ticks; share of the loop's wall time): `s10k` E and `s1k` E: `DictSpaceTable.conflicts` (claim decisions) 35 % and 26 %, route voxelisation `RoutePlanner._tube` 21 %. `s10k` C: the reactive layer `Reactive.must_stop` 39 %, of which the kernel's `/city/tracks` read 24 %.

Process note: for about 7 minutes during the sweeps 7 run processes were alive instead of the allowed 4 (a chained fault sweep started while another sweep was running); it was killed and its runs were redone.

## Log

- 2026-12-26: contracts written (grid, config, limits, errno, signals, calls, params, SpaceTable and World interfaces, libspace, defaults.yaml). M0 grid/config tests pass.
- Six slices written in parallel by subagents (kernel, world, route, evaluator, scenario/sweep/report, actors/runner); M1 and M2 pass.
- Probes at `s1k` and `s10k`: real time reached without optimisation. Controller fixed: a drone behind its plan follows the path (issue 13).
- M4 at scenario level; lost-drone and hold fixes.
- Review of the whole diff against the spec by a separate agent: 1 blocker (frozen claims did not keep their voxels past their planned end), 3 major, 10 minor. Fixed or listed above; D, E and all fault runs redone after the fixes.
- Final sweep, report, appendix. `uv run pytest`: 304 passed (8 min 50 s). Same seed re-run on the final code: `s1k` A, C and D give identical `metrics`.
- PR into `develop` (not merged): https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse/pull/2

## NYC and M5 (branch `dxv2k/spatialos-nyc`)

| Item | Result |
|---|---|
| Stage 1 | `static_occupancy.npz` from the USD city for 1 × 1, 4 × 4 and 10 × 10 km, each for the spec's layers and the high variant (`configs/nyc/`) |
| Sweep | 138 runs in `runs/nyc` (not in git): 6 scenarios × A–E × 3 seeds, 48 fault runs at the small scale. No intrusion and no collision in any fault-free run with claims |
| M5 | `IsaacWorld` equals `StubWorld` bit for bit, 3 seeds; 13.8 frames per second with 10,000 drones; picture sequence of `nyc_s1k_high`; demo video |
| Kernel | no file in `spatialos/kernel`, `lib`, `actors`, `eval` or `modules` changed |

- 2026-12-26: the voxeliser clips triangles exactly to the grid cells (test against dense sampling). 40 pads do not fit at Times Square: small area moved (issue 27).
- First spec-layer runs: 95 % of the flights have no route. Height table made, high variant added (issue 26).
- Isaac Sim starts took 12 to 17 min: its shader cache was inside the container. Kept in a volume now: under 1 min.
- RTX radar: first run saw nothing; three causes: the shipped floors for weak echoes, too few frames per tick, and the camera's render product beside the radars (issue 32).
- Kernel timings of the NYC sweep were measured while Isaac Sim and other runs shared the machine: compare them with the synthetic ones with care.
- Kit's clock set to a fixed step after the first M5 measurements; the 3-seed match and the frame rate were measured again on that code. `uv run pytest`: 315 passed (8 min 58 s). Pull request: #3, stacked on #2.

## Film v2 and two-tier delivery (plan, 2026-12-26)

Owner: daytime; scenario by scenario; each chapter starts from the top. Contracts and state machines: `DESIGN.md` section 10.

| Chapter | Run (`runs/film/`) | Shows |
|---|---|---|
| 0 Overview | `delivery` | city from above, warehouses, sub-stations, roofs, two altitude bands |
| 1 Registration | `register` | `register()` and its receipt; 10,000 drones |
| 2 Path request | `request` | claim, tube, grant; a refusal and the next free slot |
| 3 Delivery | `delivery` | big: warehouse to sub-station; small: sub-station to roof; pads, bays, stock, waits |
| 4 High wind | `wind`, `wind_blind` | notice, affected drones, new tubes; the same gusts without a notice |
| End card | all | four numbers, each from a run file |

| Work | Files |
|---|---|
| Kernel: `register`, `dock`, `undock`, weather notices, pads with a height | `spatialos/kernel/`, `lib/libspace.py` |
| Route: roofs, class layers, amended routes, next free slot | `spatialos/lib/route.py` |
| World, evaluator: landing heights, gusts | `spatialos/world/stub.py`, `eval/evaluator.py` |
| Fleet: stations, dispatcher, drone program, runner, trace | `spatialos/fleet/` |
| Film: day look, cameras, overlay | `tools/demo_video/` |

Measured before building (city `nyc_s10k_high`): 111 blocks of 4 x 3 open cells fit 500 m apart; 86 % of the roofs of 5 to 60 m have a free straight line at 45 to 105 m from one of the three nearest. So small drones can use the spec's layers on the last mile, although 64 % of random 10 km trips cannot (issue 26 stays open for those).

### Results (seed 1, `runs/film/*/metrics.json`, not in git)

| | register | request | delivery | wind | wind_blind |
|---|---:|---:|---:|---:|---:|
| Simulated (s) | 90 | 420 | 1,500 | 1,200 | 1,200 |
| Drones registered, small + big | 9,600 + 400 | 9,600 + 400 | 9,600 + 400 | 9,600 + 400 | 9,600 + 400 |
| Parcels delivered | – | 1,464 of 1,500 | 9,814 of 10,000 | 8,438 | 8,597 |
| Most in the air, small + big | 0 | 569 + 0 | 1,275 + 258 | 1,275 + 258 | 1,275 + 258 |
| Flight hours | 0 | 44 | 407 | 356 | 389 |
| Flights granted at once / at an offered slot / after waiting | – | 1,287 / 1,713 / 0 | 3,911 / 15,851 / 817 | 3,858 / 15,144 / 1,130 | 4,031 / 16,632 / 923 |
| Pairs closer than 10 m and 5 m in height | 0 | 0 | 0 | 0 | 30 |
| Collisions: pairs + buildings | 0 | 0 | 0 | 0 | 3 + 151 |
| Out of their claim (events) | 0 | 0 | 0 | 0 | 3,884 |

Wind: 212 drones were told; 30 changed their path in the air (2 other height, 4 around, 16 to another sub-station, 8 back), 137 waited (12 in the air, 14 on a roof, 111 at a station).

- 2026-12-26: contracts and state machines in DESIGN section 10, then kernel, route, world, fleet and overlay in parallel by subagents. One review of the diff: 3 high, 6 medium, 6 low; all fixed except issue 34. The two that mattered: the kernel took a drone 10 m above a roof for landed, and a drone that gave back its way home also gave back the roof it was flying to.
- The first full delivery run had 30 intrusions and 146 collisions: the drone program released a claim by a descriptor that the kernel had given to a newer claim. Fixed; 0 since.
- `check` returns the stored interval in the way (until when it is taken) instead of the requested row; the next free slot is found with 5 times fewer calls. Decisions and event logs of the old scenarios are unchanged.
- The wind area was moved twice so that flights in the air had to change their path; the first two places showed almost only drones that waited.
- Isaac Sim holds the whole 10 × 10 km (353 near tiles): 200 s to load, 140 s to the first picture, then 0.8 s a picture. Drones and routes are drawn over its pictures, so a changed run needs no new pictures unless a camera moves.
- The root disk of the machine was full during the work (not by this work). Pictures and runs were kept in `/dev/shm`; the event logs of `runs/nyc` are gzipped (`gunzip runs/nyc/*/events.jsonl.gz` before `tools/nyc_report.py`).
- `uv run pytest`: 382 passed (9 min 3 s). Film check: every counter of all five runs at every second, 398 numbers on 261 seconds of film, none different. Pull request: #3, not merged.

## Film v3: the live simulation under the film (plan, 2026-12-26)

Owner after v2: use the original voxel look, add models for the drone and the charging bay, the scale looks odd, and the film did not use the Valdrada simulation. All three are right: v2 was a second Isaac Sim with the city tiles only, and drew drones up to 10 times too large.

| What | Before (v2) | Now (v3) |
|---|---|---|
| Pictures | `KitCity`, city tiles only | core (`core/serve.py`) + renderer (`renderer/valdrada_omni`), cars, signals, people |
| Drones, stations | meshes drawn over the picture, 1 to 10 times life size | props of the core, moved in the same tick as the cars, true size, own shadows |
| Clock | slowed or stopped while a panel is read | 1× in every close picture; `dt` of the core = `dt` of the kernel run |
| Claims | ribbons | the voxels of the grid (20 × 20 × 10 m) with edges, colours as in the first film |
| Stations | on any open ground, 24 % of the pads on a road | off streets and sidewalks (`station_keep_off`) |

| Slice | Files |
|---|---|
| Props in core and renderer, all tiles resident, look | `sim/api/bridge.py`, `core/api/render.py`, `renderer/valdrada_omni/`, `tools/live_city.sh` |
| Models | `export/props_to_usd.py` → `out/props/` |
| Stations off the streets | `spatialos/isaac/streets.py`, `spatialos/fleet/stations.py`, `configs/film_*.yaml` |
| Driver and overlay | `tools/demo_video/live.py`, `gl.py`, `shots.py`, `scenes.py`, `film.py` |

New data, and why the existing fields do not serve (owner's rule): `configs/nyc/nyc_s10k_streets.npz`, key `street`, read by `build_layout` only. The city file has `pad_ok` (no building, no tree), `land` (no water), `occ` and `top_m` (buildings); none says where cars drive, and with traffic in the picture they drove through the landing pads. The old city file is not changed; without `fleet.station_keep_off` (default) every older run places its pads as before. Undo: remove the three `fleet` lines from `configs/film_*.yaml` and the file.

### Results v3 (seed 1, `runs/film/*/metrics.json`, not in git)

| | register | request | delivery | wind | wind_blind |
|---|---:|---:|---:|---:|---:|
| Parcels delivered | – | 1,463 of 1,500 | 9,251 of 10,000 | 7,569 | 7,761 |
| Most in the air, small + big | 0 | 595 + 0 | 1,195 + 242 | 1,195 + 242 | 1,195 + 242 |
| Flight hours | 0 | 45 | 415 | 344 | 373 |
| Flights granted at once / at an offered slot / after waiting | – | 1,226 / 1,774 / 0 | 3,867 / 15,287 / 1,404 | 3,567 / 13,888 / 1,674 | 3,672 / 15,464 / 1,408 |
| Pairs closer than 10 m and 5 m in height | 0 | 0 | 0 | 0 | 23 |
| Collisions: pairs + buildings | 0 | 0 | 0 | 0 | 3 + 159 |
| Out of their claim (events) | 0 | 0 | 0 | 36, by 3 drones | 3,322 |

Fewer parcels than in v2 (9,814): the stations moved off the streets, so some are farther from the homes.

What had to change in core and renderer, and what it fixed:

| Problem | Change |
|---|---|
| The core had no actor whose pose a client owns | `World.set_props`, `props` in `render.state`, `renderer/valdrada_omni/props.py` |
| `World.tick` could not take the step of another clock | `World.tick(dt=...)` |
| Tiles are loaded round one camera; the film sees 10 × 10 km | `--stream-box`: 353 near and 84 far tiles stay loaded; `--no-labels` |
| 7,600 parked cars as separate prims: 520 million triangles | `parked.py`: 99 models in 32 instancers |
| First picture never came (over 180 s) | new prims go to Fabric at once, not at the first picture |
| No daylight look like the film's | `--look`, `look.py`, shared with `KitCity` |
| Parts referenced as USD instances are not drawn below a prop | `props_to_usd.py` writes plain references |

- 0.7 to 1.2 s a picture (1080p, colour and depth), 8 to 9 minutes to start, 23 of 24 GB of the RTX 3090 used.
- With the stations at new places, the notice left 3 drones that hit buildings: they hovered above a roof when the box closed, and every request was refused. They now ask with emergency priority to land on that roof (`_land_in_closed_box`); never on a station pad, because an emergency claim takes the pad from a drone that stands on it.
- A home of the kernel is the middle of a 20 m cell with a roof in it; the roof itself is under the landing table at 31 % of them (three of four legs). The film draws tables, and shows landings close up, only there (`roofs.py`). The runs are not changed.
- People: the 240 nearest are drawn. Moving cars live within about 950 m of the place that is filmed, people within 330 m; pictures from higher than about 1 km show no street life because a car is smaller than a pixel.
- Review of the whole change (Opus): 3 high, 2 medium, 5 low; all fixed.
- `uv run pytest`: 382 tests; 5 of `test_fleet.py` failed in the full run because the small test city read the street file, fixed and passed. Film check: 397 numbers on 289 seconds of film, none different.
- Size check in one picture (`3.7/0250`, from its depth): small drone 1.14 m across the rotors, car 2.0 m wide, person 1.7 m tall.
- Everything of the project is on the ES.3 drive since 2026-12-26; pictures are in `out/film/pictures` (not in git).
