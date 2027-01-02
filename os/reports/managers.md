# Managers: context, memory, device, access, and time slices (`rr_slice`)

Code: `os/sos/managers/{context,memory,device,access}.py`, `os/sos/policies_slice.py`. Tests: `os/tests/test_managers.py`,
`os/tests/test_managers_slice.py`. Numbers: `uv run python -m sos.managers.bench memory | fairness | switch`, CPU only,
on a shared host (load 15 to 30: times are high and noisy, counts are not).

| Mechanism | Shown by |
|---|---|
| A table with rows on disk gives the same answers as one that holds all rows | `test_a_table_with_rows_on_disk_answers_as_one_that_holds_them_all` (random calls on two systems) |
| Far rows leave first; a check loads only the rows it meets | `test_far_rows_leave_ram_first_...` |
| LRU-K, K = 2 | `test_lru_k_keeps_the_part_of_the_city_that_was_looked_at_twice` |
| Quota per vendor; over it a request waits, an emergency does not | `test_a_vendor_cannot_fill_the_table`, `test_a_quota_without_a_storage_manager`, `test_a_request_over_the_quota_waits_...`, `test_it_is_granted_as_the_vendor_gives_rows_back_...` |
| Fine restore: same cells, same order, one shift, same goal | `test_a_trip_goes_on_through_the_same_cells_later_by_one_constant` (5 places of the trip) |
| Ladder: shift, alternative layer, new plan; coarse method | `test_taken_cells_shift_the_trip_...`, `test_the_coarse_method_keeps_only_the_goal` |
| The next one starts only after the preempted one is reported out | `test_the_next_one_starts_only_after_...` |
| No free holding place: no preemption. Nobody waits: slice renewed | `test_without_a_free_holding_place_...`, `test_a_slice_nobody_waits_behind_is_renewed` |
| Cells flown by interrupted trips; no cell with two holders in RAM and on disk, with faults, slices and paging together | `test_whole_runs_stay_separated_...` |
| A frozen exit frees nothing | `test_an_exit_that_is_frozen_is_left_to_the_failure_monitor` |
| Parameter check, in use / limit, next call without a conflict is served, shared camera direction | `test_parameters_are_checked_...` |
| Nobody joins a turn once a call with other parameters waits | `test_joining_a_turn_does_not_keep_others_waiting_for_good` |
| Charging bays from the device queue; a turn ends with its agent | `test_charging_bays_...`, `test_a_turn_ends_with_its_agent` |
| Only connected agents may call; the vendor is the one the OS noted | `test_only_a_connected_agent_may_call_...` |
| Emergency privilege, whatever number type the flag comes in; who reads whose tracks and reservations | `test_the_emergency_flag_...`, `test_flags_are_read_...`, `test_who_may_read_...` |
| Operator confirms: take space, land, close an area, delete history, change a group; all logged | `test_an_order_to_an_airborne_uav_...`, `test_closing_an_area_...`, `test_history_...`, `test_changing_a_group_...` |

## Memory: longer planning horizons

Scenario s1k (4 × 4 km), 0.1 departures per second planned over the whole horizon, 4 vendors, quota 50,000 rows each
(200,000 in RAM). One fresh process per line. Source: `os/runs/managers/memory.json`.

| Horizon (steps) | Rows | RAM, all rows (MB) | RAM, paged (MB) | Rows in RAM, paged | Disk (MB) | Decision median, all / paged (ms) | Check median, all / paged (ms) |
|---|---|---|---|---|---|---|---|
| 3,600 (PoC limit) | 232,191 | 87 | 79 | 133,265 | 6 | 8.0 / 5.7 | 1.0 / 1.3 |
| 7,200 | 465,999 | 162 | 93 | 137,887 | 10 | 12.0 / 8.1 | 1.3 / 2.6 |
| 14,400 | 936,608 | 309 | 115 | 132,026 | 21 | 13.5 / 9.0 | 1.4 / 2.8 |
| 28,800 | 1,858,857 | 594 | 169 | 142,638 | 40 | 14.7 / 12.0 | 2.7 / 4.3 |
| 43,200 | 2,782,394 | 906 | 215 | 137,952 | 61 | 22.2 / 13.5 | 2.1 / 5.0 |

- Rows in RAM stay level; total RAM still grows, by about 50 bytes per row on disk (its mark) instead of about 330.
- All 4,320 reservations got the same start and 200 random checks the same answer, with and without paging, at every horizon.
- The price is eviction: 78 s for 2.68 million rows at 43,200 steps; the mean step is 877 ms instead of 691 ms.
  Loading back took 2.3 s (39,449 rows).
- The horizon is a setting (`limits.max_horizon`); the 8,388,608-row limit itself was not reached in these runs.

Measured before review round 1. The changes since then add one check per decision to the memory manager, nothing to paging.

### One vendor asks for everything

Table of 200,000 rows in RAM; vendor 1 asks for 600 trips over 2,000 steps, then vendor 2 for 20. With a quota each vendor
has half the table. Paging without a quota: one pool for both. Source: `os/runs/managers/fairness.json`.

| Quota | Paging | Vendor 1 granted | Vendor 2 granted | Rows in RAM + on disk |
|---|---|---|---|---|
| no | no | 318 of 600 | 0 of 20, all refused (-EAGAIN) | 199,997 + 0 |
| yes | no | 167 of 600, the others wait | 20 of 20 | 112,999 + 0 |
| no | yes | 592 of 600 | 19 of 20, 1 waits | 147,819 + 238,683 |
| yes | yes | 592 of 600 | 19 of 20, 1 waits | 89,119 + 297,383 |

