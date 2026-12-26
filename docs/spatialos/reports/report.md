# Spatial OS proof of concept: results

- Runs: 93
- Scenarios: s_small, s1k, s10k
- Conditions: A, B, C, D, E
- Seeds: 1, 2, 3
- Scheduler: counter

## Results

Fault-free runs, mean over the `n` seeds. A to E are the conditions of spec 9.5.

| Condition | Scenario | n | Intrusions /1,000 fh | Intrusions | Collisions pair | Collisions static | Delay mean (s) | Delay p95 (s) | Ground delay mean (s) | Flights spawned | Flights completed | Flights given up | Completed /h | Rejected ratio | Hold cascades | Non-conf. count | Non-conf. mean (ticks to recovery or contingency) | Time to clear mean (ticks) | Mean airborne | Flight-hours |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | s_small | 3 | 24,773.96 | 607.7 | 425.7 | 777 | 2.5 | 41.3 | 1.0 | 841 | 837 | 0 | 1,674 | – | 0 | 0 | – | – | 49 | 24.5 |
| B | s_small | 3 | 34,198.72 | 965.3 | 651.7 | 0 | 18.3 | 41.7 | 1.0 | 841 | 837 | 0 | 1,675 | – | 0 | 0 | – | – | 56 | 28.2 |
| C | s_small | 3 | 34,552.76 | 1,046.7 | 811.7 | 0 | 26.9 | 61.8 | 1.0 | 841 | 840 | 0 | 1,679 | – | 0 | 0 | – | – | 60 | 30.2 |
| D | s_small | 3 | 0.00 | 0 | 0 | 0 | 235.0 | 365.4 | 218.7 | 841 | 326 | 518 | 652 | 94.9 % | 0 | 0 | – | – | 21 | 10.6 |
| E | s_small | 3 | 0.00 | 0 | 0 | 0 | 235.0 | 365.4 | 218.7 | 841 | 326 | 518 | 652 | 94.9 % | 0 | 0 | – | – | 21 | 10.6 |
| A | s1k | 3 | 20,446.56 | 10,170.7 | 4,863 | 25,820 | 1.5 | 41.2 | 1.0 | 8,891 | 8,854 | 0 | 17,707 | – | 0 | 0 | – | – | 995 | 497.5 |
| B | s1k | 3 | 45,056.09 | 24,528.7 | 9,188.3 | 0 | 20.6 | 41.8 | 1.0 | 8,891 | 8,860 | 0 | 17,720 | – | 0 | 0 | – | – | 1,089 | 544.4 |
| C | s1k | 3 | 31,522.07 | 17,907 | 10,143 | 0 | 30.2 | 66.2 | 1.0 | 8,891 | 8,862 | 0 | 17,723 | – | 0 | 0 | – | – | 1,136 | 568.1 |
| D | s1k | 3 | 0.00 | 0 | 0 | 0 | 224.9 | 365.6 | 206.4 | 8,891 | 1,786 | 7,097 | 3,571 | 97.4 % | 0 | 0 | – | – | 180 | 90.2 |
| E | s1k | 3 | 0.00 | 0 | 0 | 0 | 224.9 | 365.6 | 206.4 | 8,891 | 1,786 | 7,097 | 3,571 | 97.4 % | 0 | 0 | – | – | 180 | 90.2 |
| A | s10k | 3 | 23,193.02 | 115,671 | 28,908 | 298,421.3 | 1.5 | 41.2 | 1.0 | 44,137 | 43,738 | 0 | 87,476 | – | 0 | 0 | – | – | 9,974 | 4,987.2 |
| B | s10k | 3 | 74,795.95 | 391,012.3 | 74,784 | 0 | 21.3 | 41.8 | 1.0 | 44,137 | 43,666 | 0 | 87,332 | – | 0 | 0 | – | – | 10,455 | 5,227.6 |
| C | s10k | 3 | 41,572.85 | 231,501.7 | 61,550 | 0 | 48.9 | 130.6 | 1.0 | 44,137 | 43,050 | 0 | 86,101 | – | 0 | 0 | – | – | 11,137 | 5,568.4 |
| D | s10k | 3 | 0.00 | 0 | 0 | 0 | 205.7 | 365.6 | 186.2 | 44,137 | 4,683 | 39,419 | 9,367 | 98.6 % | 0 | 0 | – | – | 732 | 365.9 |
| E | s10k | 3 | 0.00 | 0 | 0 | 0 | 205.7 | 365.6 | 186.2 | 44,137 | 4,683 | 39,419 | 9,367 | 98.6 % | 0 | 2.7 | 1.9 | – | 732 | 365.9 |

