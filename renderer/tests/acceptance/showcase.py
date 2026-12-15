#!/usr/bin/env python3
"""Showcase: W 120th St & Amsterdam Ave through the Valdrada Python API, drawn by the Omniverse Kit renderer.

One command does the whole thing:

  * waits for a free Kit slot and starts the headless Kit renderer in the container `showcase`
    (`valdrada-omniverse:4.5.0`, `--network host`, full `out/usd/scene.usda`, the vehicle **and** walker pools on, no
    `--renderer-ground-labels`, so the core fills the ground classes);
  * starts the real core on port 2012 exactly as `check_m1.py` does
    (`python core/serve.py --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0 --pedestrians photoreal`);
  * waits for `render.hello`, then runs `showcase_client.py` — an ordinary API user script that imports only
    `spatialtwin` and numpy — as a subprocess, streaming its log;
  * builds `out/showcase/index.html` from the script's `manifest.json` and view JSONs, then stops the container and the
    core.

`showcase_client.py` is the user-script half (connect, spawn the rgb/semantic/depth cameras, six views, PNGs, JSON).
Keeping it a real, separately runnable file is the point of the page: nothing in it is Omniverse-specific, and the page
prints it verbatim.

    cd /tmp    # uv fails on the broken /media/ubuntu_data/.venv ancestor symlink from inside the repo
    ~/.local/bin/uv run --no-config --no-project --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/renderer/tests/acceptance/showcase.py

Outputs: out/showcase/{rgb,sem,overlay,depth}_N.png, view_N.json, manifest.json, index.html, core.log, renderer.log,
client.log. Serve the page with `python3 -m http.server 5240 --directory out/showcase`.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "PythonAPI"))
sys.path.insert(0, str(HERE.parents[1]))                 # renderer: import valdrada_omni

import spatialtwin  # noqa: E402
import check_m1 as m1  # noqa: E402  (the docker/core/renderer plumbers, not a second copy)


# ---------------------------------------------------------------- HTML
CSS = """
:root{--bg:#0d1117;--panel:#161b22;--line:#30363d;--fg:#e6edf3;--dim:#9aa7b4;--acc:#4cc2ff;--ok:#3fb950;--bad:#f85149}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,
Helvetica,Arial,sans-serif}
main{max-width:1240px;margin:0 auto;padding:28px 20px 72px}
h1{font-size:29px;line-height:1.2;margin:0 0 10px}
h2{font-size:21px;margin:44px 0 10px;border-top:1px solid var(--line);padding-top:22px}
h3{font-size:17px;margin:0 0 4px}
a{color:var(--acc)}
.lede{color:var(--dim);max-width:900px;margin:0 0 14px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 10px}
.chip{background:var(--panel);border:1px solid var(--line);border-radius:999px;padding:2px 10px;font-size:12px;
color:var(--dim);white-space:nowrap}
.chip b{color:var(--fg);font-weight:600}
.script{background:#010409;border:1px solid var(--line);border-radius:8px;padding:16px;overflow:auto;max-height:560px;
font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:#d6e2ea}
article{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px;margin:18px 0}
.compare{position:relative;width:100%;aspect-ratio:16/9;background:#000;border-radius:6px;overflow:hidden;
border:1px solid var(--line)}
.compare img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block}
.compare .top{position:absolute;inset:0;clip-path:inset(0 50% 0 0);pointer-events:none}
.compare .divider{position:absolute;top:0;bottom:0;left:50%;width:2px;margin-left:-1px;background:#fff;opacity:.85;
pointer-events:none}
.compare input{position:absolute;left:18%;right:18%;bottom:10px;width:64%;z-index:3;accent-color:var(--acc)}
.compare .lab{position:absolute;top:8px;font-size:11px;padding:2px 7px;border-radius:4px;background:rgba(0,0,0,.65);
color:#fff;z-index:2}
.compare .lab.l{left:8px}.compare .lab.r{right:8px}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:12px}
@media(max-width:1000px){.grid{grid-template-columns:repeat(2,1fr)}}
@media(max-width:620px){.grid{grid-template-columns:1fr}}
figure{margin:0}
figure img{width:100%;display:block;border-radius:6px;border:1px solid var(--line);background:#000}
figcaption{font-size:12px;color:var(--dim);margin-top:4px}
.hint{font-size:12px;color:var(--dim);margin:6px 0 0}
.hist{margin-top:10px}
.hrow{display:grid;grid-template-columns:14px 130px 1fr 62px;gap:8px;align-items:center;font-size:12px;
margin:3px 0}
.sw{width:12px;height:12px;border-radius:2px;border:1px solid #0006}
.nm{color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bar{background:#0b1017;border:1px solid var(--line);border-radius:3px;height:12px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--acc);opacity:.75}
.pc{text-align:right;font-variant-numeric:tabular-nums;color:var(--fg)}
.chk{font-size:12px;padding:2px 8px;border-radius:999px;border:1px solid var(--line)}
.chk.ok{color:var(--ok);border-color:#23863666}
.chk.bad{color:var(--bad);border-color:#f8514966}
table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line)}
th{color:var(--dim);font-weight:600}
td.num{text-align:right;font-variant-numeric:tabular-nums}
.legend{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:6px}
.lg{display:flex;gap:8px;align-items:center;font-size:13px;background:var(--panel);border:1px solid var(--line);
border-radius:6px;padding:4px 8px}
.lg code{color:var(--dim);font-size:11px;margin-left:auto}
.note{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--acc);border-radius:6px;
padding:12px 16px;margin:12px 0;color:var(--dim);font-size:14px}
.note b{color:var(--fg)}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
pre.cmd{background:#010409;border:1px solid var(--line);border-radius:6px;padding:10px 12px;overflow:auto;
font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:#9fe0ff}
footer{margin-top:44px;color:var(--dim);font-size:12px;border-top:1px solid var(--line);padding-top:16px}
"""

JS = """
document.querySelectorAll('.compare').forEach(function (c) {
  var s = c.querySelector('input'), top = c.querySelector('.top'), div = c.querySelector('.divider');
  function upd() {
    var v = Number(s.value);
    top.style.clipPath = 'inset(0 ' + (100 - v) + '% 0 0)';
    div.style.left = v + '%';
  }
  s.addEventListener('input', upd);
  upd();
});
"""


def _esc(value) -> str:
    return html.escape("" if value is None else str(value))


def _sim_release_lines(log_path: Path) -> list[str]:
    """The renderer-log lines that prove the recorded /Sim take was released (empty when the log is missing)."""
    try:
        text = log_path.read_text(errors="replace")
    except OSError:
        return []
    lines = []
    for line in text.splitlines():
        marker = "sim        : "
        if marker in line and ("released the recorded /Sim reference" in line
                               or "/Sim children" in line):
            lines.append(line.split(marker, 1)[1])
    return lines


def _num(value, digits: int = 1, suffix: str = "") -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):,.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return _esc(value)


def _chips(items) -> str:
    return '<div class="chips">' + "".join(
        f'<span class="chip">{label} <b>{value}</b></span>' for label, value in items) + "</div>"


def _histogram(rows, limit: int = 10) -> str:
    if not rows:
        return '<p class="hint">no classes in this frame</p>'
    out = ['<div class="hist">']
    shown = rows[:limit]
    for row in shown:
        colour = "#%02x%02x%02x" % tuple(row["rgb"][:3])
        out.append(
            f'<div class="hrow"><span class="sw" style="background:{colour}"></span>'
            f'<span class="nm">{_esc(row["name"])} <code>#{row["id"]}</code></span>'
            f'<span class="bar"><i style="width:{min(100.0, row["percent"]):.2f}%"></i></span>'
            f'<span class="pc">{row["percent"]:.2f}%</span></div>')
    if len(rows) > limit:
        rest = sum(r["percent"] for r in rows[limit:])
        out.append(f'<div class="hrow"><span class="sw" style="background:#444"></span>'
                   f'<span class="nm">other ({len(rows) - limit} classes)</span><span class="bar">'
                   f'<i style="width:{min(100.0, rest):.2f}%"></i></span>'
                   f'<span class="pc">{rest:.2f}%</span></div>')
    out.append("</div>")
    return "".join(out)


def _view_html(v: dict) -> str:
    i = v["index"]
    cam = v["camera"]["requested"]
    loc, rot = cam["location"], cam["rotation"]
    stats, depth = v["image_stats"], v["depth"]
    timings = v["timings_ms"]
    checks = "".join(
        f'<span class="chk {"ok" if ok else "bad"}">{"✔" if ok else "✘"} {_esc(k.replace("_", " "))}</span>'
        for k, ok in v["checks"].items())
    chips = [
        ("frame", v["frame"]), ("fov", _num(v["image"]["fov"], 0, "°")),
        ("camera", f'({loc["x"]:.1f}, {loc["y"]:.1f}, {loc["z"]:.1f})'),
        ("yaw", _num(rot["yaw"], 1, "°")), ("pitch", _num(rot["pitch"], 1, "°")),
        ("capture tick", _num(timings["capture_tick"], 0, " ms")),
        ("view wall", _num(timings["view_wall"], 0, " ms")),
    ]
    taxi = v.get("taxi")
    if taxi:
        chips += [("taxi id", taxi["id"]), ("speed", _num(taxi["speed_mps"], 1, " m/s")),
                  ("taxi → camera", _num(taxi["distance_m"], 1, " m")),
                  ("taxi pixel", _esc(taxi.get("sem_class_name") or "not projected"))]
    settle = ", ".join(_num(x, 0, " ms") for x in timings.get("settle") or [])
    between = timings.get("between") or []
    timing_rows = [
        ("pose set", _num(timings.get("set_pose"), 1, " ms")),
        ("settle tick(s)", settle or "—"),
        ("capture tick", _num(timings.get("capture_tick"), 1, " ms")),
        ("between-view ticks", f"{v['ticks']['between']} × {_num(statistics_mean(between), 0, ' ms')}"
         if v["ticks"]["between"] else "—"),
        ("view wall", _num(timings.get("view_wall"), 0, " ms")),
    ]
    if timings.get("taxi_pre_roll"):
        pre = timings["taxi_pre_roll"]
        timing_rows.append((f"taxi pre-roll ({len(pre)} ticks)",
                            f"p50 {_num(statistics_p50(pre), 0, ' ms')}"))
    depth_note = (f"{_num(depth['min_m'], 1, ' m')} … {_num(depth['max_m'], 1, ' m')} "
                  f"(display clip {_num(depth['display_lo_m'], 1, ' m')} … {_num(depth['display_hi_m'], 1, ' m')})")
    tick_timing = v.get("tick_timing") or {}
    group = (tick_timing.get("sensors") or [{}])[0] or {}
    renderer_timing = group.get("renderer") or {}
    if renderer_timing:
        timing_rows.append(("Kit capture step", _num(renderer_timing.get("step_ms"), 0, " ms")
                            + f" (subframes {_esc(renderer_timing.get('subframes'))})"))
        timing_rows.append(("core ground fill", _num(renderer_timing.get("ground_ms"), 0, " ms")
                            + f" on {_num(renderer_timing.get('ground_px'), 0)} px"))
    return f"""
<article id="view{i}">
  <h3>{i} · {_esc(v["name"])}</h3>
  <p class="hint">{_esc(v["description"])}</p>
  {_chips(chips)}
  <div class="compare">
    <img src="rgb_{i}.png" alt="rgb view {i}">
    <div class="top"><img src="sem_{i}.png" alt="semantic view {i}"></div>
    <div class="divider"></div>
    <span class="lab l">semantic</span><span class="lab r">rgb</span>
    <input type="range" min="0" max="100" value="50" aria-label="compare rgb and semantic">
  </div>
  <p class="hint">drag to compare: left of the line is the semantic plane, right is rgb.</p>
  <div class="grid">
    <figure><img src="rgb_{i}.png" alt="rgb {i}"><figcaption>rgb — Replicator rgba8</figcaption></figure>
    <figure><img src="sem_{i}.png" alt="semantic {i}"><figcaption>semantic — class colours</figcaption></figure>
    <figure><img src="overlay_{i}.png" alt="overlay {i}"><figcaption>overlay — 50 % rgb + semantic</figcaption></figure>
    <figure><img src="depth_{i}.png" alt="depth {i}"><figcaption>depth — white near … black far/sky</figcaption></figure>
  </div>
  <div class="chips" style="margin-top:10px">{checks}</div>
  <table>
    <tr><th>camera pose honoured</th><td>Δ {_num(v["camera"]["location_error_m"], 3, " m")},
      Δyaw {_num(v["camera"]["yaw_error_deg"], 2, "°")}</td></tr>
    <tr><th>ground under pose</th><td>{_esc(v.get("ground_under_pose"))}</td></tr>
    <tr><th>rgb mean / p99</th><td>{_num(stats["rgb_mean"], 1)} / {_num(stats["rgb_p99"], 0)} (0–255)</td></tr>
    <tr><th>depth</th><td>{depth_note}; finite {_num(depth["finite_pct"], 1, " %")}</td></tr>
    <tr><th>unlabelled</th><td>{_num(stats["semantic_unlabeled_pct"], 2, " %")} of pixels (class 0)</td></tr>
    <tr><th>vehicle classes</th><td>{_num(stats["vehicle_pct"], 2, " %")} of pixels</td></tr>
    <tr><th>pedestrian</th><td>{_num(stats["pedestrian_pct"], 2, " %")} of pixels</td></tr>
    {''.join(f"<tr><th>{_esc(k)}</th><td>{_esc(val)}</td></tr>" for k, val in timing_rows)}
  </table>
  {_histogram(v["histogram"])}
</article>"""


def statistics_p50(values):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def statistics_mean(values):
    return (sum(values) / len(values)) if values else None


def build_html(manifest: dict, script_text: str) -> str:
    views = manifest["views"]
    run = manifest.get("run") or {}
    renderer = (manifest.get("renderer") or [{}])[0]
    totals = manifest["totals"]

    summary_rows = "".join(
        f'<tr><td><a href="#view{v["index"]}">{v["index"]}</a></td><td>{_esc(v["name"])}</td>'
        f'<td class="num">{v["frame"]}</td>'
        f'<td class="num">{_num(v["timings_ms"]["capture_tick"], 0)}</td>'
        f'<td class="num">{_num(v["image_stats"]["rgb_mean"], 1)}</td>'
        f'<td class="num">{_num(v["image_stats"]["pedestrian_pct"], 2)}</td>'
        f'<td class="num">{_num(v["image_stats"]["vehicle_pct"], 2)}</td>'
        f'<td class="num">{_num(v["image_stats"]["semantic_unlabeled_pct"], 1)}</td>'
        f'<td>{"✔" if all(v["checks"].values()) else "✘"}</td></tr>'
        for v in views)

    def _legend_row(c: dict) -> str:
        colour = "#%02x%02x%02x" % tuple(c["rgb"][:3])
        return (f'<div class="lg"><span class="sw" style="background:{colour}"></span>'
                f'{_esc(c["name"])}<code>#{c["id"]}</code></div>')

    legend = "".join(_legend_row(c) for c in manifest["classes"])

    renderer_chips = _chips([
        ("renderer", renderer.get("renderer", "omniverse")),
        ("tier", renderer.get("tier", "—")),
        ("outputs", ", ".join(renderer.get("outputs") or [])),
        ("max size", "×".join(str(x) for x in (renderer.get("max_size") or [])) or "—"),
        ("ambient", f'{manifest["ambient"].get("vehicles")} vehicles / {manifest["ambient"].get("walkers")} walkers'),
        ("viewport", f'{manifest["image"]["width"]}×{manifest["image"]["height"]}, fov '
                     f'{_num(manifest["image"]["fov"], 0, "°")}'),
        ("clock", f'{manifest["settings"]["fixed_delta_seconds"]:.2f} s synchronous'),
        ("ticks", totals["ticks"]),
        ("tick p50 / p95", f'{_num(totals["tick_p50_ms"], 0)} / {_num(totals["tick_p95_ms"], 0)} ms'),
    ])

    core_cmd = " ".join(run.get("core_cmd") or [])
    renderer_cmd = " ".join(run.get("renderer_cmd") or [])
    client_cmd = " ".join(run.get("client_cmd") or [])

    body = "\n".join([
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_esc(manifest['title'])}</title>",
        f"<style>{CSS}</style></head><body><main>",
        f"<h1>{_esc(manifest['title'])}</h1>",
        '<p class="lede">The same Valdrada Python API script runs here and on the three.js / Unreal backends. '
        'This page is one real synchronous run: the Node core simulates the junction, a headless Omniverse Kit '
        'process draws it, and the API script below — untouched by either — moves one rgb + semantic + depth camera '
        'group to six poses. Every image is a raw capture from that run.</p>',
        renderer_chips,
        '<h2>The exact API script used</h2>',
        '<p class="lede">This is <code>showcase_client.py</code>, printed verbatim. It imports <code>spatialtwin</code> '
        '(the CARLA-modelled client in <code>PythonAPI/</code>) and numpy; it has no Omniverse import, no container '
        'path, no renderer-specific call. <code>showcase.py</code> only starts the processes and wraps this script.</p>',
        f'<pre class="script">{html.escape(script_text)}</pre>',
        '<h2>Views</h2>',
        '<p class="lede">Each view has the four raw planes, a drag slider comparing rgb against the semantic plane, '
        'the class histogram of that frame and the measured timings. Between views the world ticks on, so traffic '
        'and walkers move.</p>',
        '<table><tr><th>#</th><th>view</th><th>frame</th><th>tick ms</th><th>rgb mean</th>'
        '<th>pedestrian %</th><th>vehicle %</th><th>unlabelled %</th><th>checks</th></tr>',
        summary_rows,
        "</table>",
        *[_view_html(v) for v in views],
        '<h2>Class legend</h2>',
        '<p class="lede">The 37-class table (<code>renderer/semantic_classes.json</code>); the semantic '
        'PNGs use exactly these colours. Magenta would mark a class id missing from the table and did not occur.</p>',
        f'<div class="legend">{legend}</div>',
        '<h2>What is Omniverse-specific</h2>',
        '<div class="note"><b>The script is not.</b> <code>showcase_client.py</code> is an ordinary API user script: '
        '<code>spatialtwin.Client</code>, <code>spawn_actor</code>, <code>sensor.listen</code>, <code>world.tick</code>, '
        '<code>save_to_disk</code>-style PNG writes. Swap the renderer and the same file runs.</div>',
        "<p>Behind the API call there are two processes:</p>",
        "<ul>",
        "<li><b>The core</b> (Node) owns the simulation: traffic, walkers, signals, map, clock, actor bodies and the "
        "whole Python API. It draws nothing.</li>",
        "<li><b>The renderer</b> is Omniverse Kit 4.5 with the <code>valdrada_omni</code> client. It speaks "
        "<code>valdrada.render/0</code>: the core sends per-tick <code>render.state</code>, the renderer answers "
        "<code>render.capture</code> with rgb / semantic / depth planes. Vehicles are drawn by the Fabric vehicle "
        "pool, walkers by the UsdSkel/Fabric walker pool with live joint arrays.</li>",
        "</ul>",
        f'<pre class="cmd">core     : {_esc(core_cmd)}</pre>',
        f'<pre class="cmd">renderer : {_esc(renderer_cmd)}</pre>',
        f'<pre class="cmd">client   : {_esc(client_cmd)}</pre>',
        "<ul>",
        "<li><b>rgb</b> is the Replicator <code>rgba8</code> capture through Kit's post chain; <b>semantic</b> is the "
        "semantic-segmentation pass mapped to the core's 37-class table; <b>depth</b> is "
        "<code>distance_to_image_plane</code> as float32 metres, so the depth PNG's white/black ramp is a view-axis "
        "distance, not Euclidean range.</li>",
        "<li><b>Ground classes:</b> the renderer runs <i>without</i> <code>--renderer-ground-labels</code>, so its "
        "hello says <code>ground_classes: core</code>. The core adds a depth plane to every semantic capture and "
        "fills each unlabelled ground pixel from the simulation's surface (road, sidewalk, plaza, …). That is why "
        "road/sidewalk classes appear even though the Kit meshes carry no ground labels.</li>",
        "<li><b>Recorded take released:</b> <code>out/usd/scene.usda</code> references the recorded core run "
        "<code>sim/sim.usda</code> under <code>/Sim</code> (recorded vehicles, pedestrians, signal spheres and the "
        "prototype library). In the live stage the session layer clears that reference before the pools create "
        "<code>/Sim/Vehicles</code> and <code>/Sim/Walkers</code>, so only the pool-drawn actors (and no recorded "
        "signal spheres) are in the frames. Renderer log:"
        + ("<ul>" + "".join(f"<li><code>{_esc(line)}</code></li>" for line in (run.get("sim_release") or []))
           + "</ul>" if run.get("sim_release") else " (not captured in this manifest).") + "</li>",
        "<li><b>One sensor group:</b> this run uses one rgb + semantic + depth group and moves it between views; the "
        "proposal (Annex A.3) notes that a second group in the same tick is not served at full rate.</li>",
        "<li><b>Not exercised here:</b> instance segmentation and bounding boxes (M2), path tracing, rain, and the "
        "CARLA surfaces the API does not cover (lidar, radar, Traffic Manager, …) — see proposal Annex A.3.</li>",
        "</ul>",
        '<details><summary class="hint">renderer hello (what the core was told)</summary>',
        f'<pre class="script">{html.escape(json.dumps(renderer, indent=2))}</pre></details>',
        "<footer>",
        f'Generated {_esc(manifest["generated_utc"])} by <code>renderer/tests/acceptance/showcase.py</code> '
        f'on this host; {len(views)} views, {totals["ticks"]} ticks, wall {_num(totals["wall_s"], 1, " s")}. '
        'Images are the renderer\'s output unmodified; the page is self-contained (no CDN, no external font).',
        "</footer>",
        "</main>",
        f"<script>{JS}</script>",
        "</body></html>",
    ])
    return body


# ---------------------------------------------------------------- orchestration
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2012)
    ap.add_argument("--container", default="showcase")
    ap.add_argument("--out", default=str(REPO / "out/showcase"))
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fov", type=float, default=70.0)
    ap.add_argument("--vehicles", type=int, default=60)
    ap.add_argument("--walkers", type=int, default=120)
    ap.add_argument("--warmup", type=int, default=4)
    ap.add_argument("--between", type=int, default=10)
    ap.add_argument("--taxi-ticks", type=int, default=40)
    ap.add_argument("--core-timeout", type=float, default=900.0)
    ap.add_argument("--renderer-timeout", type=float, default=3600.0)
    ap.add_argument("--load-timeout", type=float, default=300.0)
    ap.add_argument("--client-timeout", type=float, default=1800.0)
    ap.add_argument("--scene", default=None, help="stage path (default /workspace/valdrada/out/usd/scene.usda)")
    ap.add_argument("--build-only", action="store_true",
                    help="rebuild out/showcase/index.html from an existing manifest.json and logs; starts nothing")
    args = ap.parse_args(argv)

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    core_log = out / "core.log"
    renderer_log = out / "renderer.log"
    client_log = out / "client.log"
    script = HERE / "showcase_client.py"
    scene = args.scene or "/workspace/valdrada/out/usd/scene.usda"

    if args.build_only:
        manifest_path = out / "manifest.json"
        if not manifest_path.exists():
            m1.log(f"FATAL: no manifest at {manifest_path}; run the showcase first")
            return 2
        manifest = json.loads(manifest_path.read_text())
        manifest.setdefault("run", {})["sim_release"] = _sim_release_lines(renderer_log)
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        (out / "index.html").write_text(build_html(manifest, script.read_text()))
        m1.log(f"html       : {out / 'index.html'} ({len(manifest['views'])} views, rebuilt only)")
        return 0

    if shutil.which("docker") is None:
        m1.log("FATAL: docker not on PATH")
        return 2
    if not (REPO / "core/serve.py").is_file():
        m1.log(f"FATAL: {REPO}/core/serve.py not found")
        return 2
    if m1._port_open("127.0.0.1", args.port):
        m1.log(f"FATAL: something already listens on 127.0.0.1:{args.port}")
        return 2
    images = m1._docker("images", "--format", "{{.Repository}}:{{.Tag}}", check=False).splitlines()
    if m1.IMAGE not in images:
        m1.log(f"FATAL: docker image {m1.IMAGE} not found")
        return 2

    core = None
    api = None
    client_proc = None
    rc = 2
    renderer_args = ["--subframes", "2", "--aa", "off", "--dlss", "0"]   # no --renderer-ground-labels
    core_cmd: list[str] = []

    try:
        m1._wait_kit_slot(args.container)
        m1._start_renderer(args.container, args.port, renderer_log, scene, renderer_args=renderer_args)
        renderer_cmd = ["docker", "run", "-d", "--name", args.container, "--network", "host", "--runtime", "nvidia",
                        "--ipc", "host", "--shm-size", "8g",
                        "-e", "NVIDIA_DRIVER_CAPABILITIES=all", "-e", "OMNI_KIT_ACCEPT_EULA=YES",
                        "-e", "OMNI_KIT_ALLOW_ROOT=1",
                        "-v", f"{REPO}:/workspace/valdrada:ro",
                        "-v", "valdrada-omniverse_omni-cache:/opt/ov",
                        "--entrypoint", "/usr/local/bin/entrypoint.sh", m1.IMAGE,
                        "/opt/isaac/bin/python",
                        "/workspace/valdrada/renderer/valdrada_omni/kit_host.py",
                        "--host", "127.0.0.1", "--port", str(args.port), "--scene", scene] + renderer_args
        m1.log(f"renderer   : container {args.container}, scene {scene}, args {renderer_args}")

        core_cmd = [sys.executable, str(REPO / "core/serve.py"), "--port", str(args.port), "--host", "127.0.0.1",
                    "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0",
                    "--pedestrians", "photoreal"]
        env = os.environ.copy()
        env.pop("DISPLAY", None)
        env.pop("VALDADA_RENDERER_GROUND_LABELS", None)
        env.pop("VALDRADA_GROUND_CLASSES", None)
        logf = open(core_log, "w")
        m1.log("core       : " + " ".join(core_cmd))
        core = subprocess.Popen(core_cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)

        deadline = time.monotonic() + args.core_timeout
        while time.monotonic() < deadline:
            if core.poll() is not None:
                m1.log(f"FATAL: core exited (code {core.returncode}); log tail:\n{m1._tail(core_log)}")
                return 2
            try:
                api = spatialtwin.Client("127.0.0.1", args.port, timeout=3.0)
                api.set_timeout(900.0)
                api.get_world()
                break
            except (ConnectionError, TimeoutError, OSError, spatialtwin.SpatialTwinError):
                if api is not None:
                    api.close()
                    api = None
                time.sleep(1.0)
        if api is None:
            m1.log(f"FATAL: core never became ready; log tail:\n{m1._tail(core_log)}")
            return 2
        m1.log("core       : API ready")

        t_wait = time.monotonic()
        renderer_info = None
        last_print = 0.0
        while time.monotonic() - t_wait < args.renderer_timeout:
            status = m1._container_status(args.container)
            if status not in ("running", "created", "restarting"):
                m1.log(f"FATAL: renderer container is '{status}'; log tail:\n"
                       f"{m1._container_log_tail(args.container)}")
                return 2
            try:
                info = api.get_server_info()
                renderer_info = next((e for e in (info.get("renderer") or [])
                                      if e.get("renderer") == "omniverse"), None)
            except Exception:                          # noqa: BLE001 - the core can be busy
                pass
            if renderer_info is not None:
                break
            now = time.monotonic()
            if now - last_print >= 30.0:
                last_print = now
                m1.log(f"waiting    : renderer hello ({now - t_wait:.0f} s); container {status}; "
                       f"log: {m1._log_tail(renderer_log)}")
            time.sleep(2.0)
        if renderer_info is None:
            m1.log("FATAL: no renderer hello within the timeout")
            return 2
        m1.log(f"renderer   : {json.dumps(renderer_info)} (after {time.monotonic() - t_wait:.0f} s)")

        client_cmd = [sys.executable, str(script), "--host", "127.0.0.1", "--port", str(args.port),
                      "--out", str(out), "--width", str(args.width), "--height", str(args.height),
                      "--fov", str(args.fov), "--vehicles", str(args.vehicles), "--walkers", str(args.walkers),
                      "--warmup", str(args.warmup), "--between", str(args.between),
                      "--taxi-ticks", str(args.taxi_ticks), "--load-timeout", str(args.load_timeout)]
        m1.log("client     : " + " ".join(client_cmd))
        with open(client_log, "w") as logf:
            client_proc = subprocess.Popen(client_cmd, cwd=str(REPO), stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True, bufsize=1)

            def _kill_late() -> None:
                try:
                    client_proc.wait(timeout=args.client_timeout)
                except subprocess.TimeoutExpired:
                    if client_proc.poll() is None:
                        m1.log(f"FATAL: client exceeded {args.client_timeout:.0f} s; killing")
                        client_proc.kill()

            threading.Thread(target=_kill_late, name="showcase-client-timeout", daemon=True).start()
            assert client_proc.stdout is not None
            for line in client_proc.stdout:
                logf.write(line)
                logf.flush()
                print(line.rstrip(), flush=True)
            rc = client_proc.wait()
        m1.log(f"client     : exit {rc}")

        manifest_path = out / "manifest.json"
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text())
            manifest["run"] = {"core_cmd": core_cmd, "renderer_cmd": renderer_cmd,
                               "client_cmd": client_cmd, "container": args.container,
                               "image": m1.IMAGE, "scene": scene,
                               "renderer_args": renderer_args,
                               "sim_release": _sim_release_lines(renderer_log)}
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
            (out / "index.html").write_text(build_html(manifest, script.read_text()))
            m1.log(f"html       : {out / 'index.html'} ({len(manifest['views'])} views)")
            print()
            for v in manifest["views"]:
                bad = [k for k, ok in v["checks"].items() if not ok]
                print(f"  view {v['index']}  {v['name']:<34s} frame {v['frame']:>4d} "
                      f"{v['timings_ms']['capture_tick']:>6.0f} ms  rgb {v['image_stats']['rgb_mean']:>5.1f}  "
                      f"ped {v['image_stats']['pedestrian_pct']:>5.2f}%  "
                      f"veh {v['image_stats']['vehicle_pct']:>5.2f}%  unlab "
                      f"{v['image_stats']['semantic_unlabeled_pct']:>5.1f}%"
                      + (f"  WARN {bad}" if bad else ""))
            print(f"\n  ticks {manifest['totals']['ticks']}, p50 {manifest['totals']['tick_p50_ms']:.0f} ms, "
                  f"p95 {manifest['totals']['tick_p95_ms']:.0f} ms, wall "
                  f"{manifest['totals']['wall_s']:.1f} s")
        else:
            m1.log(f"FATAL: no manifest at {manifest_path}; client log tail:\n{m1._tail(client_log)}")
            rc = rc or 2
        return 0 if rc == 0 else 1
    finally:
        tail = m1._container_log_tail(args.container) if "args" in locals() else ""
        if client_proc is not None and client_proc.poll() is None:
            client_proc.kill()
        if api is not None:
            try:
                api.close()
            except Exception:                          # noqa: BLE001
                pass
        m1._docker("stop", "-t", "60", args.container, check=False)
        m1._docker("rm", "-f", args.container, check=False)
        m1._stop_process(core)
        for follow, handle in list(m1._FOLLOWERS):
            if follow.poll() is None:
                follow.terminate()
            try:
                handle.close()
            except Exception:                          # noqa: BLE001
                pass
        m1._FOLLOWERS.clear()
        m1.log(f"stopped    : container {args.container}, core pid {core.pid if core else '?'}; "
               f"logs {core_log} / {renderer_log} / {client_log}")
        if tail:
            print(f"--- renderer log tail ---\n{tail}", flush=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception:                                  # noqa: BLE001 - print the traceback the finally hides
        traceback.print_exc()
        sys.exit(1)
