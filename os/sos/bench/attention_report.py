"""Writes os/reports/attention.md, attention.png and attention/summary.json from the result files of `sos.bench.attention`."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np



CAMERA_COLOURS = {0: "#4d4d4d", 2: "#9ecae1", 5: "#3182bd", 10: "#08306b"}


def read(path: Path) -> list[dict]:
    return [json.loads(s) for s in path.read_text().splitlines()] if path.exists() else []


def held_error(rs: list[dict], key: str = "estimate_h") -> np.ndarray:
    return np.concatenate([(np.abs(np.array(r[key]) - r["counted_h"]) / r["counted_h"])[r["held_out"]] for r in rs])


def interval(rs: list[dict], key: str = "estimate_h", group: str = "world") -> list[float]:
    """[median, 5 %, 95 %] of a bootstrap over the groups: the trials of one world are not independent."""
    by: dict = {}
    for r in rs:
        by.setdefault(r[group], []).append(r)
    e = [held_error(v, key) for v in by.values()]
    rng = np.random.default_rng(0)
    again = [np.median(np.concatenate([e[k] for k in rng.integers(len(e), size=len(e))])) for _ in range(1000)]
    return [float(np.median(np.concatenate(e))), *map(float, np.percentile(again, [5, 95]))]


def pick(rs: list[dict], n: int, c: int, rule: str = "chosen") -> list[dict]:
    return [r for r in rs if (r["places"], r["cameras"], r["rule"]) == (n, c, rule)]


def covered(rs: list[dict], times: float) -> float:
    """Share of the held-out counts within `times` the stated error of the estimate."""
    return float(np.mean(np.concatenate([(np.abs(np.array(r["estimate_h"]) - r["counted_h"]) <= times * np.array(r["error_h"]))[r["held_out"]] for r in rs])))


def cell(x: list[float]) -> str:
    return f"{x[0]:.0%} ({x[1]:.0%}–{x[2]:.0%})"


def table(head: list[str], rows: list[list]) -> str:
    return "\n".join("| " + " | ".join(map(str, r)) + " |" for r in (head, ["---"] + ["---:"] * (len(head) - 1), *rows))


def window_error(r: dict, first: int, last: int) -> np.ndarray:
    """Relative error at the held-out places of what walked over the lines in the minutes [first, last)."""
    sim, real = (np.array(r[k])[first:last].sum(0) for k in ("simulated_per_min", "counted_per_min"))
    return (np.abs(sim - real) / real)[r["held_out"]]


def write(out: Path) -> None:
    from sos.bench.attention import COUNT_S, LOOK_S, MARKS_MIN, SETTINGS

    runs, busy, moving = read(out / "sweep.jsonl"), read(out / "busy.jsonl"), read(out / "running.jsonl")
    real = json.loads((out / "real_counts.json").read_text())
    fast = json.loads((out / "latency.json").read_text())
    ns, cs = sorted({r["places"] for r in runs}), sorted({r["cameras"] for r in runs})
    worlds = sorted({r["world"] for r in runs})
    draws = len({r["draw"] for r in runs})
    curve = {f"{n},{c}": interval(pick(runs, n, c)) for n in ns for c in cs}
    lottery = {f"{r['places']},{r['cameras']}": None for r in runs if r["rule"] == "random"}
    lottery = {k: interval(pick(runs, *map(int, k.split(",")), "random")) for k in lottery}
    rule = {key: {n: interval(pick(runs, n, 0), key) for n in ns if n} for key in ("mean_h", "distance_h")}
    with_n = lambda n: [r for r in real if r["places"] == n]
    paper = {n: interval(with_n(n), group="draw") for n in ns}
    paper_rule = {key: {n: interval(with_n(n), key, "draw") for n in ns if n} for key in ("mean_h", "distance_h")}
    wall = {f"{n},{c}": [float(np.median([r["wall"][q]["median_error"] for r in pick(runs, n, c)])) for q in range(len(SETTINGS))] for n in ns for c in cs}
    ranks = {f"{n},{c}": [[float(np.median([r["wall"][q][k] for r in pick(runs, n, c)])) for q in range(len(SETTINGS))] for k in ("rank", "rank_in_row")] for n, c in ((0, 0), (16, 0), (0, 10), (16, 10))}
    time_cells = [(8, 0), (0, 10), (8, 10)]
    by_time = {f"{n},{c}": {m: float(np.median(np.concatenate([(np.abs(np.array(r["after_min"][str(m)]) - r["counted_h"]) / r["counted_h"])[r["held_out"]] for r in pick(runs, n, c)]))) for m in MARKS_MIN} for n, c in time_cells}
    seen = {}
    for inside in (True, False):
        e = [np.abs(np.array(r["estimate_h"]) - r["counted_h"]) / r["counted_h"] for r in runs if r["cameras"] and r["rule"] == "chosen"]
        m = [[q for q in r["held_out"] if r["line_in_view"][q] == inside] for r in runs if r["cameras"] and r["rule"] == "chosen"]
        x = np.concatenate([a[b] for a, b in zip(e, m)])
        seen["in view" if inside else "not in view"] = [float(np.median(x)), len(x)]
    summary = {"worlds": worlds, "draws": draws, "trials": len(runs), "held_out_error": curve, "held_out_error_random_cameras": lottery, "rules": rule,
               "real_counts": paper, "real_counts_rules": paper_rule, "wall_median_error": wall, "wall_rank_and_rank_in_row": ranks, "error_after_minutes": by_time, "cameras_line_in_view": seen,
               "within_1_and_2_sigma": {f"{n},{c}": [covered(pick(runs, n, c), 1), covered(pick(runs, n, c), 2)] for n in ns for c in cs}}

    figure(out.with_suffix(".png"), summary, ns, cs)

    text = [f"""# Human attention: does a sampled twin know how many people are where nobody measures?

