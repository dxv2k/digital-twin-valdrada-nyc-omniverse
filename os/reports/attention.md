# Human attention: does a sampled twin know how many people are where nobody measures?

**SYNTHETIC crowds and cameras.** The "real world" is a JuPedSim crowd with a demand hidden from the twin; only the part "Real counts" uses measured numbers.
Error = median over the held-out places of |estimate − counted| / counted, people per hour. 6 hidden crowds (worlds 1, 2, 3, 4, 5, 6), 17 choices of sampled places each, 3060 trials. In brackets: 5 to 95 %, bootstrap over the crowds.

![Error against samples](attention.png)

## RQ1: error at held-out places

| Sampled places | no camera | 2 cameras | 5 cameras | 10 cameras | mean of the sampled | 1 / distance² rule |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 42% (41%–44%) | 31% (28%–33%) | 28% (24%–31%) | 23% (21%–26%) | – | – |
| 2 | 34% (32%–36%) | 26% (25%–28%) | 26% (25%–27%) | 24% (23%–26%) | 36% (32%–40%) | 36% (34%–38%) |
| 4 | 31% (29%–33%) | 28% (27%–28%) | 25% (24%–27%) | 25% (23%–26%) | 35% (32%–37%) | 36% (33%–38%) |
| 8 | 29% (27%–31%) | 26% (23%–28%) | 24% (22%–26%) | 24% (22%–25%) | 33% (29%–36%) | 35% (32%–38%) |
| 12 | 26% (23%–28%) | 24% (22%–26%) | 22% (20%–24%) | 21% (20%–22%) | 32% (29%–34%) | 35% (30%–40%) |
| 16 | 20% (16%–22%) | 24% (21%–26%) | 21% (17%–23%) | 17% (14%–21%) | 30% (28%–34%) | 35% (32%–41%) |

- Without any sample the error is 42%. Sixteen places bring it to 20%, ten cameras alone to 23%, both to 17%; lowest: 16 places and 10 cameras, 17%.
- The simplest rule, the mean of the sampled places, gives 30% with 16 places. The twin without cameras is better than it from 2 places on.
- The held-out count is itself a count of 30 minutes: chance alone makes it uncertain by about 3% (median). No method can go below that.
- More is not always better: 16 places + 2 cameras 24% against 20% with 0. Differences of a few points are within the brackets.
- Where the cameras hang matters. "Chosen": the twin picks, one after the other, the sites that lower its own error at the count lines most; it sees no crowd for that. At random sites: 0 places + 5 cameras 40% (38%–42%) (chosen: 28%), 0 places + 10 cameras 45% (42%–47%) (chosen: 23%), 8 places + 5 cameras 34% (32%–36%) (chosen: 24%), 8 places + 10 cameras 38% (35%–42%) (chosen: 24%), 16 places + 5 cameras 34% (26%–36%) (chosen: 21%), 16 places + 10 cameras 32% (29%–32%) (chosen: 17%). Without any sensor it is 42%: cameras at random sites, many of them in side streets, do not help and can mislead the twin.
- Held-out lines whose middle is in view of a chosen camera: 16% (1440 cases); not in view: 27% (16920 cases).
- Is the stated error honest? It is too small. Within 1 σ (68 % expected): 44% without samples, 61% with 8 places, 53% with 8 places and 10 cameras; within 2 σ (95 %): 71%, 90%, 83%.

## Real counts: the 17 daily counts of the Times Square Alliance, no cameras

| Sampled places | this twin | mean of the sampled | 1 / distance² rule |
| --- | ---: | ---: | ---: |
| 0 | 49% (49%–49%) | – | – |
| 2 | 41% (38%–43%) | 29% (27%–33%) | 33% (31%–37%) |
| 4 | 35% (33%–38%) | 28% (26%–30%) | 28% (28%–31%) |
| 8 | 35% (33%–38%) | 31% (28%–33%) | 28% (25%–32%) |
| 12 | 33% (28%–38%) | 30% (27%–33%) | 33% (31%–36%) |
| 16 | 30% (26%–36%) | 28% (10%–38%) | 33% (14%–46%) |

- Baseline, measured before this work (`docs/spatialos/crowd.md`, `spatialos/crowd/demand.py`): leave-one-out **43 %** for trips fitted to 16 counts, 28 % for the mean of the other 16, 33 % for the distance rule.
- This twin, same counts, 16 given and the 17th predicted: **30%**. Better than 43 %, but still worse than the mean of the others (28%). That every place is equally busy before counting was chosen after seeing that the gravity prior loses to the plain mean on these same counts, so this number is not free of hindsight.
- There is no real camera data. Whether cameras lower the error at the real Times Square is not shown here.

## Attention on the wall of One Times Square

Median error of the attention score of 54 patches (seconds per hour) against the hidden crowd, and rank correlation over all patches and within one height row.