Traffic actually flown. With claims (D, E) a flight that is refused all its departure slots stays on the ground, so D and E are measured at lower traffic than A to C:

- `s_small` D: 21 drones airborne on average, 61.6 % of the flights given up on the ground; without claims (B): 56 airborne, none given up.
- `s_small` E: 21 drones airborne on average, 61.6 % of the flights given up on the ground; without claims (B): 56 airborne, none given up.
- `s1k` D: 180 drones airborne on average, 79.8 % of the flights given up on the ground; without claims (B): 1,089 airborne, none given up.
- `s1k` E: 180 drones airborne on average, 79.8 % of the flights given up on the ground; without claims (B): 1,089 airborne, none given up.
- `s10k` D: 732 drones airborne on average, 89.3 % of the flights given up on the ground; without claims (B): 10,455 airborne, none given up.
- `s10k` E: 732 drones airborne on average, 89.3 % of the flights given up on the ground; without claims (B): 10,455 airborne, none given up.

## Kernel

Wall-clock timings and table sizes. Max and peak columns are the largest over seeds, the others are means.

| Condition | Scenario | n | Tick median (ms) | Tick p99 (ms) | Tick max (ms) | Tick overruns | Decision median (µs) | Decision p99 (µs) | Queue mean | Queue max | Peak intervals | Peak actors | Peak claims | Peak tracks | Real-time factor |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | s_small | 3 | 0.65 | 1.03 | 2.76 | 0 | – | – | 0.0 | 0 | 0 | 80 | 0 | 75 | 177.41 |
| B | s_small | 3 | 0.69 | 1.10 | 6.92 | 0 | – | – | 0.0 | 0 | 0 | 88 | 0 | 83 | 153.32 |
| C | s_small | 3 | 0.74 | 1.18 | 3.75 | 0 | – | – | 0.0 | 0 | 0 | 91 | 0 | 86 | 131.61 |
| D | s_small | 3 | 1.77 | 3.66 | 7.44 | 0 | 207.2 | 695.2 | 0.0 | 0 | 13,799 | 85 | 72 | 79 | 119.71 |
| E | s_small | 3 | 1.80 | 4.04 | 8.45 | 0 | 203.3 | 735.3 | 0.0 | 0 | 13,799 | 85 | 72 | 79 | 114.51 |
| A | s1k | 3 | 4.05 | 7.25 | 94.02 | 0 | – | – | 0.0 | 0 | 0 | 1,106 | 0 | 1,093 | 31.31 |
| B | s1k | 3 | 4.43 | 8.44 | 99.98 | 0 | – | – | 0.0 | 0 | 0 | 1,202 | 0 | 1,192 | 25.08 |
| C | s1k | 3 | 5.71 | 9.95 | 86.69 | 0 | – | – | 0.0 | 0 | 0 | 1,244 | 0 | 1,231 | 17.02 |
| D | s1k | 3 | 17.89 | 33.32 | 161.91 | 0 | 302.4 | 1,468.9 | 0.0 | 0 | 181,948 | 468 | 408 | 458 | 19.99 |
| E | s1k | 3 | 18.37 | 31.59 | 172.93 | 0 | 303.1 | 1,379.5 | 0.0 | 0 | 181,948 | 468 | 408 | 458 | 18.62 |
| A | s10k | 3 | 66.26 | 291.99 | 350.19 | 0 | – | – | 0.0 | 0 | 0 | 10,326 | 0 | 10,298 | 3.07 |
| B | s10k | 3 | 63.61 | 299.44 | 340.83 | 0 | – | – | 0.0 | 0 | 0 | 10,814 | 0 | 10,788 | 2.95 |
| C | s10k | 3 | 73.07 | 332.23 | 400.07 | 0 | – | – | 0.0 | 0 | 0 | 11,597 | 0 | 11,566 | 1.64 |
| D | s10k | 3 | 156.94 | 266.47 | 1,011.33 | 0.3 | 619.2 | 2,613.8 | 0.1 | 84 | 1,074,931 | 1,557 | 1,331 | 1,515 | 3.08 |
| E | s10k | 3 | 157.86 | 250.38 | 1,075.50 | 3.3 | 614.1 | 2,604.2 | 0.1 | 90 | 1,074,931 | 1,550 | 1,335 | 1,515 | 2.97 |

