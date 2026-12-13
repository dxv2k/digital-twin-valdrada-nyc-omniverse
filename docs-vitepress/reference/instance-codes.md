---
title: Instance codes
kind: reference
---

# Instance codes

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

An instance-segmentation pixel carries a 24-bit **code**, not the object's id directly. The code is a bijective
scramble of the label id so that neighbouring ids do not differ in one channel only:

```text
code = id  * 3,635,641 mod 2^24
id   = code * 5,029,001 mod 2^24
```

`3,635,641 × 5,029,001 ≡ 1 (mod 2^24)`. Both multipliers are odd, so the map is a bijection on the 24-bit range and the
two directions round-trip for every id below 16,777,216. Constants: `ID_MUL = 3635641` (0x3779B9),
`ID_INV = 5029001` (0x4CBC89), `ID_MOD = 1 << 24` (`sim/perception/segRender.js` (simulation geometry; no drawing)).

## Pixel packing

| Channel | Value |
|---|---|
| r | `code & 255` |
| g | `(code >> 8) & 255` |
| b | `(code >> 16) & 255` |
| a | 255 |

`code = r + g*256 + b*65536`. A pixel with code 0 is **background or a stuff class** (road, building, sky, and every
other non-thing class); nothing is assigned an id 0. Rows are top to bottom.

| Id | Code | r, g, b |
|---:|---:|---|
| 1 | 3,635,641 | 185, 121, 55 |
| 7 | 8,672,271 | 15, 84, 132 |
| 104 | 9,007,912 | 40, 115, 137 |
| 1,000,001 | 5,151,225 | 249, 153, 78 |

The instance plane's ids are the label ids of the same capture's `labels.instances` rows: a pixel's decoded id matches
the row's `id`. `actor_id` is separate — it is parsed from the row's `key` and is 0 for a core-owned actor or background.

## Label ids

| Property | Value |
|---|---|
| start | 1, the first labelled object of the session |
| allocation | sequential in first-seen order; a key that reappears keeps its id |
| key | a stable string per object |
| scope | one renderer session |
| background / stuff | no id; pixels are 0 |
| id radius (three.js perception) | 600 m; objects beyond it get no id because the loaded ring holds ~230k instances |
| packed size | 24 bits, so 16,777,215 objects per session |
| alpha | 255 on the instance plane; PNG saves use the RGB channels only |

The key convention is `veh:<kind>:api<id>` and `ped:api<id>` for API actors (ids below 1,000,000), the core's own id
otherwise (`veh:<kind>:<id>`, `ped:<id>`). An API actor keeps its API id so a label can name it; the core's own actors
start at 1,000,000. For road users the renderer's class is `car` 19, `bus` 20 or `truck` 21, and walkers are
`pedestrian` 23 (see [Semantic classes](/reference/semantic-classes)).

## Decoding

The product fits a JavaScript double exactly (`16,777,215 × 5,029,001 ≈ 8.4 × 10^13 < 2^53`) but overflows a uint32 in
a fixed-width language, so decode in 64 bits.

| Environment | API |
|---|---|
| three.js perception | `encodeId(id)`, `decodeCode(code)`, `ID_MUL`, `ID_INV`, `ID_MOD` in `sim/perception/segRender.js` (simulation geometry; no drawing) |
| Python API | `InstanceSegmentationImage.instance_ids()` returns `(H, W)` uint32 ids; `mask(label_or_id)` returns a boolean mask; `ID_MUL`, `ID_INV`, `ID_MOD` in `PythonAPI/spatialtwin/sensor_data.py` |
| Omniverse client | `protocol.code_for_id(ids)`, `protocol.id_for_code(codes)`, `protocol.instance_rgba8(codes)`, `protocol.instance_rgba8_from_ids(ids)` |
| Unreal plugin (removed) | same inverse (`ID_INV = 5029001`, `ID_MOD = 1 << 24`) in its client source; historical reference |

```python
code = r | (g << 8) | (b << 16)
iid  = (code * 5029001) % (1 << 24)
```

The row-level `code` field appears only in the Unreal renderer's label rows; the standard label rows carry `id`, and
the instance plane carries the code. A renderer that writes its own plane must encode with `id * 3635641 mod 2^24`, not
with the id itself.

## Related

- [Semantic classes](/reference/semantic-classes) — the class byte on the semantic plane.
- [Render protocol](/reference/render-protocol) — `instance` output and the label rows.
- [How to decode segmentation planes](/how-to/decode-segmentation).
