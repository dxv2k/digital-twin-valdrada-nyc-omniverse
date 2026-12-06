---
title: How to decode segmentation planes
kind: how-to
---

# How to decode segmentation planes

Goal: turn the semantic and instance cameras into usable masks — a class mask by name, an object mask by label, and
the same decode for a saved file outside the Python package. The snippets assume `sem` and `inst` from a live capture
at one pose; see [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

## 1. Read the class table first

Class ids are data from the core, not a constant of the client. Read them at runtime and key by name.

```python
import numpy as np

classes = world.get_semantic_classes()          # [{id, name, rgb, isthing}, ...]
by_name = {c["name"]: c for c in classes}
ids = sem.to_numpy()                            # (H, W) uint8 class ids
road = ids == by_name["road"]["id"]             # a boolean mask
```

`sem.save_to_disk("semantic.png")` writes the palette image; `sem.save_to_disk("semantic_ids.png", colorize=False)`
writes the ids as 8-bit grey. Train on the ids, never on the palette colours. The table's fields and the current
classes are in [Semantic classes](/reference/semantic-classes).

![Six binary class masks from a real semantic plane: road, building, sidewalk, road_marking, vegetation and gutter, each with its share](/img/howto/decode-class-masks.png)

*Made for this page from `out/showcase/sem_3.png` (frame 30) and the class table in `view_3.json`. White is the class;
everything else is black. What to look for: road and road_marking are complementary — the crosswalk stripes are holes in
the road mask; building and vegetation are complementary — tree canopies cut out of the building mask. The gutter mask
also keeps the ragged inner-corner blobs that the exact colour match finds.*

## 2. Count what fills the frame

```python
counts = np.bincount(ids.ravel(), minlength=256)
total = float(ids.size)
for c in sorted(classes, key=lambda c: -counts[c["id"]])[:5]:
    print(f"{c['name']:20s} id {c['id']:2d} {100 * counts[c['id']] / total:5.1f} %")
```

If every pixel is class `0 unlabeled`, the capture is empty rather than the decode being wrong; see
[How to fix empty semantic captures](/how-to/fix-empty-semantic-captures).

![A horizontal bar chart of the 14 semantic classes at or above 0.2 percent in one frame, led by road 29.9, building 24.2, sidewalk 18.5 and road_marking 11.1 percent](/img/howto/decode-class-shares.png)

*The same count, drawn from `view_3.json` (frame 30, 1,280 × 720). Four classes cover about 84 % of the frame; the tail
below 1 % is where cars, pedestrians and street furniture live. Look at how small the road-user classes are: a
frame-level share is not a detector score.*

## 3. Decode the instance plane

Each pixel packs a 24-bit code into the red, green and blue bytes. The package applies the inverse multiplier for
you. The encoding is specified in [Instance codes](/reference/instance-codes).

```python
iid = inst.instance_ids()                       # (H, W) uint32; 0 is background and stuff
for label in inst.filter(classes=("car", "pedestrian"), min_area=150):
    mask = inst.mask(label)                     # or: iid == label.id
    print(label.class_name, label.id, int(mask.sum()), "visible pixels")
```

`label.id` is the instance id; it stays with the object while it exists, so it doubles as a track id across a
sequence. `label.actor_id` is different: it is the API actor id when the object was spawned through the API, and `0`
for the city's own objects. Read `actor_id`, not `id`, when you need your actor.

`inst.save_to_disk("instance.png")` also writes `instance.json` beside it with the frame's labels, so a saved frame
can be decoded later without keeping the live event.

![A 2 by 3 figure: the RGB frame, the decoded instance colours, and magnified overlays for a truck and three pedestrians](/img/howto/decode-instance-masks.png)

*Made for this page from the M2 `record_dataset` run, frame 000114. The instance PNG is decoded with the inverse
multiplier, not read as colours. Cyan is the truck with id 212 and actor id 0 (a city object); yellow is the car with id
3 and actor id 105; magenta is two pedestrians, ids 1200 and 1199, actor ids 122 and 120. The last three are API actors;
the truck is not. That difference is why `actor_id` and `id` are separate fields.*

## 4. Decode a saved instance PNG without the package

The forward multiplier is `3635641`, the inverse is `5029001`, modulo `2**24`. Any RGB reader works.

```python
import numpy as np
from PIL import Image

rgb = np.asarray(Image.open("_out/capture/instance.png").convert("RGB")).astype(np.uint32)
code = rgb[..., 0] | (rgb[..., 1] << 8) | (rgb[..., 2] << 16)
iid = (code.astype(np.uint64) * 5029001 % (1 << 24)).astype(np.uint32)
```

For a saved semantic ids image, read the grey channel directly:

```python
ids = np.asarray(Image.open("_out/capture/semantic_ids.png"))
```

## 5. Check that the decode agrees with the labels

```python
for label in inst.filter(min_area=150):
    assert (iid == label.id).any(), label      # a labelled object has pixels carrying its code
```

An id present in the image but missing from `inst.labels` is normal: the object can be smaller than `min_pixels` or
the label pass can filter its class.

![The two decode paths: semantic ids to masks and counts; instance codes through the inverse multiplier to ids, filters and object masks](/diagrams/howto-decode-flow.svg)

*The rule the two paths share: the saved file type decides the decode. `semantic_ids.png` is already a label image;
`instance.png` is a packed code image and needs the inverse multiplier before any mask comparison. The palette images
(`semantic.png`, `instance.png` as displayed) are for eyes.*

## Adapt it

- **Objects too small to label.** Lower `min_pixels` (default 30) on the camera blueprint. It filters labels, not
  pixels: a small object can have instance pixels with no `ObjectLabel`.
- **Only one class.** `labels = [l for l in inst.labels if l.class_id == by_name["car"]["id"]]`.
- **Stuff classes.** `isthing` is false for road, sidewalk, markings, terrain, water and sky; they have no instance
  ids. Use the semantic plane for those.
- **Colour preview.** `sem.colorize()` returns RGB bytes in the class palette; `sem.to_numpy()` plus
  `np.random.default_rng(7)` gives one colour per instance.

::: warning Ids depend on how the renderer is attached
In the core hub path an API actor keeps its API id and the renderer's own instances start at 1,000,000; in the
in-process page every instance is numbered from 100. Read `label.actor_id`, not `label.id`, when you need the actor
you spawned.
:::
