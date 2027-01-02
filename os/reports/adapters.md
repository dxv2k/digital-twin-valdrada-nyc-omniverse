# Adapters: existing stacks on the Spatial OS system calls

Code: `os/sos/adapters/{mavlink,f3548,openrmf}.py`. Each has a simulated client; the round trips are tested by
`uv run pytest os/tests/test_io*.py -q` against the real `sos` kernel (scenario `s_small`, no buildings).
Not tested against PX4/ArduPilot, a DSS/InterUSS server or ROS 2 / Open-RMF.

| Stack | Message in | System call | Message back | Cannot be mapped |
|---|---|---|---|---|
| MAVLink | `MISSION_COUNT`, `MISSION_ITEM_INT` (takeoff, waypoint, land) | space `reserve` (route, wait) | `MISSION_REQUEST_INT`, `MISSION_ACK` (accepted / denied / invalid / unsupported) | no departure time in a mission: a later grant becomes pause now, continue at the granted step |
| MAVLink | `GLOBAL_POSITION_INT` | state `report` self | commands below, if the OS has a signal | |
| MAVLink | `DO_PAUSE_CONTINUE` 0 | space `hold` | `DO_PAUSE_CONTINUE` 0, `COMMAND_ACK` | |
| MAVLink | `DO_PAUSE_CONTINUE` 1 | space `reserve` of the rest of the route, then `release` of the hold | `DO_PAUSE_CONTINUE` 1, `COMMAND_ACK` | the hold cut the old reservation: continue is a new request and may wait or be refused |
| MAVLink | `NAV_LAND` | space `reserve` of the descent | `NAV_LAND` at the granted step, `COMMAND_ACK` | other mission commands (jump, loiter, ...) |
| MAVLink | (OS signal hold or revoke) | space `hold` | `DO_PAUSE_CONTINUE` 0 | conform and weather signals need no message of their own |
| MAVLink | (OS signal resume; revoke without hold) | space `reserve` of the rest of the route | `DO_PAUSE_CONTINUE` 1 once granted | |
| MAVLink | (OS signal land) | space `hold`, then `reserve` of the descent | `DO_PAUSE_CONTINUE` 0, then `NAV_LAND` once granted | |
| MAVLink | (OS signal slot, policy `rr_slice`) | state `slice` | mission upload: the way to the holding place, `NAV_LOITER_UNLIM` there, the way on; `MISSION_SET_CURRENT` at the departure | a mission has no times: the adapter sends the vehicle on |
| F3548 / InterUSS | operational intent `Accepted` / `Activated` (4D volumes: polygon or circle, W84 altitudes, RFC3339 times) | space `reserve` (volumes, no wait) | 201 / 200 with `operational_intent_reference`; 409 `AirspaceConflictResponse`; 400 | **no "stop now" message**: signals of the OS stay in `unsent`. No waiting or time shift. `priority` is ignored |
| F3548 / InterUSS | state `Ended`, delete | space `release` | 200 | `Nonconforming`, `Contingent`, off-nominal volumes (400). No telemetry: the adapter's `query` every step keeps the agent from being taken for lost |
| Open-RMF | itinerary set (waypoints with times) | space `reserve` (ground-layer cells, wait) | accepted, **delay** [s], or rejected | speeds and yaw; one ground layer, so one level |
| Open-RMF | robot state | state `report` self | pause request, if the OS has a signal | |
| Open-RMF | (OS signal hold, revoke, land) | space `hold` | pause request: pause | a robot told to land stays |
| Open-RMF | (OS signal resume; revoke without hold) | space `reserve` of the remaining itinerary | pause request: resume once granted | |
| Open-RMF | pause request: pause / resume | space `hold` / `reserve` of the remaining itinerary | pause request: pause / resume, plus accepted or delay | pause at a checkpoint is served as pause at once |

A stop the OS asked for is made in the OS too (`hold`), so a vehicle that obeys stays in good standing: not off plan, no
space closed around it. A pause the ground station or fleet asked for is ended only by them. A refused way on is asked for
again 5 steps later. F3548 intents reserve volumes from the next step on, so an intent in flight can be changed.
F3548 and Open-RMF reserve volumes, not routes, so `rr_slice` never gives them a time slice.

Storage (`sos/managers/storage.py`): a vendor can add to (`record`, `log`) and release only its own reservations in the
history. A zone item is only data: writing or rolling it back does not change a closure in the kernel. The refusal of a
zone rollback looks at the history, not the kernel's table, and counts rows a vendor recorded itself under a number
of its own.

Open points

- The mission upload to the vehicle under `rr_slice` is tried against the simulated vehicle only; lost messages are not
  sent again.
- The InterUSS 409 body is defined for a DSS reporting missing OVNs; here it carries the conflict the OS found. Only
  intents of the same USS are named; a conflict with another vendor gives the message with an empty list.
- `ovn` is `<rid>.<version>`; `subscribers` is empty (no subscriptions); `key` is not checked.
- Open-RMF messages are plain dicts with the field names of `rmf_traffic` / `rmf_fleet_msgs` (written from memory,
  not checked against a ROS 2 install); a ROS bridge is not written.
- Lat/lon are converted on a local tangent plane at the grid origin.
