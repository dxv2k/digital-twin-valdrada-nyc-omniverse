---
title: How to fix empty semantic captures
kind: how-to
---

# How to fix empty semantic captures

A capture is empty when RGB is black, depth is all no-hit, or the semantic plane is all class 0. Two causes exist on the
Omniverse renderer: Kit's semantic uid table overflows (all planes empty), or the USD layers carry no class labels
(only the semantic plane is empty).

```mermaid
flowchart TD
  A["capture returns no useful pixels"] --> B{"RGB and depth fine?"}
  B -- "no, every capture fails" --> C["uid overflow<br/>Kit log: number of semantics is greater than the maximum number of uids"]
  B -- "yes, semantic all 0 or no building/road/sidewalk" --> D["USD layers have no labels<br/>or a re-export overwrote them"]
  C --> E["scene.fit_semantic_budget(stage) at start-up<br/>releases the biggest classes' labels"]
  D --> F["tools/usd/label_semantics.py<br/>then restart Kit"]
  E --> G["check_m0.py passes"]
  F --> G
```

Prerequisites:

- Docker with the NVIDIA runtime and the renderer image `valdrada-omniverse:4.5.0`.
- The exports in `out/usd/` ([Export the city to USD](/how-to/export-usd)).
- `REPO` set to your checkout (`export REPO=/path/to/valdrada`); run `uv` from `/tmp` if it fails with an I/O error ([Fix port and uv errors](/how-to/fix-port-and-uv-errors)).

## 1. Find which cause you have

One `capture    : empty frame; re-stepping …` line in the renderer log is normal: a new render product can return
empty first frames, and `capture.py` re-steps up to twice before it raises `annotators returned no pixels`. The cause is
real when captures keep failing.

Reproduce with a short run of the M0 check (it starts its own core and container, port 2012):

```bash
cd /tmp
uv run --no-config --no-project --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_m0.py" --ticks 20
```

Every capture fails: go to step 2. Frames arrive but the classes are wrong: go to step 3.

## 2. Fix the semantic uid overflow

Kit log symptom:

```text
SdStageSemanticInstanceMapping : number of semantics is greater than the maximum number of uids
OgnSdStageSemanticInstanceMapping missing filteredLabelMap
```

Kit's `SdStageSemanticInstanceMapping` gives every semantic instance a uint16 uid and stops at 65,533. When the stage
needs more, it builds no label map, and the render product's OGN graph then writes no data for RGB, depth or semantic.

`kit_host.py` prevents this at start-up. After the stage opens, it calls `scene.fit_semantic_budget(stage)`, which:

1. counts the semantic instances per class (`semantic_instances`);
2. while the total is above 61,437 (65,533 minus a 4,096 reserve for actors), removes the labels of the class with the
   most instances, in the session layer (the files on disk are untouched);
3. then releases the ground labels (`release_ground_labels`, see
   [Choose where ground classes come from](/how-to/choose-ground-class-source)).

The log shows it:

```text
[m0] semantic   : releasing roof_structure labels (…) to fit the 65,533-uid table
[m0] semantic   : … semantic instances after releasing roof_structure (budget 61,437)
```

![Bar chart of semantic uid counts: 137,774 exported, 65,533 cap, 47,368 after roof release, 45,845 after ground release](/diagrams/howto-hb-uid-budget.svg)

*From `tools/usd/omniverse/uid_census.md`: the 24-tile stage has 137,774 uids; releasing `roof_structure` (90,406)
leaves 47,368; the default ground release leaves 45,845.*

If no `semantic   :` line appears, you are not running this repository's `kit_host.py`, or a local change removed the
call. Call it yourself, after `scene.open_stage(...)` and before any capture:

```python
scene.fit_semantic_budget(stage, log=print)
```

It prints one line either way: `N semantic instances fit the 65,533-uid table`, or what it released. If it says the
stage fits, the uid table is not your cause.

The semantic-filter API does not help: the uids are allocated before the filters apply, and the measured result was
that the table still overflowed (`valdrada_omni/README_M0.md`).

With `--stream` (whole-city run) there is no whole-stage fit. Tiles load and unload, an unload gives no uids back, and
the table only fills. At `--stream-table-recycle` entries (default 44,000) the host recreates the render product, which
empties the table in about 3 s. If every plane is empty after many teleports, check that `--stream-table-recycle` is
not 0 and that the resident tiles fit `--stream-uid-budget` (default 36,000). See [How the whole city loads in
Omniverse](/explanation/omniverse-streaming#what-the-renderer-does-with-the-set).

## 3. Fix a semantic plane that is empty but not failing

RGB and depth arrive and the semantic plane is all 0: the USD geometry has no class labels. `city_to_usd.py` writes
none; `tools/usd/label_semantics.py` adds them from `tools/usd/omniverse/semantic_classes.json` to every layer under
`out/usd/{city,trees,furn,far}`. Any later run of the city, tree, furniture or far exporter overwrites them.

Count first, then write:

```bash
cd /tmp
uv run --no-config --no-project --with usd-core python "$REPO/tools/usd/label_semantics.py" --dry-run
uv run --no-config --no-project --with usd-core python "$REPO/tools/usd/label_semantics.py"
```

A labelled tree prints `0 would change` per zone; a fresh export prints the number of prims it will label. The script
can be run again safely. Restart Kit afterwards: labels are read when the stage opens, not per capture.

## 4. Verify

```bash
cd /tmp
uv run --no-config --no-project --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_m0.py"
```

These checks must pass: `every tick delivered rgb, semantic and depth frames`, `semantic contains building`, `road` and
`sidewalk`, and `depth finite and in 0.3..1000 m for most pixels`. The renderer log shows the `semantic   :` budget
line, the `ground     :` release line, then captures.

![A working semantic capture: buildings grey, roads purple, sidewalks magenta, trees olive, markings white](/img/howto/hb-semantic-fixed.png)

*A working semantic plane in class colours. No image of the failing frame exists: the overflow leaves no buffer to
save, so the evidence is the two log lines in step 2.*

If captures are still empty and the log has no uid error, collect the renderer log and the capture traceback and see
[Omniverse status and risks](/explanation/omniverse-status-and-risks). The class table is in [Semantic
classes](/reference/semantic-classes); the design is in [Omniverse design](/explanation/omniverse-design).