| Places + cameras | gaze 10°, full width 2° | gaze 10°, full width 10° | gaze 30°, full width 2° | gaze 30°, full width 10° |
| --- | ---: | ---: | ---: | ---: |
| 0 + 0 | 17% | 17% | 39% | 40% |
| 4 + 0 | 14% | 14% | 15% | 17% |
| 16 + 0 | 21% | 21% | 12% | 13% |
| 0 + 2 | 13% | 13% | 25% | 26% |
| 0 + 5 | 12% | 12% | 20% | 20% |
| 0 + 10 | 14% | 13% | 14% | 16% |
| 16 + 10 | 17% | 17% | 17% | 19% |

| Places + cameras: rank, all (in a row) | 10°, 2° | 10°, 10° | 30°, 2° | 30°, 10° |
| --- | ---: | ---: | ---: | ---: |
| 0 + 0 | 0.998 (0.85) | 0.998 (0.82) | 0.999 (0.64) | 0.999 (0.69) |
| 16 + 0 | 0.998 (0.85) | 0.998 (0.81) | 0.999 (0.75) | 0.999 (0.74) |
| 0 + 10 | 0.998 (0.85) | 0.998 (0.78) | 0.999 (0.65) | 0.999 (0.67) |
| 16 + 10 | 0.998 (0.85) | 0.998 (0.78) | 0.999 (0.78) | 0.999 (0.78) |

- For the wide gaze (30°) samples correct the level. For the narrow one (10°) only people straight in front of the wall matter, the prior is already close there, and samples do not help.
- The ranks are as good without any sample: on this wall height decides the order (known from test 3 of `docs/spatialos/crowd.md`).

## RQ2: time

Error after minutes of samples:

| Places + cameras | 1 min | 2 min | 5 min | 10 min | 20 min | 30 min |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 + 0 | 29% | 29% | 28% | 28% | 28% | 29% |
| 0 + 10 | 25% | 24% | 22% | 23% | 23% | 23% |
| 8 + 10 | 24% | 23% | 23% | 22% | 21% | 24% |

From sample to corrected estimate, one process, one BLAS thread, every sensor due at every step (median of 60 steps):

| People | Places | Cameras | Samples per step | Sampling, ms | Correction, ms | Estimate, ms | Sample to estimate, ms (p90) | Samples per second |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,741 | 2 | 0 | 2 | 0.1 | 21 | 4 | 25 (26) | 81 |
| 1,741 | 4 | 0 | 4 | 0.1 | 21 | 4 | 25 (26) | 159 |
| 1,741 | 8 | 0 | 8 | 0.2 | 22 | 4 | 26 (27) | 306 |
| 1,741 | 16 | 0 | 16 | 0.4 | 23 | 4 | 28 (30) | 579 |
| 1,741 | 16 | 2 | 18 | 1.2 | 24 | 4 | 30 (31) | 611 |
| 1,741 | 16 | 5 | 21 | 2.5 | 26 | 4 | 32 (35) | 650 |
| 1,741 | 16 | 10 | 26 | 4.5 | 27 | 4 | 36 (38) | 727 |
| 1,741 | 16 | 40 | 56 | 16.3 | 36 | 4 | 57 (59) | 992 |
| 1,741 | 16 | 84 | 100 | 34.6 | 53 | 4 | 92 (95) | 1,087 |
| 5,317 | 2 | 0 | 2 | 0.1 | 21 | 4 | 26 (27) | 78 |
| 5,317 | 4 | 0 | 4 | 0.2 | 21 | 4 | 26 (27) | 155 |
| 5,317 | 8 | 0 | 8 | 0.4 | 22 | 4 | 27 (28) | 302 |
| 5,317 | 16 | 0 | 16 | 0.7 | 25 | 4 | 29 (31) | 545 |
| 5,317 | 16 | 2 | 18 | 2.7 | 25 | 4 | 32 (34) | 560 |
| 5,317 | 16 | 5 | 21 | 5.7 | 26 | 4 | 36 (38) | 575 |
| 5,317 | 16 | 10 | 26 | 10.4 | 27 | 4 | 42 (44) | 619 |
| 5,317 | 16 | 40 | 56 | 40.0 | 38 | 4 | 82 (86) | 680 |
| 5,317 | 16 | 84 | 100 | 81.7 | 55 | 4 | 141 (148) | 710 |
| 10,425 | 2 | 0 | 2 | 0.2 | 19 | 4 | 23 (25) | 86 |
| 10,425 | 4 | 0 | 4 | 0.3 | 21 | 4 | 25 (26) | 162 |
| 10,425 | 8 | 0 | 8 | 0.6 | 22 | 4 | 26 (28) | 306 |
| 10,425 | 16 | 0 | 16 | 1.1 | 23 | 4 | 28 (30) | 564 |
| 10,425 | 16 | 2 | 18 | 4.6 | 23 | 4 | 32 (36) | 561 |
| 10,425 | 16 | 5 | 21 | 9.7 | 25 | 4 | 39 (41) | 542 |
| 10,425 | 16 | 10 | 26 | 17.7 | 27 | 4 | 48 (53) | 537 |
| 10,425 | 16 | 40 | 56 | 70.4 | 37 | 4 | 111 (115) | 507 |
| 10,425 | 16 | 84 | 100 | 148.7 | 53 | 4 | 207 (226) | 477 |