Runs that left claim requests queued at the end of a tick (the wall-time budget `CLAIM_BUDGET_S` or `CLAIMS_PER_TICK` was reached; such a run is not reproducible bit for bit): s10k_D_1, s10k_D_2, s10k_D_3, s10k_E_1, s10k_E_2, s10k_E_3.

## Faults

| Fault | Condition | Scenario | n | Flights completed | Intrusions | Intrusions /1,000 fh | Collisions pair | Collisions static | Rogue collisions | Hold cascades | Contingent | Time to clear mean (ticks) | Time to clear max (ticks) | Not cleared | Uncovered releases |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| lost_link | D | s_small | 3 | 128 | 0 | 0.00 | 0 | 4.7 | 0 | 465.7 | 5.7 | 0.3 | 1 | 3 | 0 |
| lost_link | E | s_small | 3 | 128 | 0 | 0.00 | 0 | 4.7 | 0 | 465.7 | 5.7 | 0.3 | 1 | 3 | 0 |
| lost_link | D | s1k | 3 | 289 | 0.7 | 2.44 | 0 | 0 | 0 | 8,148 | 495 | 0.0094 | 9 | 25.7 | 0 |
| lost_link | E | s1k | 3 | 303 | 1.3 | 4.96 | 0 | 0 | 0 | 8,170.7 | 482.7 | 0.2 | 87 | 25 | 0 |
| lost_link + autoland 60 s (not in spec) | D | s_small | 3 | 185 | 0 | 0.00 | 0 | 1.3 | 0 | 806.3 | 12.3 | 71.2 | 125 | 0.7 | 0 |
| lost_link + autoland 60 s (not in spec) | E | s_small | 3 | 183 | 0.3 | 9.09 | 0 | 1 | 0 | 747.3 | 42.7 | 66.2 | 177 | 1 | 0 |
| lost_link + autoland 60 s (not in spec) | D | s1k | 3 | 641 | 1.3 | 4.91 | 0 | 4.7 | 0 | 9,658 | 68.3 | 48.9 | 164 | 1.7 | 0 |
| lost_link + autoland 60 s (not in spec) | E | s1k | 3 | 631 | 1.3 | 4.91 | 0 | 4 | 0 | 9,932.7 | 135 | 24.7 | 165 | 3 | 0 |
| drift | D | s_small | 3 | 326 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | E | s_small | 3 | 326 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | D | s1k | 3 | 1,786 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | E | s1k | 3 | 1,786 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| rogue | D | s_small | 3 | 130 | 0 | 0.00 | 0 | 0 | 0 | 1,307.3 | 2.7 | 0.0 | 0 | 0 | 0 |
| rogue | E | s_small | 3 | 129 | 0 | 0.00 | 0 | 0 | 0 | 1,243 | 3.3 | 0.0 | 0 | 0 | 0 |
| rogue | D | s1k | 3 | 974 | 0 | 0.00 | 0 | 0 | 0 | 6,752.7 | 11 | 0.0 | 0 | 0 | 0 |
| rogue | E | s1k | 3 | 969 | 0 | 0.00 | 0 | 0 | 0 | 6,889.7 | 20 | 4.3 | 44 | 0.3 | 0 |

## Plots

![Intrusions per 1,000 flight-hours by condition](docs/spatialos/reports/intrusions_vs_condition.png)

![Kernel tick time against airborne drones](docs/spatialos/reports/tick_time_vs_airborne.png)
