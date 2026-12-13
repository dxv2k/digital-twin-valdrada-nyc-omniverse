---
title: Explanation
kind: explanation
---

# Explanation

The pages in this section answer "why is it like this?" and "how should I think about it?". They are written to be
read away from the keyboard: they describe the problem Valdrada is trying to solve, the shape of its world and
simulation, and the constraints that forced particular designs. They do not install anything, list flags, or define
message fields. For those, use the tutorials, the how-to guides and the reference.

The four sections of this site follow the Divio documentation system. A tutorial teaches by doing; a how-to guide
gets an experienced user to a result; a reference states what the code provides; an explanation discusses why.

![Map of the explanation section and the diagrams on each page](/diagrams/exB-explanation-map.svg)

*The section as a map: foundations, outputs and backends, and the three architecture deep dives added for this review.
Look at the purple band: it holds those three pages. The boxes for Actors, Ground truth, Rendering clients, Omniverse
design and Status name their new figures, so the map is also an index to the diagrams: ATRK layout and walker clock
in Actors, label join and ground planes in Ground truth, who-serves-what in Rendering clients, the decision tree in
Why the Omniverse backend is built this way, and the status board and risk matrix in Omniverse status and open risks.*

The three deep dives are [Architecture of the original system](/explanation/original-architecture),
[Architecture with Isaac Sim, Kit and Replicator](/explanation/omniverse-architecture) and
[OpenUSD scene, primitives and labels](/explanation/openusd-and-labels). The first explains how the browser page and the
Node core draw a frame without a protocol renderer; the second follows the live client inside Kit; the third follows a
record into a prim and a semantic label. They are written to be read after the foundations and can be taken in any
order.

## Reading order

- [What Valdrada is and why](/explanation/what-and-why) — the labelling problem, the "simulator state is the truth"
  premise, and why public records rather than photographs or an existing driving simulator.
- [The world model](/explanation/world-model) — why public records are compiled into tiles, what a tile and a cell
  each represent, and how the compiled and generated parts of the city divide.
- [The simulation core](/explanation/simulation-core) — why simulation is a headless Node process separate from
  every renderer, what state it owns, and what determinism does and does not cover.
- [Ticks and time](/explanation/tick-and-time) — the two clocks, synchronous versus asynchronous stepping, and why a
  renderer sees a state labelled one frame behind the tick that produced it.
- [Actors](/explanation/actors) — why vehicles, walkers, trains and signals are modelled as records, how the walker
  bank is constrained by licensing, and why the take format is a fixed binary block.
- [Streaming and regions](/explanation/streaming) — why the simulation ring, the renderer's draw set and the actor
  region are three different regions with three different radii.
- [How the whole city loads in Omniverse](/explanation/omniverse-streaming) — how the Unreal and Omniverse clients each resolve
  the core's load decision to their own content, what was measured for the whole-city Omniverse mode and what is still limited.

The remaining explanation pages go deeper into outputs and backends:

- [Ground truth](/explanation/ground-truth) — why labels, depth and boxes come from the state; where that guarantee
  stops and what each renderer changes.
- [Rendering clients and the alternatives](/explanation/rendering-clients) — what a renderer owns, what it must not
  do, and how the four clients differ.
- [Why the Omniverse backend is built this way](/explanation/omniverse-design) — the design of the newest renderer
  client, its pools and its transport.
- [Omniverse status and open risks](/explanation/omniverse-status-and-risks) — what has been measured, what is
  deferred, and what could still invalidate the approach.

The first two pages are the entry point; a frame from a tutorial makes the rest concrete. The explanation assumes the
vocabulary of the system and is more useful once a frame has actually appeared.
