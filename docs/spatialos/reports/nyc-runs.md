# Spatial OS: all runs, synthetic city and NYC

- Runs: 231
- Scenarios: s_small, nyc_small, nyc_small_high, s1k, nyc_s1k, nyc_s1k_high, s10k, nyc_s10k, nyc_s10k_high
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
| A | nyc_small | 3 | 26,228.18 | 649.7 | 430.7 | 3,458 | 2.1 | 41.3 | 1.0 | 847 | 843 | 0 | 1,685 | – | 0 | 0 | – | – | 49 | 24.7 |
| B | nyc_small | 3 | 2,807.32 | 3.3 | 2.3 | 0 | 3.8 | 18.0 | 1.0 | 847 | 39 | 804 | 78 | – | 0 | 0 | – | – | 2 | 1.2 |
| C | nyc_small | 3 | 2,779.54 | 3.3 | 3 | 0 | 4.7 | 20.3 | 1.0 | 847 | 39 | 804 | 78 | – | 0 | 0 | – | – | 2 | 1.2 |
| D | nyc_small | 3 | 0.00 | 0 | 0 | 0 | 26.0 | 85.8 | 23.3 | 847 | 39 | 804 | 78 | 55.6 % | 0 | 0 | – | – | 2 | 1.1 |
| E | nyc_small | 3 | 0.00 | 0 | 0 | 0 | 26.0 | 85.8 | 23.3 | 847 | 39 | 804 | 78 | 55.6 % | 0 | 0 | – | – | 2 | 1.1 |
| A | nyc_small_high | 3 | 11,114.91 | 271.7 | 233.3 | 62 | 2.2 | 37.2 | 1.0 | 259 | 255 | 0 | 509 | – | 0 | 0 | – | – | 49 | 24.4 |
| B | nyc_small_high | 3 | 9,290.82 | 192.7 | 170.7 | 0 | 5.5 | 32.7 | 1.0 | 259 | 216 | 42 | 431 | – | 0 | 0 | – | – | 42 | 20.8 |
| C | nyc_small_high | 3 | 9,474.59 | 199.3 | 177.3 | 0 | 10.4 | 41.7 | 1.0 | 259 | 215 | 42 | 431 | – | 0 | 0 | – | – | 42 | 21.0 |
| D | nyc_small_high | 3 | 0.00 | 0 | 0 | 0 | 145.9 | 328.0 | 141.7 | 259 | 154 | 100 | 307 | 88.1 % | 0 | 0 | – | – | 30 | 15.2 |
| E | nyc_small_high | 3 | 0.00 | 0 | 0 | 0 | 145.9 | 328.0 | 141.7 | 259 | 154 | 100 | 307 | 88.1 % | 0 | 0 | – | – | 30 | 15.2 |
| A | s1k | 3 | 20,446.56 | 10,170.7 | 4,863 | 25,820 | 1.5 | 41.2 | 1.0 | 8,891 | 8,854 | 0 | 17,707 | – | 0 | 0 | – | – | 995 | 497.5 |
| B | s1k | 3 | 45,056.09 | 24,528.7 | 9,188.3 | 0 | 20.6 | 41.8 | 1.0 | 8,891 | 8,860 | 0 | 17,720 | – | 0 | 0 | – | – | 1,089 | 544.4 |
| C | s1k | 3 | 31,522.07 | 17,907 | 10,143 | 0 | 30.2 | 66.2 | 1.0 | 8,891 | 8,862 | 0 | 17,723 | – | 0 | 0 | – | – | 1,136 | 568.1 |
| D | s1k | 3 | 0.00 | 0 | 0 | 0 | 224.9 | 365.6 | 206.4 | 8,891 | 1,786 | 7,097 | 3,571 | 97.4 % | 0 | 0 | – | – | 180 | 90.2 |
| E | s1k | 3 | 0.00 | 0 | 0 | 0 | 224.9 | 365.6 | 206.4 | 8,891 | 1,786 | 7,097 | 3,571 | 97.4 % | 0 | 0 | – | – | 180 | 90.2 |
| A | nyc_s1k | 3 | 22,902.46 | 11,445.3 | 5,294.3 | 83,377.7 | 3.1 | 41.4 | 1.0 | 9,155 | 9,160 | 0 | 18,319 | – | 0 | 0 | – | – | 999 | 499.7 |
| B | nyc_s1k | 3 | 3,931.58 | 62.7 | 36.7 | 0 | 10.3 | 41.4 | 1.0 | 9,155 | 468 | 8,680 | 937 | – | 0 | 0 | – | – | 32 | 15.9 |
| C | nyc_s1k | 3 | 3,314.34 | 53 | 39.3 | 0 | 10.8 | 41.4 | 1.0 | 9,155 | 468 | 8,680 | 937 | – | 0 | 0 | – | – | 32 | 16.0 |
| D | nyc_s1k | 3 | 0.00 | 0 | 0 | 0 | 70.5 | 241.5 | 61.0 | 9,155 | 450 | 8,687 | 901 | 74.5 % | 0 | 0 | – | – | 31 | 15.4 |
| E | nyc_s1k | 3 | 0.00 | 0 | 0 | 0 | 70.5 | 241.5 | 61.0 | 9,155 | 450 | 8,687 | 901 | 74.5 % | 0 | 0 | – | – | 31 | 15.4 |
| A | nyc_s1k_high | 3 | 16,005.22 | 8,007.3 | 6,209 | 463 | 3.0 | 41.3 | 1.0 | 4,133 | 4,130 | 0 | 8,260 | – | 0 | 0 | – | – | 1,001 | 500.3 |
| B | nyc_s1k_high | 3 | 14,601.17 | 6,959.7 | 5,674.7 | 0 | 3.2 | 15.2 | 1.0 | 4,133 | 3,955 | 180 | 7,911 | – | 0 | 0 | – | – | 953 | 476.7 |
| C | nyc_s1k_high | 3 | 14,369.17 | 7,003.3 | 6,006.3 | 0 | 12.9 | 52.3 | 1.0 | 4,133 | 3,929 | 180 | 7,857 | – | 0 | 0 | – | – | 975 | 487.4 |
| D | nyc_s1k_high | 3 | 0.00 | 0 | 0 | 0 | 179.4 | 325.9 | 177.9 | 4,133 | 1,397 | 2,709 | 2,793 | 95.1 % | 0 | 0 | – | – | 326 | 163.1 |
| E | nyc_s1k_high | 3 | 0.00 | 0 | 0 | 0 | 179.4 | 325.9 | 177.9 | 4,133 | 1,397 | 2,709 | 2,793 | 95.1 % | 0 | 0 | – | – | 326 | 163.1 |
| A | s10k | 3 | 23,193.02 | 115,671 | 28,908 | 298,421.3 | 1.5 | 41.2 | 1.0 | 44,137 | 43,738 | 0 | 87,476 | – | 0 | 0 | – | – | 9,974 | 4,987.2 |
| B | s10k | 3 | 74,795.95 | 391,012.3 | 74,784 | 0 | 21.3 | 41.8 | 1.0 | 44,137 | 43,666 | 0 | 87,332 | – | 0 | 0 | – | – | 10,455 | 5,227.6 |
| C | s10k | 3 | 41,572.85 | 231,501.7 | 61,550 | 0 | 48.9 | 130.6 | 1.0 | 44,137 | 43,050 | 0 | 86,101 | – | 0 | 0 | – | – | 11,137 | 5,568.4 |
| D | s10k | 3 | 0.00 | 0 | 0 | 0 | 205.7 | 365.6 | 186.2 | 44,137 | 4,683 | 39,419 | 9,367 | 98.6 % | 0 | 0 | – | – | 732 | 365.9 |
| E | s10k | 3 | 0.00 | 0 | 0 | 0 | 205.7 | 365.6 | 186.2 | 44,137 | 4,683 | 39,419 | 9,367 | 98.6 % | 0 | 2.7 | 1.9 | – | 732 | 365.9 |
| A | nyc_s10k | 3 | 26,028.98 | 129,763.7 | 31,970.3 | 321,349 | 1.9 | 41.2 | 1.0 | 45,889 | 45,533 | 0 | 91,067 | – | 0 | 0 | – | – | 9,969 | 4,984.7 |
| B | nyc_s10k | 3 | 11,651.80 | 17,350 | 5,306.3 | 0 | 7.6 | 28.5 | 1.0 | 45,889 | 16,620 | 29,220 | 33,240 | – | 0 | 0 | – | – | 2,976 | 1,488.1 |
| C | nyc_s10k | 3 | 6,786.75 | 10,180.7 | 4,679 | 0 | 9.9 | 38.0 | 1.0 | 45,889 | 16,603 | 29,220 | 33,206 | – | 0 | 0 | – | – | 2,998 | 1,499.1 |
| D | nyc_s10k | 3 | 0.00 | 0 | 0 | 0 | 166.8 | 347.6 | 160.5 | 45,889 | 4,714 | 41,159 | 9,429 | 96.1 % | 0 | 0 | – | – | 636 | 318.1 |
| E | nyc_s10k | 3 | 0.00 | 0 | 0 | 0 | 166.8 | 347.6 | 160.5 | 45,889 | 4,714 | 41,159 | 9,429 | 96.1 % | 0 | 0.3 | 1.0 | – | 636 | 318.1 |
| A | nyc_s10k_high | 3 | 18,504.60 | 91,598.3 | 49,904.7 | 903.7 | 1.7 | 41.2 | 1.0 | 28,533 | 27,056 | 0 | 54,112 | – | 0 | 0 | – | – | 9,900 | 4,949.8 |
| B | nyc_s10k_high | 3 | 14,153.37 | 69,417.7 | 46,346 | 0 | 2.0 | 2.0 | 1.0 | 28,533 | 26,814 | 249 | 53,628 | – | 0 | 0 | – | – | 9,809 | 4,904.4 |
| C | nyc_s10k_high | 3 | 11,850.81 | 59,735.3 | 49,550.3 | 0 | 19.9 | 83.2 | 1.0 | 28,533 | 26,352 | 249 | 52,704 | – | 0 | 0 | – | – | 10,081 | 5,040.3 |
| D | nyc_s10k_high | 3 | 0.00 | 0 | 0 | 0 | 163.2 | 325.9 | 162.4 | 28,533 | 5,030 | 23,402 | 10,060 | 97.6 % | 0 | 0 | – | – | 1,525 | 762.4 |
| E | nyc_s10k_high | 3 | 0.00 | 0 | 0 | 0 | 163.2 | 325.9 | 162.3 | 28,533 | 5,031 | 23,406 | 10,061 | 97.6 % | 2.3 | 1.7 | 2.5 | 0.0 | 1,525 | 762.3 |