**SYNTHETIC crowds and cameras.** The "real world" is a JuPedSim crowd with a demand hidden from the twin; only the part "Real counts" uses measured numbers.
Error = median over the held-out places of |estimate − counted| / counted, people per hour. {len(worlds)} hidden crowds (worlds {', '.join(map(str, worlds))}), {draws} choices of sampled places each, {len(runs)} trials. In brackets: 5 to 95 %, bootstrap over the crowds.

![Error against samples](attention.png)

## RQ1: error at held-out places
"""]
    text.append(table(["Sampled places", *(f"{c} cameras" if c else "no camera" for c in cs), "mean of the sampled", "1 / distance² rule"],
                      [[n, *(cell(curve[f"{n},{c}"]) for c in cs), *((cell(rule[k][n]) for k in rule) if n else ("–", "–"))] for n in ns]))
    start, best = curve["0,0"][0], min(curve, key=lambda k: curve[k][0])
    bn, bc = best.split(",")
    text.append(f"""
- Without any sample the error is {start:.0%}. Sixteen places bring it to {curve['16,0'][0]:.0%}, ten cameras alone to {curve['0,10'][0]:.0%}, both to {curve['16,10'][0]:.0%}; lowest: {bn} places and {bc} cameras, {curve[best][0]:.0%}.
- The simplest rule, the mean of the sampled places, gives {rule['mean_h'][16][0]:.0%} with 16 places. {'The twin without cameras is better than it from ' + str(min((n for n in ns if n and all(curve[f"{m},0"][0] < rule['mean_h'][m][0] for m in ns if m >= n)), default=None)) + ' places on.' if curve['16,0'][0] < rule['mean_h'][16][0] else 'The twin without cameras does not beat it: counts alone say little about a place that was not counted.'}
- The held-out count is itself a count of 30 minutes: chance alone makes it uncertain by about {0.6745 * float(np.median([1 / (c / 2) ** 0.5 for r in pick(runs, 0, 0) for c in r['counted_h']])):.0%} (median). No method can go below that.
- More is not always better: {', '.join(f"{n} places + {c} cameras {curve[f'{n},{c}'][0]:.0%} against {curve[f'{n},{p}'][0]:.0%} with {p}" for n in ns for p, c in zip(cs, cs[1:]) if curve[f'{n},{c}'][0] > curve[f'{n},{p}'][0]) or 'not seen in this table'}. Differences of a few points are within the brackets.
- Where the cameras hang matters. "Chosen": the twin picks, one after the other, the sites that lower its own error at the count lines most; it sees no crowd for that. At random sites: {', '.join(f"{k.split(',')[0]} places + {k.split(',')[1]} cameras {cell(v)} (chosen: {curve[k][0]:.0%})" for k, v in sorted(lottery.items(), key=lambda x: tuple(map(int, x[0].split(',')))))}. Without any sensor it is {start:.0%}: cameras at random sites, many of them in side streets, do not help and can mislead the twin.
- Held-out lines whose middle is in view of a chosen camera: {seen['in view'][0]:.0%} ({seen['in view'][1]} cases); not in view: {seen['not in view'][0]:.0%} ({seen['not in view'][1]} cases).
- Is the stated error honest? It is too small. Within 1 σ (68 % expected): {summary['within_1_and_2_sigma']['0,0'][0]:.0%} without samples, {summary['within_1_and_2_sigma']['8,0'][0]:.0%} with 8 places, {summary['within_1_and_2_sigma']['8,10'][0]:.0%} with 8 places and 10 cameras; within 2 σ (95 %): {summary['within_1_and_2_sigma']['0,0'][1]:.0%}, {summary['within_1_and_2_sigma']['8,0'][1]:.0%}, {summary['within_1_and_2_sigma']['8,10'][1]:.0%}.

