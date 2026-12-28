"""Every number of the deck and the report, read from the committed file it comes from.

    uv run python docs/spatialos/slides/numbers.py

Writes `numbers.tex` (one macro value per key, used as `\\N{key}`) and `numbers-frames.tex` (appendix: source, name,
value). Stops when a source no longer has the number, when a slide uses an unknown key, or when a slide has a
digit that is neither `\\N{...}` nor on the short list of numbers that are not results (`PLAIN`).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REPORT = "docs/spatialos/reports/report.md"
APPX = "docs/spatialos/reports/appendix-variations.md"
NYC = "docs/spatialos/reports/nyc.md"
RUNS = "docs/spatialos/reports/nyc-runs.md"
LOG = "docs/spatialos/WORKLOG.md"
CONF = "configs/defaults.yaml"
LIMITS = "spatialos/kernel/limits.py"
TEXS = ("deck.tex", "glossary.tex", "glossary-more.tex", "glossary-eval.tex", "appendix.tex", "report.tex")

_text: dict[str, str] = {}


def text(path: str) -> str:
    if path not in _text:
        _text[path] = (ROOT / path).read_text()
    return _text[path]


def cells(line: str) -> list[str]:
    return [c.strip().replace("`", "") for c in line.strip().strip("|").split("|")]


def table(path: str, section: str, row: tuple, col: str) -> str:
    """The cell `col` of the first row whose leading cells are `row`, in the first table after `## section`."""
    body = text(path).split(f"\n## {section}\n", 1)[1] if section else text(path)
    lines = body.split("\n")
    i = next(k for k, ln in enumerate(lines) if ln.startswith("|"))
    head = cells(lines[i])
    for ln in lines[i + 2:]:
        if not ln.startswith("|"):
            break
        c = cells(ln)
        if tuple(c[:len(row)]) == row:
            return c[head.index(col)]
    raise SystemExit(f"{path}: no row {row} in '{section}'")


def appx(row: str, col: str) -> str:
    for ln in text(APPX).split("\n"):
        if ln.startswith(row):
            return cells(ln)[["Scenario", "Condition", "Variation", "Seeds", "airborne", "intr", "rate", "coll",
                              "done", "givenup"].index(col)]
    raise SystemExit(f"{APPX}: no row {row}")


def rx(path: str, pattern: str) -> str:
    m = re.search(pattern, text(path))
    if not m:
        raise SystemExit(f"{path}: /{pattern}/ not found")
    return m.group(1)


def js(name: str, path: str):
    d = json.loads(text(f"docs/spatialos/slides/data/{name}"))
    for k in path.split("."):
        d = d[k]
    return d


def conf(path: str):
    d = yaml.safe_load(text(CONF))
    for k in path.split("."):
        d = d[k]
    return d


def num(s) -> float:
    return float(str(s).replace(",", "").replace("%", "").strip())


def fmt(x) -> str:
    """12345.0 -> 12,345 ; 0.25 -> 0.25"""
    if isinstance(x, str):          # the mean count of three seeds has no meaningful decimal above 1,000
        return f"{float(x.replace(',', '')):,.0f}" if re.fullmatch(r"\d+,\d{3}\.\d+", x) else x
    if float(x).is_integer():
        return f"{int(x):,}"
    return f"{x:,.10g}"


N: dict[str, tuple[str, str]] = {}      # key -> (value as printed, source)


def add(key: str, value, source: str) -> None:
    assert key not in N, key
    N[key] = (fmt(value), source)


def build() -> None:
    # ---- report.md, final sweep on the synthetic city
    for sc in ("s_small", "s1k", "s10k"):
        for c in "ABCDE":
            r = (c, sc)
            k = f"{c}.{sc.replace('_', '')}"
            for short, col in (("rate", "Intrusions /1,000 fh"), ("intr", "Intrusions"), ("coll", "Collisions pair"),
                               ("static", "Collisions static"), ("air", "Mean airborne"), ("fh", "Flight-hours"),
                               ("perh", "Completed /h"), ("rej", "Rejected ratio"), ("gdelay", "Ground delay mean (s)"),
                               ("delay", "Delay mean (s)"), ("nonconf", "Non-conf. count"), ("done", "Flights completed"),
                               ("spawned", "Flights spawned"), ("cascades", "Hold cascades")):
                add(f"{k}.{short}", table(REPORT, "Results", r, col), f"report.md, Results, {c} {sc}")
            for short, col in (("tick", "Tick median (ms)"), ("p99", "Tick p99 (ms)"), ("max", "Tick max (ms)"),
                               ("over", "Tick overruns"), ("dec", "Decision median (µs)"), ("rtf", "Real-time factor"),
                               ("ivals", "Peak intervals"), ("queue", "Queue max"), ("actors", "Peak actors")):
                add(f"{k}.{short}", table(REPORT, "Kernel", r, col), f"report.md, Kernel, {c} {sc}")
    for sc in ("s_small", "s1k", "s10k"):
        add(f"D.{sc.replace('_', '')}.given", rx(REPORT, rf"- `{sc}` D: [^.]*?([\d.]+) % of the flights given up"),
            f"report.md, Traffic actually flown, D {sc}")
    for f, name in (("lost", "lost_link"), ("auto", "lost_link + autoland 60 s (not in spec)"), ("drift", "drift"),
                    ("rogue", "rogue")):
        for c in "DE":
            for sc in ("s_small", "s1k"):
                for short, col in (("intr", "Intrusions"), ("rate", "Intrusions /1,000 fh"), ("coll", "Collisions pair"),
                                   ("static", "Collisions static"), ("casc", "Hold cascades"), ("cont", "Contingent"),
                                   ("clear", "Time to clear mean (ticks)"), ("clearmax", "Time to clear max (ticks)"),
                                   ("not", "Not cleared"), ("done", "Flights completed"), ("rcoll", "Rogue collisions"),
                                   ("unc", "Uncovered releases")):
                    add(f"{f}.{c}.{sc.replace('_', '')}.{short}", table(REPORT, "Faults", (name, c, sc), col),
                        f"report.md, Faults, {name} {c} {sc}")
    add("runs.main", rx(REPORT, r"- Runs: (\d+)"), "report.md, header")
    add("runs.all", rx(RUNS, r"- Runs: (\d+)"), "nyc-runs.md, header")

    # ---- appendix-variations.md
    for key, row in (("eqB.s1k", "| s1k | B | `scenario.airborne_target=180`"),
                     ("eqC.s1k", "| s1k | C | `scenario.airborne_target=180`"),
                     ("eqB.s10k", "| s10k | B | `scenario.airborne_target=730`"),
                     ("eqC.s10k", "| s10k | C | `scenario.airborne_target=730`"),
                     ("low.s1k", "| s1k | D | `city.height_max_m=30`: "),
                     ("tbuf.s1k", "| s1k | D | `lib.t_buf=2` (default"),
                     ("both.s1k", "| s1k | D | `city.height_max_m=30` and `lib.t_buf=2`")):
        for col in ("airborne", "intr", "rate", "coll", "done", "givenup"):
            add(f"{key}.{col}", re.sub(r"^0\.0$", "0", appx(row, col).replace(" %", "")), f"appendix-variations.md, {key}")

    # ---- NYC
    for sc in ("nyc_s1k", "nyc_s1k_high", "nyc_s10k", "nyc_s10k_high", "nyc_small", "nyc_small_high"):
        k = sc.replace("_", "")
        for c in "BD":
            for short, col in (("intr", "Intrusions"), ("rate", "Intrusions /1,000 fh"), ("coll", "Collisions pair"),
                               ("air", "Mean airborne"), ("perh", "Completed /h"), ("rej", "Rejected ratio"),
                               ("fh", "Flight-hours")):
                add(f"{c}.{k}.{short}", table(RUNS, "Results", (c, sc), col), f"nyc-runs.md, Results, {c} {sc}")
        add(f"D.{k}.givenup", rx(RUNS, rf"- `{sc}` D: [^.]*?([\d.]+) % of the flights given up"),
            f"nyc-runs.md, Traffic actually flown, D {sc}")
        add(f"D.{k}.pad", table(NYC, "Refused requests by cause", (sc, "D"), "First conflict in a pad column")
            .replace(" %", ""), f"nyc.md, Refused requests by cause, {sc}")
    for sc in ("s_small", "s1k", "s10k"):
        add(f"D.{sc.replace('_', '')}.pad", table(NYC, "Refused requests by cause", (sc, "D"),
                                                  "First conflict in a pad column").replace(" %", ""),
            f"nyc.md, Refused requests by cause, {sc}")
        add(f"B.{sc.replace('_', '')}.top", table(NYC, "Cruise layer flown", (sc, "B"), "4th").replace(" %", ""),
            f"nyc.md, Cruise layer flown, {sc} B")
    add("noroute.spec", table(NYC, "Height of the cruise layers", ("45 to 105",), "Trips without a route")
        .replace(" %", ""), "nyc.md, Height of the cruise layers")
    add("noroute.high", table(NYC, "Height of the cruise layers", ("405 to 465",), "Trips without a route")
        .replace(" %", ""), "nyc.md, Height of the cruise layers")
    for d in ("0", "10,000"):
        add(f"fps.{d.replace(',', '')}", table(NYC, "Frame rate", (d,), "Frames per second"), "nyc.md, Frame rate")
    add("los.stay", rx(NYC, r"(\d+) % of the detections stay"), "nyc.md, Radar")
    add("rtx.sees", rx(NYC, r"Sees (\d+) % of the airborne drones"), "nyc.md, Radar")
    add("rtx.stub", rx(NYC, r"the stub radar of the same tower (\d+) %"), "nyc.md, Radar")
    add("rtx.ghosts", rx(NYC, r"(\d+) detections a tick with 0 drones"), "nyc.md, Radar")

    # ---- WORKLOG.md
    add("rogue.seeds", rx(LOG, r"zero collisions with the rogue over (\d+) seeds"), "WORKLOG.md, Results, M4")
    add("lost.done", rx(LOG, r"(\d+) flights completed against 1,786 without the fault"), "WORKLOG.md, issue 24")
    add("lost.tick", rx(LOG, r"kernel tick median (\d+) ms"), "WORKLOG.md, issue 24")
    add("hold.found", rx(LOG, r"(\d+) of 5,074 holds were found outside"), "WORKLOG.md, issue 23")
    add("hold.all", rx(LOG, r"312 of ([\d,]+) holds were found outside"), "WORKLOG.md, issue 23")
    add("hold.stop", rx(LOG, r"needs about (\d+) m to stop"), "WORKLOG.md, issue 23")
    add("hot.conf", rx(LOG, r"\(claim decisions\) (\d+) % and"), "WORKLOG.md, Hotspots")
    add("hot.tube", rx(LOG, r"`RoutePlanner._tube` (\d+) %"), "WORKLOG.md, Hotspots")
    add("wind.ctrl", rx(LOG, r"leave its 8 m tube at (\d+ to \d+) m/s").replace(" to ", " to "), "WORKLOG.md, issue 35")
    add("drift.test", rx(LOG, r"The conformance tests use a (\d+) m/s bias"), "WORKLOG.md, issue 18")
    add("long.route", rx(LOG, r"longer than about ([\d.]+) km"), "WORKLOG.md, issue 11")
    add("spec.target", rx(LOG, r"`s1k`: 180 against ([\d,]*\d)"), "WORKLOG.md, issue 12")
    add("spec.target10", rx(LOG, r"`s10k`: 732 against ([\d,]*\d)"), "WORKLOG.md, issue 12")
    add("wind.drones", rx(LOG, r"\| (\d+), by 3 drones"), "WORKLOG.md, Results v3")

    # ---- film runs (one seed), copies of metrics.json
    for run in ("request", "delivery", "wind", "wind_blind"):
        f = f"film_{run}_metrics.json"
        k = run.replace("_", "")
        for short, p in (("intr", "metrics.intrusions"), ("cp", "metrics.collisions_pair"),
                         ("cs", "metrics.collisions_static"), ("nonconf", "metrics.nonconformance_count"),
                         ("dec", "metrics.claims_decided"), ("rej", "metrics.claims_rejected"),
                         ("first", "fleet.legs.first_try"), ("offered", "fleet.legs.offered"),
                         ("waited", "fleet.legs.waited"), ("parcels", "fleet.parcels_delivered"),
                         ("orders", "fleet.orders"), ("small", "fleet.registered.small"), ("big", "fleet.registered.big"),
                         ("told", "fleet.weather.notified"), ("cut", "fleet.weather.claims_cut"),
                         ("layer", "fleet.weather.amended.layer"), ("around", "fleet.weather.amended.around"),
                         ("divert", "fleet.weather.amended.divert"), ("back", "fleet.weather.amended.back")):
            add(f"{k}.{short}", js(f, p), f"slides/data/{f}, {p}")
        add(f"{k}.fh", round(js(f, "metrics.flight_hours")), f"slides/data/{f}, metrics.flight_hours (rounded)")
        add(f"{k}.peak", js(f, "metrics.peak_airborne"), f"slides/data/{f}, metrics.peak_airborne")
        add(f"{k}.rejpc", f"{100 * js(f, 'metrics.claims_rejected') / js(f, 'metrics.claims_decided'):.0f}",
            f"slides/data/{f}, claims_rejected / claims_decided")

    add("p.autoland", conf("sweep.autoland_after_s"), "configs/defaults.yaml, sweep.autoland_after_s")
    add("p.voxx", conf("grid.voxel_size_m")[0], "configs/defaults.yaml, grid.voxel_size_m")
    add("spec.small", conf("scenario.airborne_target"), "configs/defaults.yaml, scenario.airborne_target")
    add("tbuf.val", rx(APPX, r"`lib\.t_buf=(\d+)` \(default"), "appendix-variations.md, tbuf.s1k")
    for key, lo in (("lay.spec", "45"), ("lay.high", "405")):
        add(key, rx(NYC, rf"\n\| ({lo} to \d+) \|").replace(" to ", "--"), "nyc.md, Height of the cruise layers")
    for sc, size in (("s_small", "ssmall"), ("s1k", "s1k"), ("s10k", "s10k")):
        add(f"km.{size}", rx("docs/spatialos/poc-spec-v0.1.md", rf"\| `{sc}` \| (\d+) × \d+ km"),
            f"poc-spec-v0.1.md, 9.4 Scenarios, {sc}")
    add("tries", rx(NYC, r"No free slot in (\d+) tries"), "nyc.md, Flights by how they ended")
    add("seeds", len(rx(REPORT, r"- Seeds: ([\d, ]+)").split(",")), "report.md, header")
    add("budgetruns", len(rx(REPORT, r"not reproducible bit for bit\): ([^.]*)\.").split(",")), "report.md, Kernel")
    own = re.findall(r"\n\| C\d+ \|[^|]*\| ([^|]*) \|", text("docs/spatialos/slides/concepts.md"))
    add("n.concepts", len(own), "slides/concepts.md, rows")
    add("n.intro", sum("Introduced" in x for x in own), "slides/concepts.md, rows")
    # ---- review round 1: runs/round1, collected by round1.py
    cases = json.loads(text("docs/spatialos/slides/data/round1.json"))
    for case, c in cases.items():
        rows, total, src = c["rows"], c["total"], f"slides/data/round1.json, {case}"
        k = "r." + case.replace("_", "")

        def mean(key: str) -> float:
            return sum(r[key] for r in rows) / len(rows)

        add(f"{k}.runs", c["runs"], src)
        add(f"{k}.fh", round(total["flight_hours"]), src)
        for short, key in (("loss", "intrusions"), ("bld", "collisions_static")):
            add(f"{k}.{short}", total[key], src)
            for name, v in zip(("rate", "lo", "hi"), (total[key], *c["poisson95"][key])):
                add(f"{k}.{short}{name}", f"{1000 * v / total['flight_hours']:.1f}", src)
        add(f"{k}.pair", total["collisions_pair"], src)
        add(f"{k}.objcoll", total["collisions_rogue"], src)
        for short, key in (("lost", "lost"), ("volnotif", "volume_notifications"), ("holds", "holds"), ("objects", "objects"),
                           ("withdr", "hold_cascades"), ("served", "flights_completed"), ("air", "mean_airborne"),
                           ("contcells", "offnominal_mean"), ("contmean", "contingent_mean")):
            if all(r.get(key) is not None for r in rows):
                add(f"{k}.{short}", round(mean(key)), src)
        if "contingent_other" in total:
            add(f"{k}.cont", round(mean("contingent_lost") + mean("contingent_other")), src)
            add(f"{k}.contother", round(mean("contingent_other")), src)
            if total["holds"]:
                add(f"{k}.afterhold", f"{100 * total['holds_after_hold'] / total['holds']:.0f}", src)
                add(f"{k}.aftervol", f"{100 * total['holds_after_volume'] / total['holds']:.0f}", src)
        add(f"{k}.servedpc", f"{100 * mean('flights_completed') / mean('flights_spawned'):.0f}", src)
        if mean("claims_decided"):
            add(f"{k}.rejpc", f"{100 * mean('claims_rejected') / mean('claims_decided'):.0f}", src)
        if case.startswith("time"):
            add(f"{k}.median", round(mean("tick_ms_median")), src)
            add(f"{k}.p99", round(mean("tick_ms_p99")), src)
            add(f"{k}.max", round(max(r["tick_ms_max"] for r in rows)), src)
            add(f"{k}.over", sum(r["tick_overruns"] for r in rows), src)
            add(f"{k}.req", round(mean("requests_per_step")), src)
            add(f"{k}.queuesteps", sum(r["steps_with_queue"] for r in rows), src)
            add(f"{k}.queuemax", max(r["queue_len_max"] for r in rows), src)
    add("b.steps", 3 * conf("scenario.measure_s"), "derived: 3 seeds x scenario.measure_s (configs/defaults.yaml)")
    first = [cases[c]["total"]["collisions_pair"] for c in ("D_none", "D_hovers", "D_rogue")]
    worst = max(cases["D_lands"]["rows"], key=lambda r: r["collisions_pair"])
    if sum(first) or worst["collisions_pair"] != cases["D_lands"]["total"]["collisions_pair"]:
        raise SystemExit("round1.json: collisions between drones are no longer in one run of D_lands only")
    add("b.pairloss", worst["intrusions"], "slides/data/round1.json, D_lands: losses in the run with collisions")
    add("b.hovermax", max(r["intrusions"] for r in cases["D_hovers"]["rows"]),
        "slides/data/round1.json, D_hovers: most losses in one run")
    known = [r for r in cases["D_lands"]["rows"] if r["collisions_static_lost"] is not None]
    if any(r["collisions_static_lost"] != r["collisions_static"] for r in known):
        raise SystemExit("round1.json: a drone with a link collided with a building")
    add("b.bldknown", len(known), "slides/data/round1.json, D_lands: runs that record the drone")
    add("b.over1", round(3 * num(N["D.s10k.over"][0])), "derived: 3 seeds x tick overruns of D at s10k (report.md)")
    m, l = cases["time_M"]["rows"], cases["time_L"]["rows"]
    for key, col in (("b.growair", "mean_airborne"), ("b.growreq", "requests_per_step"), ("b.growtime", "tick_ms_median")):
        add(key, f"{sum(r[col] for r in l) / sum(r[col] for r in m):.1f}", "derived: time_L over time_M (slides/data/round1.json)")
    for s, sc, target in (("S", "ssmall", "spec.small"), ("M", "s1k", "spec.target"), ("L", "s10k", "spec.target10")):
        add(f"b.dens{s}", round(num(N[target][0]) / num(N[f"km.{sc}"][0]) ** 2, 1), "derived: target number / area (configs/)")
    add("b.areaL", num(N["km.s10k"][0]) ** 2, "derived: area of scenario L (poc-spec-v0.1.md)")
    more = [100 * (num(N[f"eqB.{sc}.airborne"][0]) / num(N[f"D.{sc}.air"][0]) - 1) for sc in ("s1k", "s10k")]
    add("b.morelo", round(min(more)), "derived: airborne B over D at similar traffic (appendix-variations.md)")
    add("b.morehi", round(max(more)) , "derived: airborne C or B over D at similar traffic (appendix-variations.md)")
    lost = [cases[c]["total"] for c in ("D_hovers", "D_lands")]
    add("b.lossll", sum(t["intrusions"] for t in lost), "derived: D_hovers + D_lands (slides/data/round1.json)")
    add("b.fhll", round(sum(t["flight_hours"] for t in lost)), "derived: D_hovers + D_lands (slides/data/round1.json)")
    add("b.lossruns", sum(r["intrusions"] > 0 for r in cases["D_hovers"]["rows"]), "slides/data/round1.json, D_hovers")
    add("b.lossrunsl", sum(r["intrusions"] > 0 for r in cases["D_lands"]["rows"]), "slides/data/round1.json, D_lands")
    searches = text("docs/spatialos/slides/concepts.md").split("## Searches behind", 1)[1].split("Not opened", 1)[0]
    queries = [len(cells(ln)[1].split("·")) for ln in searches.split("\n") if re.match(r"\| C\d", ln)]
    add("n.queries", sum(queries), "slides/concepts.md, searches")
    for label, count in zip(("ops", "times", "takeoff", "hold"), queries):
        add(f"n.q{label}", count, "slides/concepts.md, searches")
    # traced in the event log of runs/round1/D_lands_18 (not in git), WORKLOG.md
    add("b.pairsteps", rx(LOG, r"for the last (\d+) time steps of the run"), "WORKLOG.md, issue on seed 18")
    for key, sc in (("b.servlo", "s10k"), ("b.servhi", "ssmall")):
        add(key, f"{100 * num(N[f'D.{sc}.done'][0]) / num(N[f'D.{sc}.spawned'][0]):.0f}",
            f"derived: flights completed / spawned, D {sc} (report.md)")
    for key, sc in (("b.rejlo", "ssmall"), ("b.rejhi", "s10k")):
        add(key, f"{num(N[f'D.{sc}.rej'][0]):.0f}", f"report.md, Results, D {sc}, Rejected ratio")
    # ---- numbers of the related paper (not ours)
    for key, v, where in (("sci.n", "one million", "abstract"), ("sci.t", "525.4", "Experiment 1"),
                          ("sci.t1k", "0.124", "Experiment 1"), ("sci.box", "3 to 12", "Experiment 7")):
        add(key, v, f"Kamm et al. 2026, arXiv:2610.41548, {where}")
    # ---- numbers of other sources (not ours), read in the documents
    for key, v, where in (("lit.paris", "87,260", "Doole et al. 2018, Table 8, 2035, realistic scenario"),
                          ("lit.mdp", "2,000 to 3,000", "Bertram et al. 2021, abstract"),
                          ("lit.mdpmax", "3,000", "Bertram et al. 2021, abstract"),
                          ("lit.prcont", "30", "Pradeep et al. 2026, Table 1"),
                          ("lit.prflights", "100", "Pradeep et al. 2026, section 3.1"),
                          ("lit.kuo", "6", "Kuo et al. 2024, Table 1"),
                          ("lit.munoz", "10", "Munoz-Gamarra et al. 2026, abstract"),
                          ("lit.sachlaunch", "1,000", "Sacharny et al. 2022, section VI"),
                          ("lit.chen", "4", "Chen et al. 2019, section V"),
                          ("lit.evans", "1 h 45 min", "Evans et al. 2020, conclusion"),
                          ("lit.evansrate", "250", "Evans et al. 2020, results"),
                          ("lit.liuhi", "60", "Liu et al. 2024, section 4.4, launch window 10 min"),
                          ("lit.liuwin", "10", "Liu et al. 2024, section 4.4"),
                          ("lit.liulo", "20", "Liu et al. 2024, section 4.4, launch window 10 min"),
                          ("lit.fcfs", "41.5", "Liu et al. 2025, section I"),
                          ("lit.batch", "49.8", "Liu et al. 2025, section I"),
                          ("lit.zaheddone", "91", "Zahed and Rastgoftar 2026, section III-B"),
                          ("lit.daiheight", "40", "Dai et al. 2021, block size"),
                          ("lit.dai", "300", "Dai et al. 2021, section 4"),
                          ("lit.daisec", "2,247", "Dai et al. 2021, section 4.3 (2246.63 s, rounded)"),
                          ("lit.zahedacc", "96.6", "Zahed and Rastgoftar 2026, section III-B"),
                          ("lit.sippsec", "0.97", "Phillips and Likhachev 2011, Table I, indoor"),
                          ("lit.lanes", "6", "Dresner and Stone 2008, section 5.3"),
                          ("lit.zahed", "100", "Zahed and Rastgoftar 2026, section III-B"),
                          ("lit.hsieh", "10", "Hsieh et al. 2020, Table I"),
                          ("lit.silver", "100", "Silver 2005, results"),
                          ("lit.sipp", "200", "Phillips and Likhachev 2011, experiments"),
                          ("lit.ma", "150", "Ma et al. 2017, Table 3, largest solved")):
        add(key, v, where)

    # ---- parameters
    for key, p in (("p.tick", "time.tick_s"), ("p.vmax", "vehicle.v_max"), ("p.dh", "separation.d_h_m"),
                   ("p.dv", "separation.d_v_m"), ("p.coll", "separation.collision_m"), ("p.link", "kernel.link_timeout"),
                   ("p.grace", "kernel.conform_grace"), ("p.clear", "kernel.clear_ticks"),
                   ("p.unc", "kernel.uncovered_timeout"), ("p.reap", "kernel.reap_ttl"), ("p.gate", "kernel.assoc_gate_m"),
                   ("p.holdttl", "kernel.hold_ttl"), ("p.holdrel", "kernel.hold_release_after"),
                   ("p.r0", "kernel.contingency_r0_m"), ("p.rmax", "kernel.contingency_r_max_m"),
                   ("p.chor", "kernel.contingency_horizon"), ("p.cpt", "kernel.claims_per_tick"),
                   ("p.budget", "kernel.claim_budget_s"), ("p.maxconf", "kernel.max_conflicts_reported"),
                   ("p.commit", "kernel.committed_max_hspeed"), ("p.prio", "kernel.priority"),
                   ("p.predr", "modules.predict_cv.radius_m"), ("p.predh", "modules.predict_cv.horizon"),
                   ("p.speed", "lib.cruise_speed"), ("p.col", "lib.column_speed"), ("p.rbuf", "lib.r_buf_m"),
                   ("p.tbuf", "lib.t_buf"), ("p.look", "actor.reactive_lookahead_s"),
                   ("p.rrange", "actor.reactive_range_m"), ("p.wind", "world.wind_sigma"),
                   ("p.pdet", "world.radar.p_detect"), ("p.psig", "world.radar.pos_sigma_m"),
                   ("p.range", "world.radar.range_m"), ("p.spacing", "world.radar.spacing_m"),
                   ("p.warm", "scenario.warmup_s"), ("p.meas", "scenario.measure_s"), ("p.acc", "vehicle.accel_max"),
                   ("p.lostrate", "sweep.fault_rates.lost_link"), ("p.driftrate", "sweep.fault_rates.drift"),
                   ("p.roguerate", "sweep.fault_rates.rogue"), ("p.driftbias", "faults.drift.bias_mps"),
                   ("p.wsmall", "fleet.classes.small.max_wind_mps"), ("p.wbig", "fleet.classes.big.max_wind_mps"),
                   ("p.bays", "fleet.substations.bays")):
        add(key, conf(p), f"configs/defaults.yaml, {p}")
    vx = conf("grid.voxel_size_m")
    add("p.voxel", " x ".join(fmt(v) for v in vx).replace(" x ", "$\\times$"), "configs/defaults.yaml, grid.voxel_size_m")
    for key, name in (("l.actors", "NR_ACTORS"), ("l.claims", "NR_CLAIMS"), ("l.vols", "MAX_VOLUMES_PER_CLAIM"),
                      ("l.hor", "MAX_HORIZON"), ("l.open", "NR_OPEN"), ("l.ivals", "NR_INTERVALS"),
                      ("l.names", "NR_NAMES")):
        add(key, float(rx(LIMITS, rf"\n{name} = ([\d_]+)").replace("_", "")), f"spatialos/kernel/limits.py, {name}")
    calls = re.findall(r"\bSYS_[A-Z_]+ *= *(\d+)", text("spatialos/kernel/calls.py"))
    n_calls = max(map(int, calls)) if calls else int(rx("spatialos/kernel/calls.py", r"NR_CALLS = (\d+)"))
    add("k.calls", n_calls, "spatialos/kernel/calls.py, highest call number")
    add("k.signals", float(rx("spatialos/kernel/signals.py", r"NSIG = (\d+)")), "spatialos/kernel/signals.py, NSIG")

    # ---- derived
    fh = 3 * sum(num(N[f"D.{s}.fh"][0]) for s in ("ssmall", "s1k", "s10k"))
    add("d.fhsyn", round(fh), "derived: 3 seeds x flight-hours of D at s_small, s1k, s10k (report.md)")
    fh10 = 3 * num(N["D.s10k.fh"][0])
    add("d.fh10", round(fh10), "derived: 3 seeds x flight-hours of D at s10k (report.md)")
    add("d.bound", f"{3000 / fh10:.1f}", "derived: rule of three, 3 / (3 seeds x 365.9 fh) x 1,000 (report.md)")
    add("d.loss1k", f"{100 * (1 - num(N['D.s1k.perh'][0]) / num(N['B.s1k.perh'][0])):.0f}",
        "derived: 1 - completed/h of D over B, s1k (report.md)")
    add("d.loss10k", f"{100 * (1 - num(N['D.s10k.perh'][0]) / num(N['B.s10k.perh'][0])):.0f}",
        "derived: 1 - completed/h of D over B, s10k (report.md)")
    add("d.amended", sum(num(N[f"wind.{k}"][0]) for k in ("layer", "around", "divert", "back")),
        "derived: sum of fleet.weather.amended (slides/data/film_wind_metrics.json)")
    for w in ("wind", "windblind"):
        add(f"d.{w}coll", num(N[f"{w}.cp"][0]) + num(N[f"{w}.cs"][0]),
            f"derived: collisions_pair + collisions_static (slides/data/film_{'wind' if w == 'wind' else 'wind_blind'}_metrics.json)")
    add("d.capt", (num(N["p.rmax"][0]) - num(N["p.r0"][0])) / num(N["p.vmax"][0]),
        "derived: (r_max - r0) / v_max (configs/defaults.yaml)")
    r, dh, dv = (num(N[f"p.{k}"][0]) for k in ("rbuf", "dh", "dv"))
    add("d.sep", 2 * r, "derived: 2 x r_buf_m (configs/defaults.yaml)")
    add("d.los", f"{(dh ** 2 + dv ** 2) ** 0.5:.1f}", "derived: sqrt(d_h_m^2 + d_v_m^2) (configs/defaults.yaml)")
    add("d.err", f"{2 * r - (dh ** 2 + dv ** 2) ** 0.5:.1f}",
        "derived: 2 r_buf_m - sqrt(d_h_m^2 + d_v_m^2) (configs/defaults.yaml)")
    legs = [num(N[f"delivery.{k}"][0]) for k in ("first", "offered", "waited")]
    add("d.offpc", f"{100 * legs[1] / sum(legs):.0f}", "derived: legs.offered / all legs (slides/data/film_delivery_metrics.json)")
    add("d.lostfrac", f"{100 * (1 - num(N['lost.D.s1k.done'][0]) / num(N['D.s1k.done'][0])):.0f}",
        "derived: 1 - flights completed with lost links over fault-free, D s1k (report.md)")
    add("d.holdpc", f"{100 * num(N['hold.found'][0]) / num(N['hold.all'][0]):.0f}",
        "derived: 312 / 5,074 holds (WORKLOG.md, issue 23)")


def tex(s: str) -> str:
    return (s.replace("%", r"\%").replace("_", r"\_").replace("–", "--").replace("^", r"\textasciicircum{}").replace("µ", r"$\mu$"))


# Digits that are not results: citations, dates, standards, names, step numbers, layout.
PLAIN = re.compile(r"""
    \\(?:\w*cite\w*|label|ref|N|includegraphics|input|vspace\*?|hspace\*?|resizebox|scalebox|parbox|raisebox|begin|fig|figw|
        definecolor|setbeamer\w+|setlength|addtolength|usepackage|documentclass|usetikzlibrary|fontsize|column|url|href|
        code|file|setcounter|rule|geometry|newcommand|renewcommand|tag|minipage|draw|node|path|coordinate)\b
        (?:\s*\*)?(?:\[[^\]]*\])*(?:\{[^{}]*\})*(?:\[[^\]]*\])*(?:\{[^{}]*\})*
  | \\\\\[[^\]]*\]