Traffic actually flown. With claims (D, E) a flight that is refused all its departure slots stays on the ground, so D and E are measured at lower traffic than A to C:

- `s_small` D: 21 drones airborne on average, 61.6 % of the flights given up on the ground; without claims (B): 56 airborne, none given up.
- `s_small` E: 21 drones airborne on average, 61.6 % of the flights given up on the ground; without claims (B): 56 airborne, none given up.
- `nyc_small` D: 2 drones airborne on average, 95.0 % of the flights given up on the ground; without claims (B): 2 airborne, 95.0 % given up.
- `nyc_small` E: 2 drones airborne on average, 95.0 % of the flights given up on the ground; without claims (B): 2 airborne, 95.0 % given up.
- `nyc_small_high` D: 30 drones airborne on average, 38.7 % of the flights given up on the ground; without claims (B): 42 airborne, 16.2 % given up.
- `nyc_small_high` E: 30 drones airborne on average, 38.7 % of the flights given up on the ground; without claims (B): 42 airborne, 16.2 % given up.
- `s1k` D: 180 drones airborne on average, 79.8 % of the flights given up on the ground; without claims (B): 1,089 airborne, none given up.
- `s1k` E: 180 drones airborne on average, 79.8 % of the flights given up on the ground; without claims (B): 1,089 airborne, none given up.
- `nyc_s1k` D: 31 drones airborne on average, 94.9 % of the flights given up on the ground; without claims (B): 32 airborne, 94.8 % given up.
- `nyc_s1k` E: 31 drones airborne on average, 94.9 % of the flights given up on the ground; without claims (B): 32 airborne, 94.8 % given up.
- `nyc_s1k_high` D: 326 drones airborne on average, 65.6 % of the flights given up on the ground; without claims (B): 953 airborne, 4.4 % given up.
- `nyc_s1k_high` E: 326 drones airborne on average, 65.6 % of the flights given up on the ground; without claims (B): 953 airborne, 4.4 % given up.
- `s10k` D: 732 drones airborne on average, 89.3 % of the flights given up on the ground; without claims (B): 10,455 airborne, none given up.
- `s10k` E: 732 drones airborne on average, 89.3 % of the flights given up on the ground; without claims (B): 10,455 airborne, none given up.
- `nyc_s10k` D: 636 drones airborne on average, 89.7 % of the flights given up on the ground; without claims (B): 2,976 airborne, 63.7 % given up.
- `nyc_s10k` E: 636 drones airborne on average, 89.7 % of the flights given up on the ground; without claims (B): 2,976 airborne, 63.7 % given up.
- `nyc_s10k_high` D: 1,525 drones airborne on average, 82.0 % of the flights given up on the ground; without claims (B): 9,809 airborne, 0.9 % given up.
- `nyc_s10k_high` E: 1,525 drones airborne on average, 82.0 % of the flights given up on the ground; without claims (B): 9,809 airborne, 0.9 % given up.