## Real counts: the 17 daily counts of the Times Square Alliance, no cameras
""")
    text.append(table(["Sampled places", "this twin", "mean of the sampled", "1 / distance² rule"], [[n, cell(paper[n]), *((cell(paper_rule[k][n]) for k in paper_rule) if n else ("–", "–"))] for n in ns]))
    text.append(f"""
- Baseline, measured before this work (`docs/spatialos/crowd.md`, `spatialos/crowd/demand.py`): leave-one-out **43 %** for trips fitted to 16 counts, 28 % for the mean of the other 16, 33 % for the distance rule.
- This twin, same counts, 16 given and the 17th predicted: **{paper[16][0]:.0%}**. {'Better than 43 %, but ' if paper[16][0] < 0.43 else ''}{'still worse than the mean of the others (' + format(paper_rule['mean_h'][16][0], '.0%') + ')' if paper[16][0] > paper_rule['mean_h'][16][0] else 'and better than the mean of the others (' + format(paper_rule['mean_h'][16][0], '.0%') + ')'}. That every place is equally busy before counting was chosen after seeing that the gravity prior loses to the plain mean on these same counts, so this number is not free of hindsight.
- There is no real camera data. Whether cameras lower the error at the real Times Square is not shown here.

## Attention on the wall of One Times Square

Median error of the attention score of 54 patches (seconds per hour) against the hidden crowd, and rank correlation over all patches and within one height row.
""")
    text.append(table(["Places + cameras", *(f"gaze {a:.0f}°, full width {b:.0f}°" for a, b in SETTINGS)], [[k.replace(",", " + "), *(f"{x:.0%}" for x in wall[k])] for k in (f"{n},{c}" for n, c in ((0, 0), (4, 0), (16, 0), (0, 2), (0, 5), (0, 10), (16, 10)))]))
    text.append("")
    text.append(table(["Places + cameras: rank, all (in a row)", *(f"{a:.0f}°, {b:.0f}°" for a, b in SETTINGS)], [[k.replace(",", " + "), *(f"{x:.3f} ({y:.2f})" for x, y in zip(*v))] for k, v in ranks.items()]))
    text.append("""
- For the wide gaze (30°) samples correct the level. For the narrow one (10°) only people straight in front of the wall matter, the prior is already close there, and samples do not help.
- The ranks are as good without any sample: on this wall height decides the order (known from test 3 of `docs/spatialos/crowd.md`).

