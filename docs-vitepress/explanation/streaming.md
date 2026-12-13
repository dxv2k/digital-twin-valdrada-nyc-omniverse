---
title: Streaming and regions
kind: explanation
---

# Streaming and regions

"Streaming" in Valdrada covers three different questions that happen to share a word. The simulation streams 512 m
tiles so the traffic and pedestrian models have ground, lanes and obstacles. A renderer streams 128 m baked cells, LOD
chunks and landmarks so it can draw the city. A third, much smaller region decides which moving actors cross the
socket. The three regions are independent on purpose, and keeping them apart is the key to predicting what a camera
will see.

## Three regions

```mermaid
flowchart LR
  CAM["Camera / spectator"] --> SIM["Simulation ring<br/>512 m tiles, 1,000 m"]
  CAM --> DRAW["Draw set<br/>128 m cells + LOD + landmarks"]
  CAM --> ACT["Actor region<br/>300 m"]
  SIM --> S["traffic, walkers,<br/>map queries"]
  DRAW --> R["renderer packages"]
  ACT --> T["render.state and ATRK"]
```

![The simulation ring, the draw set and the actor region to scale](/diagrams/exA-streaming-regions.svg)

*The three regions around one camera position. The simulation ring loads 512 m tiles to 1,000 m and unloads past
1,320 m; the draw set is a per-camera grid of 128 m cells (5 × 5 at Low through 11 × 11 at Cinematic) under the
persistent L6 chunks and landmarks; the actor region is 300 m, with +50 m for parked vehicles and signals and +300 m
for trains. Notice that the radii are different because the costs are different: tiles for the lane graph, cells for
geometry, actors for per-tick transforms.*

The simulation ring follows the spectator. The draw set follows the cameras. The actor region follows the view, the
spectator when it is far from the view, and every listening camera. A renderer can hold a chunk 900 m away and receive
no actors there. The simulation can know about a road whose cell has not been baked, and the load set reports it as
`cells_missing`. Turning the camera changes the draw set and the actor list, but it does not move the simulation ring.

This independence is not an implementation accident. It lets each region be sized for its own cost: tiles for the lane
graph, cells for geometry, actors for per-tick transforms. A single radius would either load too much city for the
simulation or send too few actors for the renderer.

## The simulation ring

The simulation ring is a ring of 512 m tiles. The streamer keeps tiles whose centre is within 1,000 m of the centre
point, with a 0.7-tile margin, and unloads a ready tile once it is beyond 1,320 m plus the same margin. The load order is
nearest first, then by tile key, and the load happens synchronously inside a step. A step therefore never sees a
half-loaded ring.

The 512 m size is a compiler and simulation unit. It is large enough that a ring covers a neighbourhood and small
enough that loading one is bounded work. The 1,000 m radius is deliberately larger than the 300 m actor region: an
actor at the edge of the send region still needs road and lane context ahead of it, and map queries are expected to
answer around the spectator, not only where a camera looks. The unload radius is higher than the load radius so a
camera near a boundary does not thrash tiles in and out.

The consequences are practical. Map queries only see loaded tiles; to work somewhere else, the spectator has to move
there and the area has to load. Traffic and walkers only exist where tiles are loaded, so a camera far from the
spectator can capture an empty street even though the renderer is working. The page loads concurrently and assembles
one tile per frame, which changes when a tile arrives, not what it contains; the core's ordered synchronous load is
what makes a take reproducible.

::: warning
The repository states the ring radii as constants and measured behaviour; it does not record a derivation for 1,000 m
or 1,320 m. They are operating points, not laws. The code records the margin and the load order, and those are
the parts that affect correctness.
:::

![Omniverse aerial frame with its semantic overlay](/img/exA/omni-aerial-overlay-6.jpg)

*Our Omniverse client, showcase run 2026-12-05, view 6: 55 m above a corner, frame 106 at 5.3 s, beauty frame blended
with the semantic plane. Road is purple, sidewalk magenta, cars navy and lane paint white; the blend leaves much of the
building and tree colour visible. Notice the four-way junction: it sits inside the static 24-tile stage (the default Omniverse scene), while the
1,000 m simulation ring described here is the core's tile residency, larger than the four blocks in this frame and not
the same as the renderer's draw set. The opt-in `--stream` mode of the Omniverse client applies the same ring radii to its own tile payloads (see [How the whole city loads in Omniverse](/explanation/omniverse-streaming)).*

## The draw set

The draw set is the renderer's city. Its fine unit is a 128 m cell, four by four inside a 512 m tile. A cell is a glTF
package with merged meshes and instanced prototypes, plus a sidecar for simulation-facing facts. Cells are baked from
the running page's generated detail and stored by content hash, so a renderer can load the same package without
running the page's facade generators.

Around each camera, the streaming manager loads a tier's grid of cells: 5 x 5 at Low, 7 x 7 at Medium, 9 x 9 at High
and 11 x 11 at Cinematic. A cell stays until it is two cells outside the grid, which gives a keep ring and avoids
loading and unloading the same cell at every step.

Above the cells sits the persistent city. Every L6 chunk and every landmark is always resident. A chunk is refined into
its four children only when all four children are resident and the chunk's screen-space error exceeds the tier's
threshold. The error is measured in pixels of the viewport height, so a taller image refines earlier. A refined chunk
returns only below 0.8 times the threshold, once its children have settled. This hysteresis is what stops a chunk from
flickering between a parent and its children when the camera hovers at the threshold.

Fades cover the transition. A chunk entering or leaving the drawn set fades over 0.45 s. The incoming side keeps pixels
whose screen threshold is under its alpha; the outgoing side keeps pixels at or over one minus its alpha. The two sides
therefore cover complementary pixels, so a parent and its children can overlap without doubling the city. A chunk that
nothing else covers appears at once rather than fading from empty.