- The quota alone gives vendor 2 its room, at the cost of trips of vendor 1. Paging alone serves both here, because most of
  vendor 1's rows are far ahead and can leave RAM; it guarantees vendor 2 nothing. Both together do both.
- A waiting reservation over its vendor's quota stays queued until `latest_start`. With `wait=false`, or if it is larger
  than the whole quota, the answer is -EAGAIN. An emergency is granted over the quota.

## Context switches (AIOS App. D.2)

Scenario s_small, seeds 1 to 3, 2,400 steps each, sums. Source: `os/runs/managers/switch.json`.

**Restored reservation** (does the OS reserve the saved trip again, whole?)

| Runs | Trips saved | Restored fine | of these correct | Alternative layer | Coarse |
|---|---|---|---|---|---|
| `rr_slice`, slice ends | 615 | 553 | 553 (100 %) | 14 | 0 |
| `fifo`, holds (60 unannounced objects per hour) | 5,156 | 4,806 | 4,806 (100 %) | 0 | 4 |
| the same with the coarse method | 5,422 | – | – | – | 5,088 |

Correct = same cells and order as the rest of the plan, same goal, and "one constant shift": the table holds every cell of the
saved route for its saved time plus one number of steps. The route asked for is a shifted copy of the saved one, so the
shift could differ only if a part had been lost or not stored: that criterion is a check of the table, not a finding.

**Path flown** (is the UAV seen where its first plan would have taken it?) The cells in which each UAV was reported, step by
step, against the route granted first. Compared are interrupted trips that always went on the fine way and had reached their goal.

| Runs | Trips interrupted | Plan changed | Not at the goal when the run ended | Compared | Same cells and same order |
|---|---|---|---|---|---|
| `rr_slice` | 557 | 14 | 33 | 510 | 510 |
| `fifo`, holds | 242 | 4 | 193 | 45 | 45 |

- Same cells: every cell it was seen in is one of the first route or of the way to or from a holding place. Same order: it is
  never first seen in a cell after one that the route leaves only later. UAVs were at most 6.4 m from the route they had orders for.
- This comparison found an error that the first one could not: if a slice ended shortly before the descent and the holding place was lower,
  the saved rest began at the descent and left out the last cells of the cruise (seen in a few trips of an earlier run, not kept). It is fixed;
  all numbers here are from runs after that (`test_the_trip_goes_on_from_where_it_left_its_route_...`).
- Few trips of the hold runs reach their goal (68 of 2,524; coarse: 59): a stress test, not a traffic result.
- Fine falls back in 14 of 567 restores at slice ends (2.5 %, to another layer) and in 4 of 4,810 after holds (0.1 %, to a new
  plan). The low number at slice ends is by design: a trip is preempted only if its way on is already reserved; 44 times
  there was none. Saved but not restored: not preempted after all, or ended or still holding.
- Against the original plan the delay is not the same for all cells, because the UAV brakes and starts again: it differs by at
  most 2 steps in 552 of 553 slice switches (12 in the other), by at most 4 after holds.
- No collisions; 1 loss of separation in the nine runs, between a UAV and an unannounced object.

## Time slices: safe, and slower than without

Same file: 2,289 slices with a holding place, 406 times none was free, 571 preemptions, 0 losses of separation, no UAV outside its
reservation. `rr_slice` completed 1,310 of 2,524 trips, 437 per run. For `fifo` and `rr` on the same scenario see
`os/reports/uav.md`; they complete more. Exits and holding places take space others could use, and a preempted UAV stands still.
AIOS also finds Round Robin slower than FIFO (its Table 6).

## Use

```python
from sos.managers import mount_managers
m = mount_managers(os, quota=1_000_000, privileges={1: ["operator"], 2: ["emergency"]})
```

Before the first reservation; not together with shared cells. Settings of the policy: `--policy rr_slice --set os.slice_steps=30 os.slice_hold_steps=120`. Calls:
`state.context | save | restore | slice | memory | tracks | reservation`, `device.register | call | release | dock | undock | table`,
`access.share | unshare | take_space | land | close_area | set_group | delete_history | rollback | overwrite | log`
(arguments: module docstrings). `operator(request) -> True | False | None` is the person; the default answers by itself.

## Differences from the deck

- The way on of a preempted trip is reserved *before* it gives way, not when its turn comes again. Otherwise UAVs in
  holding places can block each other for good.
- A holding place is any free cell on the route or above or below it; no cells are set aside for holding.
- An agent that reserves by `volumes` gives no route: it gets no slice and no fine restore.

## Open

- `connect` takes the vendor number on trust: who connects as the operator's vendor is the operator. Over HTTP an agent number
  needs the token given at `connect`, so nobody can act for an agent that is connected.
- The access check covers reservations of the PoC's actors, not their reads of `/city/tracks`.
- PoC actors that descend after SIG_LAND set the emergency flag: their vendors need the privilege if the access
  manager is mounted.
- After a slice switch the reservation has a new number: an SDK agent reads it from `state.slice`.
- Cameras have a description, limit and queue; no camera driver is connected to the sampler yet.
- An area closed with `close_area` stays closed: the PoC kernel has no call to open a zone.