The machine (12 threads) was shared: load average about 7 during these measurements, so the times are upper bounds. A correction passes once over 3,535 pairs of gates × 256 members, however many sensors: 50 times the sensors cost 2.6 times as much.

## RQ3: more people

Time: the table above has 1,700 people, three recordings on top of each other, and all six (about 10,000 people; for timing only, no crowd could walk like that). Only the cameras' search for people in view grows with the crowd.

Error: world 1 with twice the trips, recorded for 10 minutes after 12 minutes of filling; the twin is told how busy the hour is, not where.

| People at once | 0 + 0 | 0 + 10 | 8 + 0 | 8 + 10 | 16 + 0 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1,741 | 44% | 23% | 34% | 26% | 15% |
| 3,559 | 42% | 22% | 34% | 24% | 33% |

One hidden crowd per row, 17 choices of places. **Not reached: a walking crowd of 10,000.** With 4 times the trips JuPedSim needed 10 minutes of wall time for one simulated minute at 7,400 people, with 71 people stuck so far (`os/runs/attention/truth.log`, shared machine), and was stopped; 6 times was stopped at 5,400 people while still filling.

## The twin as a running crowd

A second JuPedSim crowd runs beside the hidden one from the same minute 0 with the prior demand. From minute 15 on its arrivals follow the corrected demand, once a minute. Error at the held-out places, people who walked over the lines:

| 8 places, 5 cameras | corrected | never corrected |
| --- | ---: | ---: |
| world2, minutes 15 to 30 | 17% | 32% |
| world2, minutes 30 to 45 | 24% | 23% |
| world5, minutes 15 to 30 | 15% | 24% |
| world5, minutes 30 to 45 | 20% | 30% |
| world6, minutes 15 to 30 | 25% | 31% |
| world6, minutes 30 to 45 | 21% | 30% |

A trip takes about 8 minutes, so a corrected demand needs that long to arrive everywhere. Positions of people are not corrected, only the demand.

The flows come closer, the number of people does not: in the last 15 minutes world2 1,937 people in the corrected crowd, 1,514 in the hidden one; world5 2,085 people in the corrected crowd, 1,807 in the hidden one; world6 2,074 people in the corrected crowd, 1,717 in the hidden one; never corrected 1,552. Count lines do not say how far people walk.

## What is synthetic, what the twin knows, and what would break it

| | Hidden crowd | Twin |
|---|---|---|
| Demand | gravity trips with random trip length (200 to 900 m), gate factors (log-normal 0.7) and pair factors (0.5), fitted to the real 17 counts / 24, each changed by a log-normal factor of 0.25, and the visitors by 0.15 | starts from trips that make all 17 lines equally busy; the published number of visitors per day; no count |
| Routes | 4 random cost fields, other seeds for every world | 4 other cost fields, and 24 more to know how wrong routes can be: **the same family** |
| Walking | JuPedSim, waiting at red lights, blocked by others | one speed (1.24 m/s, from the PoC's run), mean wait at each light |
| Streets, signal plan | the same polygon and the same signals: **shared with the twin** | |
| Who exists | people who pass no count place are left out | the same: **shared** |

- Cameras: 84 possible sites at the ends of crosswalks, 6 m high, 90° wide, 45 m far, a look every 15 s; buildings block the view, trees, cars and people do not. 95 % of the people are found at the camera and 60 % at 45 m; each camera has its own constant error of scale (10 %). These numbers are assumptions, not a measured camera.
- Count stations: every 60 s, 3 % missed.
- The parameters of the twin were set on two other hidden crowds (worlds 101 and 102) and the PoC's own runs, not on the worlds reported here.
- The hidden demand is steady for the 45 minutes. A demand that changes within minutes was not tested.

## Files

`attention/sweep.jsonl` (trials of RQ1 and the wall), `attention/busy.jsonl` (RQ3), `attention/latency.json` (RQ2), `attention/real_counts.json` (real counts), `attention/running.jsonl` (running crowd), `attention/summary.json` (every number of the tables and the plot). The hidden crowds are in `os/runs/attention/` (not in git).

```bash
for w in 1 2 3 4 5 6; do uv run --group crowd python -m sos.bench.attention_truth --world $w; done      # about 25 min each on a free core
uv run --group crowd python -m sos.bench.attention_truth --world 1 --scale 2 --warm 12 --minutes 10
uv run --group crowd python -m sos.bench.attention --jobs 2
```
Needs `out/crowd/area.pkl` and `out/crowd/top.npy` (`docs/spatialos/crowd.md`).