Budgets bound the resident set beyond the persistent tier. Chunks over the tier's byte or node budget are evicted only
when they are invisible, have not been wanted for four seconds, and are least recently wanted first. The persistent
tier is never evicted. Masks hide chunks and landmarks where a drawn L0 cell already covers the same ground; without
them, the city doubles.

The result is a load set: the cells drawn, the cells missing, the chunks at full alpha, the chunks fading, and the
landmarks. The load set is what a renderer must hold. It is not a request to fetch one object at a time; the core
treats residency as immediate and sends the whole drawn set, and the renderer reports its own `pending` count. That is
why `world.wait_until_loaded()` waits for the renderer's answer as well as the near ring.

## The actor region

The actor region is the part of the world whose moving actors are sent to a renderer. It is a 300 m radius around a
list of points: the view camera, the spectator when it is more than 50 m from the view, and every listening camera.
The distance is measured in the horizontal plane to the camera positions, not to the view frustum. That is deliberate:
turning the camera must not make actors appear and disappear.

A few actors get a margin. Parked vehicles and signal heads are sent within the radius plus 50 m, so they are in place
before they are seen. Train cars are sent within the radius plus 300 m, because a train is long and visible from far.
Everything else uses the bare radius.

The 300 m value is an operating point, not a physical constant. The cost grows with the number of actors in range and
with the prim writes each one needs: a body, four wheels, a rear body, a walker's joints. The project's plan budgets
roughly 2,000 transforms a tick at this radius. The M1 Omniverse run measured a p95 tick of 334 ms at 634 vehicles and
520 walkers, which the owner accepted; that number includes the renderer, not just the actor write. Enlarging the
radius enlarges that cost, which is why it is an environment setting rather than a hard-coded law.

A renderer may draw static city beyond the radius, because drawing distant geometry is cheap compared with animating
every actor there; it does not receive moving actors there. If an actor is missing at 400 m, the actor region is the
first thing to check, not the renderer's culling.

## Residency and waiting

A renderer must keep four things resident: every persistent L6 chunk and landmark; the cells and chunks selected for
each camera; both sides of a fade until the outgoing alpha reaches zero; and the masks that hide chunks under drawn
cells. The union over all cameras is what has to be in memory. The manager scores a chunk by its distance to the
nearest camera, so two cameras looking in different directions can share a chunk but not a cell grid.

`world.wait_until_loaded()` returns when ten consecutive frames are quiet. In a headless core the dresser queue is
always zero, so the meaningful conditions are the tile ring, the near-ring key, `readyUnder()` and every attached
renderer's `pending: 0` for the latest load set. The wait does not advance simulation time; it runs `dt = 0` frames.
That is why it can be called before a tick without changing the world.

## Where the implementation is narrower than the specification

Two details are worth knowing because they affect a renderer that tries to follow the specification literally. The
current `render.load` carries cells, missing cells, chunks, fading entries and landmarks; it does not carry the `tiles`
array that the protocol describes. A renderer that still draws tiles has to derive them. And `render.load` is sent when
the membership key changes, not on every frame of a fade, so a renderer that wants a smooth 0.45 s fade has to animate
it from the fading entries it received. The reference pages state the messages; this page states the consequence.

::: warning
The render protocol document and `core/api/render.mjs` do not agree on the `tiles` field of `render.load`, and alpha
values are not re-sent per frame. A renderer that requires either behaviour will not work.
:::

## Data locations

The simulation reads its tiles from `client/public/tiles` by default; `VALDRADA_TILES` points it at another compiled
set. The draw set reads the LOD and cell indexes from `VALDRADA_CELLCACHE`, whose default is a development-machine path
under `/data0/`. On a machine without that cache, the manager has no cells and no chunks, the grid appears as
`cells_missing`, and there is nothing drawable. The actor radius is `VALDRADA_RENDER_RADIUS`, default 300 m.
`VALDRADA_GROUND_CLASSES=0` disables the core's ground-class fill. `VALDRADA_CAPTURE_TIMEOUT_MS` changes the base
capture timeout.

These are operational settings, not part of the world model. The exact names and defaults are in
[CLI and environment](/reference/cli-and-env).

## Trade-offs

A larger simulation ring gives more road context and fewer empty streets at the edge of a camera, at the cost of more
tile parsing and memory. A larger draw set gives more visible city, at the cost of packages, fades and GPU memory. A
larger actor region gives more actors and more per-tick transforms. The three radii are tuned separately because those
costs are paid in different places.

The independence also has a failure mode that looks like a bug: a camera can see a beautifully drawn street with no
traffic, because the street is in the draw set but the actor region is centred on a different point. That is the design
working as intended. Changing the view or the spectator, or enlarging the actor radius, makes the actors follow.

The alternative, one region for everything, would be simpler to explain and worse to run. It would either stream too
much city for the simulation or send too few actors for the renderer, and it would couple a renderer's LOD decisions to
the traffic model's lane graph. The three-region split is the cheaper design, once the vocabulary is clear.

## Where to go next

The runtime messages are in [The render protocol](/reference/render-protocol); the measured effects of radius and tick
cost are in [Measurements](/reference/measurements). How the Omniverse client resolves the same load decision to USD tile payloads, so that it can cover the whole city, is in
[How the whole city loads in Omniverse](/explanation/omniverse-streaming). For a task, read
[How to move a camera or attach it to an actor](/how-to/move-camera-and-attach) or
[How to fix empty semantic captures](/how-to/fix-empty-semantic-captures).