## RQ2: time
""")
    text.append("Error after minutes of samples:\n")
    text.append(table(["Places + cameras", *(f"{m} min" for m in MARKS_MIN)], [[k.replace(",", " + "), *(f"{v[m]:.0%}" for m in MARKS_MIN)] for k, v in by_time.items()]))
    text.append("\nFrom sample to corrected estimate, one process, one BLAS thread, every sensor due at every step (median of 60 steps):\n")
    text.append(table(["People", "Places", "Cameras", "Samples per step", "Sampling, ms", "Correction, ms", "Estimate, ms", "Sample to estimate, ms (p90)", "Samples per second"],
                      [[f"{f['people']:,.0f}", f["places"], f["cameras"], f"{f['samples_per_step']:.0f}", f"{f['sample_ms']:.1f}", f"{f['correct_ms']:.0f}", f"{f['estimate_ms']:.0f}", f"{f['sample_to_estimate_ms']:.0f} ({f['sample_to_estimate_ms_p90']:.0f})", f"{f['samples_per_s']:,.0f}"] for f in fast]))
    load = [f["load_average"] for f in fast]
    text.append(f"\nThe machine (12 threads) was shared: load average about {np.mean(load):.0f} during these measurements, so the times are upper bounds. A correction passes once over 3,535 pairs of gates × 256 members, however many sensors: 50 times the sensors cost {fast[8]['correct_ms'] / fast[0]['correct_ms']:.1f} times as much.")
    if busy:
        text.append("""
## RQ3: more people

Time: the table above has 1,700 people, three recordings on top of each other, and all six (about 10,000 people; for timing only, no crowd could walk like that). Only the cameras' search for people in view grows with the crowd.

Error: world 1 with twice the trips, recorded for 10 minutes after 12 minutes of filling; the twin is told how busy the hour is, not where.
""")
        cells = sorted({(r["places"], r["cameras"]) for r in busy})
        rows = []
        for name in ["world1", *sorted({r["crowd"] for r in busy})]:
            rs = [r for r in (busy if name != "world1" else runs) if r["crowd"] == name]
            if rs:
                rows.append([f"{rs[0]['alive_mean']:,.0f}", *(f"{np.median(held_error(pick(rs, n, c))):.0%}" for n, c in cells)])
        text.append(table(["People at once", *(f"{n} + {c}" for n, c in cells)], rows))
        text.append("\nOne hidden crowd per row, 17 choices of places. **Not reached: a walking crowd of 10,000.** With 4 times the trips JuPedSim needed 10 minutes of wall time for one simulated minute at 7,400 people, with 71 people stuck so far (`os/runs/attention/truth.log`, shared machine), and was stopped; 6 times was stopped at 5,400 people while still filling.")
    if moving:
        text.append("\n## The twin as a running crowd\n\nA second JuPedSim crowd runs beside the hidden one from the same minute 0 with the prior demand. From minute 15 on its arrivals follow the corrected demand, once a minute. Error at the held-out places, people who walked over the lines:\n")
        free = next((r for r in moving if r["places"] == r["cameras"] == 0), None)
        rows = []
        for r in (r for r in moving if r["places"]):
            base = dict(free, counted_per_min=r["counted_per_min"], held_out=r["held_out"]) if free else None
            for a, b in ((15, 30), (30, 45)):
                rows.append([f"{r['crowd']}, minutes {a} to {b}", f"{np.median(window_error(r, a, b)):.0%}", f"{np.median(window_error(base, a, b)):.0%}" if base else "–"])
        text.append(table([f"{moving[-1]['places']} places, {moving[-1]['cameras']} cameras", "corrected", "never corrected"], rows))
        text.append("\nA trip takes about 8 minutes, so a corrected demand needs that long to arrive everywhere. Positions of people are not corrected, only the demand.")
        size = {r["crowd"]: r["alive_mean"] for r in runs}
        text.append("\nThe flows come closer, the number of people does not: in the last 15 minutes "
                    + "; ".join(f"{r['crowd']} {np.mean(r['people_per_min'][-15:]):,.0f} people in the corrected crowd, {size[r['crowd']]:,.0f} in the hidden one" for r in moving if r["places"])
                    + (f"; never corrected {np.mean(free['people_per_min'][-15:]):,.0f}" if free else "") + ". Count lines do not say how far people walk.")
    text.append(f"""
