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
| 6 | §5.3, §5.4, §7 | What happens where a hold, a contingency volume, a keep-out and existing claims overlap is not fully specified (who keeps the voxel). | — | One owner per voxel and tick; protected classes and who cuts whom are in DESIGN K4. A hold always keeps the voxel the drone is physically in. |
| 7 | §8.1 | A plan with instant velocity changes at the column/cruise corners cannot be flown (5 m/s² limit): the drone would leave its claim at every corner. | (a) fly it anyway and count non-conformance; (b) plan with speed ramps. | (b): trapezoid profile with `lib.plan_accel` = 2.5 m/s² (config). Also `actor.track_speed_factor` = 1.1 so a drone can catch up with its plan against wind. DESIGN L2, A5. |
| 8 | §9.3 | Fault rates have no unit; a lost-link drone "then hovers" with no end. A drone hovering for ever keeps a 300 m contingency volume for ever, so "time to clear" is never measured. | (a) hover for ever (spec); (b) autoland. | (a) is the default. `faults.lost_link.autoland_after_s` (null by default) adds (b) as a labelled extra run. Rates are per airborne flight-hour (rogue: per hour). |

| 9 | §3 city, §8.1 step 6 | Buildings are 10–90 m (layers iz 0–8). A cruise tube at iz 4, 6 or 8 also touches the layer below and above (8 m radius, 10 m layers), so any building above 30 / 50 / 70 m on the line blocks it. Measured on the default city (seed 1, first 400 trips): the heading rule ends on **iz 10 for 70 % of `s_small` routes, 92 % of `s1k`, 99 % of `s10k`**. "One layer per heading sector" collapses to one layer. | (a) keep the spec city and rule; (b) lower the city; (c) route around buildings. | (a). The layer actually flown is counted per run (`cruise_layer_counts`). |
| 10 | §3 layers, §8.1 step 4 | `R_BUF` = 8 m is more than half a layer (5 m): every cruise claim also takes the "kept free" layers above and below it, so traffic in adjacent cruise layers conflicts through the shared free layer, and a hold volume's free-layer voxel is usually already claimed by someone else (a hold cascade by construction). | (a) follow §8.1 step 4 exactly; (b) clip the tube to the cruise layer. | (a). |
| 11 | §4.2, §9.4 | A straight route longer than about 12.8 km (45° heading) needs more than `MAX_VOLUMES_PER_CLAIM` = 4096 volumes; the `s10k` diagonal is 14.1 km. | (a) reject (`-EINVAL`); (b) raise the limit; (c) split the route over several claims (not atomic). | (a). Such flights end with exit code 1 and the reason logged. |
## Log

- 2026-12-26: contracts written (grid, config, limits, errno, signals, calls, params, SpaceTable and World interfaces, libspace, defaults.yaml). M0 grid/config tests pass.