## Kernel

Wall-clock timings and table sizes. Max and peak columns are the largest over seeds, the others are means.

| Condition | Scenario | n | Tick median (ms) | Tick p99 (ms) | Tick max (ms) | Tick overruns | Decision median (µs) | Decision p99 (µs) | Queue mean | Queue max | Peak intervals | Peak actors | Peak claims | Peak tracks | Real-time factor |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | s_small | 3 | 0.65 | 1.03 | 2.76 | 0 | – | – | 0.0 | 0 | 0 | 80 | 0 | 75 | 177.41 |
| B | s_small | 3 | 0.69 | 1.10 | 6.92 | 0 | – | – | 0.0 | 0 | 0 | 88 | 0 | 83 | 153.32 |
| C | s_small | 3 | 0.74 | 1.18 | 3.75 | 0 | – | – | 0.0 | 0 | 0 | 91 | 0 | 86 | 131.61 |
| D | s_small | 3 | 1.77 | 3.66 | 7.44 | 0 | 207.2 | 695.2 | 0.0 | 0 | 13,799 | 85 | 72 | 79 | 119.71 |
| E | s_small | 3 | 1.80 | 4.04 | 8.45 | 0 | 203.3 | 735.3 | 0.0 | 0 | 13,799 | 85 | 72 | 79 | 114.51 |
| A | nyc_small | 3 | 0.74 | 1.54 | 4.46 | 0 | – | – | 0.0 | 0 | 0 | 78 | 0 | 72 | 157.43 |
| B | nyc_small | 3 | 0.52 | 0.90 | 2.67 | 0 | – | – | 0.0 | 0 | 0 | 19 | 0 | 12 | 196.86 |
| C | nyc_small | 3 | 0.51 | 0.87 | 5.82 | 0 | – | – | 0.0 | 0 | 0 | 19 | 0 | 12 | 195.90 |
| D | nyc_small | 3 | 0.58 | 1.22 | 9.17 | 0 | 206.1 | 933.5 | 0.0 | 0 | 1,365 | 19 | 10 | 12 | 174.40 |
| E | nyc_small | 3 | 0.59 | 1.21 | 8.54 | 0 | 203.0 | 982.2 | 0.0 | 0 | 1,365 | 19 | 10 | 12 | 168.30 |
| A | nyc_small_high | 3 | 0.85 | 1.90 | 23.18 | 0 | – | – | 0.0 | 0 | 0 | 76 | 0 | 71 | 159.06 |
| B | nyc_small_high | 3 | 0.77 | 1.40 | 10.10 | 0 | – | – | 0.0 | 0 | 0 | 65 | 0 | 60 | 172.13 |
| C | nyc_small_high | 3 | 0.69 | 1.20 | 4.29 | 0 | – | – | 0.0 | 0 | 0 | 65 | 0 | 60 | 176.14 |
| D | nyc_small_high | 3 | 1.09 | 2.48 | 14.65 | 0 | 275.7 | 1,021.0 | 0.0 | 0 | 12,182 | 61 | 54 | 56 | 130.63 |
| E | nyc_small_high | 3 | 1.03 | 2.34 | 6.61 | 0 | 252.4 | 924.4 | 0.0 | 0 | 12,182 | 61 | 54 | 56 | 131.13 |
| A | s1k | 3 | 4.05 | 7.25 | 94.02 | 0 | – | – | 0.0 | 0 | 0 | 1,106 | 0 | 1,093 | 31.31 |
| B | s1k | 3 | 4.43 | 8.44 | 99.98 | 0 | – | – | 0.0 | 0 | 0 | 1,202 | 0 | 1,192 | 25.08 |
| C | s1k | 3 | 5.71 | 9.95 | 86.69 | 0 | – | – | 0.0 | 0 | 0 | 1,244 | 0 | 1,231 | 17.02 |
| D | s1k | 3 | 17.89 | 33.32 | 161.91 | 0 | 302.4 | 1,468.9 | 0.0 | 0 | 181,948 | 468 | 408 | 458 | 19.99 |
| E | s1k | 3 | 18.37 | 31.59 | 172.93 | 0 | 303.1 | 1,379.5 | 0.0 | 0 | 181,948 | 468 | 408 | 458 | 18.62 |
| A | nyc_s1k | 3 | 8.30 | 30.26 | 307.14 | 0 | – | – | 0.0 | 0 | 0 | 1,096 | 0 | 1,087 | 16.73 |
| B | nyc_s1k | 3 | 1.13 | 8.71 | 37.51 | 0 | – | – | 0.0 | 0 | 0 | 69 | 0 | 56 | 19.21 |
| C | nyc_s1k | 3 | 1.20 | 12.76 | 37.06 | 0 | – | – | 0.0 | 0 | 0 | 69 | 0 | 57 | 13.33 |
| D | nyc_s1k | 3 | 2.09 | 18.00 | 94.02 | 0 | 331.1 | 7,391.2 | 0.0 | 0 | 14,392 | 89 | 66 | 77 | 13.30 |
| E | nyc_s1k | 3 | 2.00 | 10.57 | 26.06 | 0 | 332.4 | 4,153.0 | 0.0 | 0 | 14,392 | 89 | 66 | 77 | 19.00 |
| A | nyc_s1k_high | 3 | 7.49 | 28.40 | 66.01 | 0 | – | – | 0.0 | 0 | 0 | 1,082 | 0 | 1,076 | 17.98 |
| B | nyc_s1k_high | 3 | 7.30 | 30.44 | 102.89 | 0 | – | – | 0.0 | 0 | 0 | 1,041 | 0 | 1,034 | 16.99 |
| C | nyc_s1k_high | 3 | 9.08 | 41.93 | 100.64 | 0 | – | – | 0.0 | 0 | 0 | 1,066 | 0 | 1,059 | 10.62 |
| D | nyc_s1k_high | 3 | 18.11 | 54.70 | 702.15 | 0 | 611.1 | 4,679.6 | 0.00056 | 3 | 234,177 | 535 | 504 | 528 | 14.03 |
| E | nyc_s1k_high | 3 | 15.44 | 32.65 | 222.67 | 0 | 506.8 | 2,531.7 | 0.0 | 0 | 234,177 | 535 | 504 | 528 | 16.59 |
| A | s10k | 3 | 66.26 | 291.99 | 350.19 | 0 | – | – | 0.0 | 0 | 0 | 10,326 | 0 | 10,298 | 3.07 |
| B | s10k | 3 | 63.61 | 299.44 | 340.83 | 0 | – | – | 0.0 | 0 | 0 | 10,814 | 0 | 10,788 | 2.95 |
| C | s10k | 3 | 73.07 | 332.23 | 400.07 | 0 | – | – | 0.0 | 0 | 0 | 11,597 | 0 | 11,566 | 1.64 |
| D | s10k | 3 | 156.94 | 266.47 | 1,011.33 | 0.3 | 619.2 | 2,613.8 | 0.1 | 84 | 1,074,931 | 1,557 | 1,331 | 1,515 | 3.08 |
| E | s10k | 3 | 157.86 | 250.38 | 1,075.50 | 3.3 | 614.1 | 2,604.2 | 0.1 | 90 | 1,074,931 | 1,550 | 1,335 | 1,515 | 2.97 |
| A | nyc_s10k | 3 | 74.42 | 322.20 | 410.25 | 0 | – | – | 0.0 | 0 | 0 | 10,435 | 0 | 10,406 | 2.83 |
| B | nyc_s10k | 3 | 24.55 | 51.72 | 289.28 | 0 | – | – | 0.0 | 0 | 0 | 3,239 | 0 | 3,205 | 4.69 |
| C | nyc_s10k | 3 | 19.27 | 37.14 | 174.98 | 0 | – | – | 0.0 | 0 | 0 | 3,264 | 0 | 3,229 | 3.78 |
| D | nyc_s10k | 3 | 97.87 | 345.86 | 1,853.87 | 5.3 | 893.8 | 8,515.9 | 0.049 | 66 | 827,762 | 1,280 | 1,148 | 1,243 | 2.57 |
| E | nyc_s10k | 3 | 85.59 | 206.53 | 1,302.54 | 2 | 767.0 | 5,824.0 | 0.036 | 26 | 827,762 | 1,280 | 1,135 | 1,243 | 3.23 |
| A | nyc_s10k_high | 3 | 66.11 | 277.94 | 355.61 | 0 | – | – | 0.0 | 0 | 0 | 10,331 | 0 | 10,307 | 3.46 |
| B | nyc_s10k_high | 3 | 64.28 | 275.71 | 373.47 | 0 | – | – | 0.0 | 0 | 0 | 10,255 | 0 | 10,233 | 3.52 |
| C | nyc_s10k_high | 3 | 65.88 | 288.10 | 420.49 | 0 | – | – | 0.0 | 0 | 0 | 10,740 | 0 | 10,718 | 2.08 |
| D | nyc_s10k_high | 3 | 177.45 | 293.50 | 2,075.59 | 12.3 | 977.7 | 5,383.8 | 0.1 | 114 | 1,836,488 | 2,266 | 2,170 | 2,246 | 2.82 |
| E | nyc_s10k_high | 3 | 169.82 | 264.99 | 2,073.73 | 9 | 942.8 | 4,955.4 | 0.1 | 74 | 1,836,386 | 2,264 | 2,123 | 2,246 | 2.69 |