## What is synthetic, what the twin knows, and what would break it

| | Hidden crowd | Twin |
|---|---|---|
| Demand | gravity trips with random trip length (200 to 900 m), gate factors (log-normal 0.7) and pair factors (0.5), fitted to the real 17 counts / 24, each changed by a log-normal factor of 0.25, and the visitors by 0.15 | starts from trips that make all 17 lines equally busy; the published number of visitors per day; no count |
| Routes | 4 random cost fields, other seeds for every world | 4 other cost fields, and 24 more to know how wrong routes can be: **the same family** |
| Walking | JuPedSim, waiting at red lights, blocked by others | one speed (1.24 m/s, from the PoC's run), mean wait at each light |
| Streets, signal plan | the same polygon and the same signals: **shared with the twin** | |
| Who exists | people who pass no count place are left out | the same: **shared** |

- Cameras: 84 possible sites at the ends of crosswalks, 6 m high, 90° wide, 45 m far, a look every {LOOK_S:.0f} s; buildings block the view, trees, cars and people do not. 95 % of the people are found at the camera and 60 % at 45 m; each camera has its own constant error of scale (10 %). These numbers are assumptions, not a measured camera.
- Count stations: every {COUNT_S:.0f} s, 3 % missed.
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
""")
    out.with_suffix(".md").write_text("\n".join(text))
    summary["latency"] = fast
    summary["running"] = [{"crowd": r["crowd"], "places": r["places"], "cameras": r["cameras"], "error_last_15_min": float(np.median(window_error(r, 30, 45)))} for r in moving]
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(out.with_suffix(".md"), f"{len(runs)} trials")


def figure(path: Path, s: dict, ns: list[int], cs: list[int]) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (a, b, c) = plt.subplots(1, 3, figsize=(15, 4.8), width_ratios=(1.25, 1, 1))
    for k in cs:
        y = np.array([s["held_out_error"][f"{n},{k}"] for n in ns]) * 100
        a.fill_between(ns, y[:, 1], y[:, 2], color=CAMERA_COLOURS[k], alpha=0.12, lw=0)
        a.plot(ns, y[:, 0], "o-", color=CAMERA_COLOURS[k], lw=2, label=f"twin, {k} cameras" if k else "twin, no camera")
    counted = [n for n in ns if n]
    a.plot(counted, [100 * s["rules"]["mean_h"][n][0] for n in counted], "--", color="#d95f02", label="mean of the sampled places")
    a.set_title("Hidden crowds (synthetic)")
    y = np.array([s["real_counts"][n] for n in ns]) * 100
    b.fill_between(ns, y[:, 1], y[:, 2], color=CAMERA_COLOURS[0], alpha=0.12, lw=0)
    b.plot(ns, y[:, 0], "o-", color=CAMERA_COLOURS[0], lw=2, label="twin, no camera")
    b.plot(counted, [100 * s["real_counts_rules"]["mean_h"][n][0] for n in counted], "--", color="#d95f02", label="mean of the sampled places")
    b.plot([16], [43], "x", color="#b2182b", ms=9, mew=2.5, label="before this work, leave-one-out")
    b.set_title("Real counts of Times Square")
    for k in cs:
        c.plot(ns, [100 * s["wall_median_error"][f"{n},{k}"][3] for n in ns], "o-", color=CAMERA_COLOURS[k], lw=2, label=f"{k} cameras" if k else "no camera")
    c.set_title("Attention on the wall (synthetic)")
    c.set_ylabel("median error of 54 patches, %")
    a.set_ylabel("median error at held-out places, %")
    for ax in (a, b, c):
        ax.set_xlabel("sampled places (count stations)")
        ax.set_xticks(ns); ax.set_ylim(0); ax.grid(alpha=0.25); ax.spines[["top", "right"]].set_visible(False)
        ax.legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
