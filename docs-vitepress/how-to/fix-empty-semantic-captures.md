---
title: How to fix empty semantic captures
kind: how-to
---

# How to fix empty semantic captures

"Empty" here means the capture returns no useful pixels: an all-black RGB plane, a depth plane of no-hits, or a
semantic plane that is all class 0. There are two documented causes on this backend, and they look different in the
renderer log.

## 1. Decide which failure you have

- **All three planes empty, and every capture fails.** This is the semantic-uid overflow.
- **RGB and depth are fine, the semantic plane is all class 0 or lacks `building`/`road`/`sidewalk`.** The USD layers
  carry no labels, or a re-export overwrote them.

One `capture : empty frame; re-stepping …` line is not the bug: a fresh render product can return empty first frames,
and `capture.py` re-steps twice before giving up. The failure is when it keeps happening.

Run the M0 check with a short run to reproduce (`$REPO` is your checkout); the renderer log tells you which cause you have:

```bash
uv run --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_m0.py" --ticks 20
```

If every capture fails, go to step 2. If frames arrive but the classes are wrong, go to step 3.

## 2. Fix the semantic-uid overflow

Symptom in the Kit log:

```text
SdStageSemanticInstanceMapping : number of semantics is greater than the maximum number of uids
OgnSdStageSemanticInstanceMapping missing filteredLabelMap
```

Then the render product's OGN graph writes nothing and all three annotators return empty buffers. Kit's
`SdStageSemanticInstanceMapping` allocates one uint16 uid per semantic instance and stops at 65,533; the full 24-tile
stage needs more.

The current `kit_host.py` fixes this at startup by calling `scene.fit_semantic_budget(stage)` right after the stage
opens. It releases the labels of the biggest classes first until the stage fits, then logs what it did:

```text
[m0] semantic   : releasing roof_structure labels (…) to fit the 65,533-uid table
[m0] semantic   : … semantic instances after releasing roof_structure (budget 61,437)
```

If none of those lines appears, you are not running this repository's `kit_host.py` or a local change dropped the
call. Call `scene.fit_semantic_budget(stage, log=print)` after `scene.open_stage(...)` and before any capture; it logs
one line either way — the stage fits, or what it released.

If the `fit` line says the stage is under budget, the uid table is not your cause; look elsewhere.

Do **not** try the semantic-filter API as a workaround: the uids are allocated before the filters apply, and the
measured result was that the table still overflowed (`README_M0.md`). Reducing semantic instances is the fix.

**With `--stream`** there is no whole-stage fit: tiles come and go, and an unload gives no entries back, so the table
only fills until the host recreates the render product (an empty table, about 3 s) at `--stream-table-recycle` entries
(44,000 by default). If every plane (RGB, depth and semantic) is empty after many teleports, check that the recycle was
not set to `0`, and that the resident tiles fit `--stream-uid-budget` ([How the whole city loads in
Omniverse](/explanation/omniverse-streaming#what-the-renderer-does-with-the-set)).

![Bar chart of semantic uid counts: 137,774 exported, 65,533 cap, 47,368 after roof release, 45,845 after ground release](/diagrams/howto-hb-uid-budget.svg)

*The budget behind the fix, from `README_M0.md` and `tools/usd/omniverse/usd_census.md`. The exported stage needs
137,774 uids against Kit's 65,533; releasing `roof_structure` (90,406) leaves 47,368, and the default ground release
takes it to 45,845. The host budgets to 61,437 so 4,096 uids stay free for actor pools.*

## 3. Fix a semantic plane that is empty but not failing

If RGB and depth arrive and the semantic plane is all class 0, the geometry has no class labels. `city_to_usd.py`
deliberately writes none; `tools/usd/label_semantics.py` adds them, and any rerun of the city, trees, furniture or far
export overwrites them.

```bash
uv run --with usd-core python \
  "$REPO/tools/usd/label_semantics.py"
```

The script is idempotent. Check before writing:

```bash
uv run --with usd-core python \
  "$REPO/tools/usd/label_semantics.py" --dry-run
```

A labelled tree prints `0 would change` for each zone; a fresh export prints the prims it will tag. Restart Kit after
labelling: labels are read when the stage opens, not per capture.

## 4. Verify

Run the full M0 check again:

```bash
uv run --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_m0.py"
```

The checks to watch are `every tick delivered rgb, semantic and depth frames`, `semantic contains building`, `road`
and `sidewalk`, and `depth finite and in 0.3..1000 m for most pixels`. The renderer log should show the semantic budget
line, the ground release line and then real captures.

![A working semantic capture: buildings grey, roads purple, sidewalks magenta, trees olive, markings white](/img/howto/hb-semantic-fixed.png)

*What a recovered capture looks like: `out/tutorial-frame/semantic.png` from a working run. Buildings are the grey
`building` class, roads purple, sidewalks magenta, trees olive and markings white — not the all-zero buffer of the
overflow. No PNG of the failing frame survives: the overflowing OGN graph wrote no buffers at all, so the evidence for
that failure is the two log lines in step 2, not an image.*

If captures are still empty and the log has no uid error, this page does not cover it; collect the renderer log and
the capture traceback and see [Omniverse status and risks](/explanation/omniverse-status-and-risks).

The uid budget and the class table behind it are described in [Semantic classes](/reference/semantic-classes) and
[Omniverse design](/explanation/omniverse-design).