Runs that left claim requests queued at the end of a tick (the wall-time budget `CLAIM_BUDGET_S` or `CLAIMS_PER_TICK` was reached; such a run is not reproducible bit for bit): nyc_s10k_D_1, nyc_s10k_D_2, nyc_s10k_D_3, nyc_s10k_E_1, nyc_s10k_E_2, nyc_s10k_E_3, nyc_s10k_high_D_1, nyc_s10k_high_D_2, nyc_s10k_high_D_3, nyc_s10k_high_E_1, nyc_s10k_high_E_2, nyc_s10k_high_E_3, nyc_s1k_high_D_1, s10k_D_1, s10k_D_2, s10k_D_3, s10k_E_1, s10k_E_2, s10k_E_3.

## Faults

| Fault | Condition | Scenario | n | Flights completed | Intrusions | Intrusions /1,000 fh | Collisions pair | Collisions static | Rogue collisions | Hold cascades | Contingent | Time to clear mean (ticks) | Time to clear max (ticks) | Not cleared | Uncovered releases |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| lost_link | D | s_small | 3 | 128 | 0 | 0.00 | 0 | 4.7 | 0 | 465.7 | 5.7 | 0.3 | 1 | 3 | 0 |
| lost_link | E | s_small | 3 | 128 | 0 | 0.00 | 0 | 4.7 | 0 | 465.7 | 5.7 | 0.3 | 1 | 3 | 0 |
| lost_link | D | nyc_small | 3 | 39 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| lost_link | E | nyc_small | 3 | 39 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| lost_link | D | nyc_small_high | 3 | 43 | 0.3 | 15.57 | 0 | 0 | 0 | 138 | 241 | 0.0 | 0 | 4.7 | 0 |
| lost_link | E | nyc_small_high | 3 | 43 | 0 | 0.00 | 0 | 0 | 0 | 160.3 | 207.3 | 0.0 | 0 | 4 | 0 |
| lost_link | D | s1k | 3 | 289 | 0.7 | 2.44 | 0 | 0 | 0 | 8,148 | 495 | 0.0094 | 9 | 25.7 | 0 |
| lost_link | E | s1k | 3 | 303 | 1.3 | 4.96 | 0 | 0 | 0 | 8,170.7 | 482.7 | 0.2 | 87 | 25 | 0 |
| lost_link + autoland 60 s (not in spec) | D | s_small | 3 | 185 | 0 | 0.00 | 0 | 1.3 | 0 | 806.3 | 12.3 | 71.2 | 125 | 0.7 | 0 |
| lost_link + autoland 60 s (not in spec) | E | s_small | 3 | 183 | 0.3 | 9.09 | 0 | 1 | 0 | 747.3 | 42.7 | 66.2 | 177 | 1 | 0 |
| lost_link + autoland 60 s (not in spec) | D | nyc_small | 3 | 39 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| lost_link + autoland 60 s (not in spec) | E | nyc_small | 3 | 39 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| lost_link + autoland 60 s (not in spec) | D | nyc_small_high | 3 | 125 | 0 | 0.00 | 0 | 2 | 0 | 151.7 | 84 | 117.4 | 288 | 1 | 0 |
| lost_link + autoland 60 s (not in spec) | E | nyc_small_high | 3 | 103 | 0 | 0.00 | 0 | 1 | 0 | 209 | 40.3 | 36.1 | 393 | 1.7 | 0 |
| lost_link + autoland 60 s (not in spec) | D | s1k | 3 | 641 | 1.3 | 4.91 | 0 | 4.7 | 0 | 9,658 | 68.3 | 48.9 | 164 | 1.7 | 0 |
| lost_link + autoland 60 s (not in spec) | E | s1k | 3 | 631 | 1.3 | 4.91 | 0 | 4 | 0 | 9,932.7 | 135 | 24.7 | 165 | 3 | 0 |
| drift | D | s_small | 3 | 326 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | E | s_small | 3 | 326 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | D | nyc_small | 3 | 39 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | E | nyc_small | 3 | 39 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | D | nyc_small_high | 3 | 154 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | E | nyc_small_high | 3 | 154 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | D | s1k | 3 | 1,786 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| drift | E | s1k | 3 | 1,786 | 0 | 0.00 | 0 | 0 | 0 | 0 | 0 | – | – | 0 | 0 |
| rogue | D | s_small | 3 | 130 | 0 | 0.00 | 0 | 0 | 0 | 1,307.3 | 2.7 | 0.0 | 0 | 0 | 0 |
| rogue | E | s_small | 3 | 129 | 0 | 0.00 | 0 | 0 | 0 | 1,243 | 3.3 | 0.0 | 0 | 0 | 0 |
| rogue | D | nyc_small | 3 | 38 | 0 | 0.00 | 0 | 0 | 0 | 61.3 | 0 | – | – | 0 | 0 |
| rogue | E | nyc_small | 3 | 38 | 0 | 0.00 | 0 | 0 | 0 | 61.3 | 0 | – | – | 0 | 0 |
| rogue | D | nyc_small_high | 3 | 153 | 0 | 0.00 | 0 | 0 | 0 | 5.3 | 0 | – | – | 0 | 0 |
| rogue | E | nyc_small_high | 3 | 153 | 0 | 0.00 | 0 | 0 | 0 | 5.3 | 0.3 | 0.0 | 0 | 0 | 0 |
| rogue | D | s1k | 3 | 974 | 0 | 0.00 | 0 | 0 | 0 | 6,752.7 | 11 | 0.0 | 0 | 0 | 0 |
| rogue | E | s1k | 3 | 969 | 0 | 0.00 | 0 | 0 | 0 | 6,889.7 | 20 | 4.3 | 44 | 0.3 | 0 |

## Plots

![Intrusions per 1,000 flight-hours by condition](nyc_intrusions_vs_condition.png)

![Kernel tick time against airborne drones](nyc_tick_time_vs_airborne.png)
