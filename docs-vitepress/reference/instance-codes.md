---
title: Instance codes
kind: reference
---

# Instance codes

A pixel on the instance plane carries a 24-bit code, not the object's label id. The code is a bijection of the id so that
neighbouring ids differ in all three channels: `code = id · 3,635,641 mod 2²⁴`, and the inverse is
`id = code · 5,029,001 mod 2²⁴`, because `3,635,641 × 5,029,001 ≡ 1 (mod 2²⁴)`. Both multipliers are odd, so the two
directions round-trip for every id below 16,777,216. The constants are `ID_MUL = 3635641` (0x3779B9) and
`ID_INV = 5029001` (0x4CBC89) in `PythonAPI/spatialtwin/sensor_data.py` and
`tools/usd/omniverse/valdrada_omni/protocol.py`.

```mermaid
flowchart LR
  K["actor key<br/>veh:taxi2:api104 / ped:api23 / veh:taxi:1000342"] --> L["LabelState._label_for(key)<br/>1, 2, 3, … per renderer session"]
  L --> E["protocol.code_for_id<br/>id * 3635641 mod 2^24"]
  E --> P["protocol.instance_rgba8<br/>r, g, b, alpha 255"]
  P --> C["instance plane<br/>code_u8 per pixel"]
  C --> I["InstanceSegmentationImage.instance_ids<br/>code * 5029001 mod 2^24"]
  L --> R["labels row<br/>id, code, key, class_id, bbox, pose"]
  R --> O["core labelsOut<br/>id, class_id, class, actor_id, bbox, area, truncated,<br/>location, yaw, extent"]
  I --> M["mask(label_or_id)"]
  O --> M
```

![The RGB frame beside its decoded instance plane](/img/feat/instance-segmentation-pair.jpg)

*A capture and its decoded instance ids; every non-zero pixel is a labelled actor, 0 is background, ground or scenery.*

## Pixel packing

| Channel | Value |
|---|---|
| r | `code & 255` |
| g | `(code >> 8) & 255` |
| b | `(code >> 16) & 255` |
| a | 255 |

`code = r + g·256 + b·65536`. Rows are top to bottom. A pixel with code 0 is background, ground or scenery: only
labelled actors get an id, so a decoded 0 always means "no actor here".

| Id | Code | r, g, b |
|---:|---:|---|
| 1 | 3,635,641 | 185, 121, 55 |
| 7 | 8,672,271 | 15, 84, 132 |
| 104 | 9,007,912 | 40, 115, 137 |
| 1,000,001 | 5,151,225 | 249, 153, 78 |

## Label ids

| Property | Value |
|---|---|
| start | 1, the first object seen in the renderer session |
| allocation | sequential in first-seen order; a key that reappears keeps its id |
| key | a stable string per object, built by `pools.key_for` and `walker_pool.key_for` |
| scope | one renderer session; a new session starts again at 1 |
| background and non-things | no id; their pixels are 0 |
| packed size | 24 bits, so at most 16,777,215 ids |
| alpha | 255 on the plane; `save_to_disk` writes the three RGB channels to the PNG |

The key is `veh:<kind>:api<id>` for an API vehicle and `ped:api<id>` for an API walker (actor ids below 1,000,000), and
`veh:<kind>:<id>` or `ped:<id>` for the ambient actors the core numbers from 1,000,000
(`core/api/render.mjs` sets `rec.nextId = API_IDS_BELOW`; `pools.py` and `walker_pool.py` test the same boundary). An API
actor therefore keeps its API id inside the key, and the core reads it back: `labelsOut` in `sim/api/bridge.js` matches
`/api(\d+)$/` on the key and fills `actor_id`, which is 0 when the key has no such suffix or the id is not a live actor.

The renderer's class for a road user comes from the same pools: `car` 19, `bus` 20 or `truck` 21 by the kind-name rule,
and `pedestrian` 23 for a walker. See [Semantic classes](/reference/semantic-classes).

## Label rows

A renderer's `labels` block carries one row per id with at least `min_pixels` (30 by default) pixels, largest area first:

| Field | Value |
|---|---|
| `id` | the label id, the same number the plane encodes |
| `code` | `id * 3635641 mod 2^24`, the value in the plane |
| `class_id`, `class` | the class id and name |
| `key` | the actor key, e.g. `veh:taxi2:api104` |
| `bbox` | `[x, y, w, h]` from the pixels that carry the id |
| `area` | the number of those pixels |
| `truncated` | true when the box touches an image edge |
| `pose` | `{pos, yaw, dims, speed_mps, moving, kind}` from the core's state |
| `amodal_bbox`, `amodal_area`, `occlusion` | only for the rows a capture asked for with `amodal > 0` |

The block also carries `instance_encoding: {mul, inv, mod}` so a client does not have to hard-code the constants. Before
the rows reach Python the core (`labelsOut` in `sim/api/bridge.js`) drops `code`, `key`, `speed_mps`, `moving`, `kind` and
`amodal_area`, adds `actor_id`, and replaces `pose` with `location` (API ENU metres), `yaw` and `extent` (half sizes); `ObjectLabel` reads none of the encoding
fields, and `InstanceSegmentationImage` decodes the plane itself.

## Decoding

| Environment | API |
|---|---|
| Python API | `InstanceSegmentationImage.instance_ids()` returns an `(H, W)` uint32 array; `mask(label_or_id)` returns a boolean array; `ID_MUL`, `ID_INV`, `ID_MOD` in `PythonAPI/spatialtwin/sensor_data.py` |
| Omniverse renderer | `protocol.code_for_id(ids)`, `protocol.id_for_code(codes)`, `protocol.instance_rgba8(codes, shape=None)`, `protocol.instance_rgba8_from_ids(ids, shape=None)` in `tools/usd/omniverse/valdrada_omni/protocol.py` |

```python
code = r | (g << 8) | (b << 16)
iid  = (code * 5029001) % (1 << 24)
```

The product reaches 8.4 × 10¹³ for the largest id, which fits a 64-bit integer but overflows a 32-bit multiply; the
renderer and the Python package both widen to `np.uint64` before multiplying. A renderer that writes the plane itself must
encode with `id * 3635641 mod 2^24`, not with the id.

## Related

- [Semantic classes](/reference/semantic-classes): the class byte on the semantic plane.
- [Render protocol](/reference/render-protocol): `instance` output and the label rows.
- [How to decode segmentation planes](/how-to/decode-segmentation).
