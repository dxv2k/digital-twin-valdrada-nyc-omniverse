# Appendix: config-only variations (not the spec's run matrix)

Same code, same seeds (1, 2, 3), one config key changed with `--set`. These runs are not part of the five-condition table of the spec; they answer two questions the table raises.

1. Are the zero intrusions of D only the effect of flying less traffic? No: B and C at the traffic D actually flies still have hundreds of intrusions and collisions.
2. What limits the traffic that claims let through? Not mainly the collapse to one cruise layer (issue 9 in `../WORKLOG.md`): a low-rise city spreads the routes over all four layers and lifts the airborne count from 180 to 233. Shorter time buffers lift it to 253, both together to 331. Most flights still find none of their 8 departure slots free (issue 12).

| Scenario | Condition | Variation | Seeds | Mean airborne | Intrusions | Intrusions /1,000 fh | Pair collisions | Flights completed | Flights given up | Ground delay mean (s) | Routes by cruise layer iz 4 / 6 / 8 / 10 (%) |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| s1k | D | spec defaults (from `report.md`) | 3 | 180 | 0.0 | 0 | 0.0 | 1,786 | 79.8 % | 206 | 1 / 4 / 9 / 86 |
| s1k | B | spec defaults (from `report.md`) | 3 | 1,089 | 24,528.7 | 45,056 | 9,188.3 | 8,860 | 0.0 % | 1 | 0 / 1 / 5 / 94 |
| s1k | B | `scenario.airborne_target=180`: B at the traffic D actually flies | 3 | 197 | 779.7 | 7,903 | 301.0 | 1,605 | 0.0 % | 1 | 0 / 1 / 5 / 94 |
| s1k | C | `scenario.airborne_target=180`: C at the traffic D actually flies | 3 | 198 | 482.3 | 4,878 | 275.7 | 1,606 | 0.0 % | 1 | 0 / 1 / 5 / 94 |
| s10k | D | spec defaults (from `report.md`) | 3 | 732 | 0.0 | 0 | 0.0 | 4,683 | 89.3 % | 186 | 0 / 1 / 6 / 92 |
| s10k | B | `scenario.airborne_target=730`: B at the traffic D actually flies | 3 | 762 | 2,076.7 | 5,451 | 423.3 | 3,178 | 0.0 % | 1 | 0 / 0 / 1 / 99 |
| s10k | C | `scenario.airborne_target=730`: C at the traffic D actually flies | 3 | 762 | 813.7 | 2,136 | 265.3 | 3,178 | 0.0 % | 1 | 0 / 0 / 1 / 99 |
| s1k | B | `city.height_max_m=30`: buildings below every cruise layer | 3 | 995 | 7,644.7 | 15,371 | 4,374.7 | 8,856 | 0.0 % | 1 | 25 / 25 / 26 / 25 |
| s1k | D | `city.height_max_m=30`: buildings below every cruise layer | 3 | 233 | 0.0 | 0 | 0.0 | 2,396 | 72.9 % | 202 | 32 / 18 / 16 / 33 |
| s1k | D | `lib.t_buf=2` (default 5 ticks) | 3 | 253 | 0.0 | 0 | 0.0 | 2,422 | 72.6 % | 194 | 1 / 3 / 8 / 88 |
| s1k | D | `city.height_max_m=30` and `lib.t_buf=2` | 3 | 331 | 0.0 | 0 | 0.0 | 3,300 | 62.6 % | 186 | 32 / 19 / 19 / 31 |

Commands (4 runs at a time):

```
python -m spatialos.sweep --scenarios s1k  --conditions B C --seeds 1 2 3 --out runs/appx_equal_s1k  --set scenario.airborne_target=180
python -m spatialos.sweep --scenarios s10k --conditions B C --seeds 1 2 3 --out runs/appx_equal_s10k --set scenario.airborne_target=730
python -m spatialos.sweep --scenarios s1k  --conditions B D --seeds 1 2 3 --out runs/appx_lowrise    --set city.height_max_m=30
python -m spatialos.sweep --scenarios s1k  --conditions D   --seeds 1 2 3 --out runs/appx_tbuf2      --set lib.t_buf=2
python -m spatialos.sweep --scenarios s1k  --conditions D   --seeds 1 2 3 --out runs/appx_lowrise_tbuf2 --set city.height_max_m=30 lib.t_buf=2
```