""", re.X)
ALLOWED = re.compile(r"""\\begin\{tabular\}.*?\\toprule|\\(?:field|arraystretch\}\{[\d.]+)|27\ and\ 28\ December|(?:21|27|28)\ December|(?:[trv]|\\rho)_\{?[01]|
    1,000\ (?:flight-)?hours|\d,000\ \(95|km\$\^2|95\\,\\%\ (?:bound|Poisson|interval)|95\\,\\%,\ one|99\ of\ 100|99th\ percentile|\\multicolumn\{\d\}|/\ ?2\ ?\+|2r|\^2|F3548(?:-21)?|2021/66\d|Linux\ 0\.01|Doc\ \d+|DO-\d+|SHA|C\d+|K\d+[a-d]?|D\d|Q\d|s\\_small|s1k|s10k|
    \b4D\b|\b3D\b|\bRTX\ \d+|\bPart\ \d+|\b(?:19|20)\d\d\b|USD|iz\ \d+|\bM\d|\bL\d+|\b[0-9]\.[0-9]?\ (?=\\)""", re.X)


def check() -> None:
    used, bad = set(), []
    for name in TEXS:
        p = HERE / name
        if not p.exists():
            continue
        src = p.read_text()
        src = src.split("%%BODY", 1)[-1]
        used |= set(re.findall(r"\\N\{([^}]*)\}", src))
        for i, ln in enumerate(src.split("\n"), 1):
            ln = re.sub(r"(?<!\\)%.*", "", ln)
            if "%plain" in src.split("\n")[i - 1]:
                continue
            rest = ALLOWED.sub("", PLAIN.sub("", re.sub(r"\\begin\{(tabular|longtable)\}.*", "", ln)))
            if re.search(r"\d", rest):
                bad.append(f"{name} body line {i}: {rest.strip()[:150]}")
    unknown = used - N.keys()
    if unknown:
        sys.exit(f"unknown keys: {sorted(unknown)}")
    groups: dict[str, list[str]] = {}
    for k in sorted(used, key=lambda k: (N[k][1].startswith("derived"), N[k][1], k)):
        v = N[k][0]
        name = k.split(".")[-1]
        groups.setdefault(N[k][1], []).append(f"{name}~=~{v if '$' in v else tex(v)}")
    rows = [f"{tex(src)} & {', '.join(vs[i:i + 8])} \\\\" for src, vs in groups.items() for i in range(0, len(vs), 8)]
    head = "\\begin{tabular}{@{}L{92mm}L{48mm}@{}}\\toprule\n"
    (HERE / "numbers-frames.tex").write_text("\n\\framebreak\n".join(
        head + "\n".join(rows[i:i + 18]) + "\n\\bottomrule\\end{tabular}" for i in range(0, len(rows), 18)) + "\n")
    nd = sum(len(re.findall(r"\\N\{", (HERE / t).read_text())) for t in TEXS[:-1])
    files = {re.sub(r"^derived: .*\((.*?)\)$", r"\1", N[k][1]).split(",")[0] for k in used}
    print(f"{len(used)} different numbers used; {nd} uses in the deck; {len(files)} source files: {sorted(files)}")
    print(f"numbers without a source: {len(bad)}")
    for b in bad:
        print("  ", b)


if __name__ == "__main__":
    build()
    (HERE / "numbers.tex").write_text(
        "% written by numbers.py\n" + "\n".join(
            f"\\expandafter\\def\\csname num@{k}\\endcsname{{{v if '$' in v else tex(v)}}}" for k, (v, _) in N.items()) + "\n")
    check()
