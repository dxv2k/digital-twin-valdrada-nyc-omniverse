---
layout: page
title: Valdrada Developer Docs
titleTemplate: ':title'
description: A digital twin simulator of New York City, with an Isaac Sim / Omniverse renderer. Features, tutorials, how-to guides, reference and explanation.
---

<div class="vd-home vp-doc">

<div class="vd-hero">
<div class="vd-hero__body">
<img class="vd-hero__mark no-zoom" src="/logo.svg" alt="">
<h1 class="vd-hero__title">Valdrada</h1>
<p class="vd-hero__tag">A digital twin simulator of New York City — with an Isaac Sim / Omniverse renderer</p>
<p class="vd-hero__lead">Valdrada is an explicit world model of New York City, compiled from public municipal records. Its state is the city as typed records: the 1,085,937 buildings of the five boroughs, the streets, lanes and signals, and the vehicles and pedestrians that move on them. A headless simulation core steps that state and serves it through a Python API modelled on CARLA; a client for Isaac Sim 4.5 on Omniverse Kit draws a 24-tile block of the city as OpenUSD, or the whole city streamed as tiles, and returns RGB, semantic, instance and depth planes. This branch ships that core, the Python API, the OpenUSD exporters, the Omniverse renderer and the building-metadata tools.</p>
<div class="vd-hero__buttons">
<a class="vd-btn vd-btn--primary" href="/how-to/run-omniverse-renderer">Connect Python to Omniverse</a>
<a class="vd-btn" href="/tutorials/first-frame">Quick start</a>
<a class="vd-btn" href="/features/">Features</a>
<a class="vd-btn" href="/reference/python-api/client-and-world">Python API</a>
<a class="vd-btn" href="/data/">Data</a>
</div>
</div>
<div class="vd-hero__shots">
<img class="vd-hero__shot" src="/img/home/hero_state.jpg" alt="A simulator frame at W 125th St and Lenox Ave in Harlem, sliced into its RGB image, its semantic segmentation and its depth">
<p class="vd-hero__shotcap">One frame at W 125th St and Lenox Ave in Harlem and its ground truth: RGB, semantic segmentation and depth, rendered from the same state.</p>
</div>
</div>

<div class="vd-cards">
<a class="vd-card" href="/features/"><span class="vd-card__kicker">Features</span><span class="vd-card__title">What Valdrada can do</span><span class="vd-card__text">Each capability, its controls, defaults, limits and whether the core or the Omniverse renderer serves it.</span></a>
<a class="vd-card" href="/tutorials/"><span class="vd-card__kicker">Tutorials</span><span class="vd-card__title">I am new</span><span class="vd-card__text">Take me by the hand: a first Omniverse frame, labels and depth, a recorded drive.</span></a>
<a class="vd-card" href="/how-to/"><span class="vd-card__kicker">How-to guides</span><span class="vd-card__title">I have a goal</span><span class="vd-card__text">Install and start, capture RGB, semantic and depth, drive a vehicle, export USD, fix a hang.</span></a>
<a class="vd-card" href="/reference/"><span class="vd-card__kicker">Reference</span><span class="vd-card__title">I need the exact facts</span><span class="vd-card__text">Signatures, wire formats, flags, class tables and measured numbers, one table per area.</span></a>
<a class="vd-card" href="/explanation/"><span class="vd-card__kicker">Explanation</span><span class="vd-card__title">I want to know why</span><span class="vd-card__text">The world model, the simulation core, the tick, the conversion to USD and the Omniverse design.</span></a>
<a class="vd-card" href="/data/"><span class="vd-card__kicker">Data</span><span class="vd-card__title">Where the city comes from</span><span class="vd-card__text">Datasets and provenance, what we know about each building, licences, acknowledgements, citation.</span></a>
</div>

<div class="vd-stats">
<div class="vd-stat"><b>1,085,937</b><span>buildings in the five boroughs</span></div>
<div class="vd-stat"><b>3,532</b><span>tiles of 512 m</span></div>
<div class="vd-stat"><b>2</b><span>routes: the core alone, or the Omniverse renderer</span></div>
<div class="vd-stat"><b>1</b><span>Python API, modelled on CARLA</span></div>
</div>

## An explicit world model

A neural world model learns the state of its world and the rules that advance it as one latent representation, from which it predicts the next observation; that state cannot be read out or edited. Valdrada takes the other approach. Its state is explicit and persistent, off-screen entities included. A building carries its footprint, height, floor count, use and wall material from the city's footprint, tax-lot and facade inspection records; a lane carries its width, direction and speed limit from the street centreline database; a vehicle carries its pose, speed and route on the lane graph, and a pedestrian its route on the sidewalk graph. The rules that advance the state (signal phases with amber, car following by the Intelligent Driver Model, lane changes and pedestrian routing) are code that can be read and changed. The semantic labels, instance masks, boxes and depth of a frame are rendered from the same records as its image rather than estimated from it.

Recent work on world models separates the evolution of an explicit, persistent world state from the generation of observations<sup><a href="#ref-pwm">1</a></sup>. Valdrada is the explicit side of that division for the five boroughs of New York City: the same state can be observed through Omniverse, through the OpenUSD export in any USD renderer, through a generative model, or read as records with no renderer at all. [The world model](/explanation/world-model) and [the simulation core](/explanation/simulation-core) describe the state and its rules.

## One state, one renderer

![An Omniverse frame of the W 120th St and Amsterdam Ave intersection, sliced into RGB, semantic segmentation and depth](/img/home/hero_omniverse.jpg)

*The Omniverse renderer, one pose, three planes: RGB, the semantic palette and depth (colour-mapped here for display; the API returns metric depth). A live capture from `valdrada_omni/showcase.py`, view 3, 1280 × 720, cropped and sliced for this page.*

The Omniverse client is a headless Isaac Sim 4.5 process that opens a static block of the exported city as OpenUSD (or, opt-in, the whole city streamed as tile payloads) and answers the camera captures the core requests. A script changes nothing but the host and port it connects to; [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer) shows the one command and the one address. The client is measured rather than assumed: the numbers that passed and the ones that did not are in [Omniverse status and open risks](/explanation/omniverse-status-and-risks); the [renderers](/features/renderer-backends) page says which feature the core and the client each serve, and [Rendering clients and the alternatives](/explanation/rendering-clients) records the browser and Unreal clients this branch removed.

## Ground truth

![RGB, semantic segmentation, instance segmentation with visible and amodal boxes, and depth for one step at W 120th St and Amsterdam Ave](/img/home/sensors.jpg)

*One synchronous step at W 120th St and Amsterdam Ave: RGB, semantic segmentation in Cityscapes-compatible classes, instance segmentation with visible and amodal boxes, and metric depth.*

Each synchronous step can return RGB, semantic segmentation, instance segmentation with visible and amodal boxes, occlusion ratios and 3D poses, and metric depth. The labels are rendered from the same scene state as the image, so they need no annotation. The Python package writes COCO detection files directly, and the [tutorials](/tutorials/) go from a first connection to a recorded dataset.

```python
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=1 / 30))
lib = world.get_blueprint_library()
cameras = {kind: world.spawn_actor(lib.find(f"sensor.camera.{kind}"), pose)
           for kind in ("rgb", "depth", "semantic_segmentation")}
```

## Sim-to-real with world foundation models

![A drive up Amsterdam Avenue: the RGB frame, inverse depth, semantic segmentation in Cityscapes colours and an edge map](/img/home/controls.jpg)

*A drive up Amsterdam Avenue below West 120th Street, recorded through the Python API with the Unreal Engine 5 client this branch no longer ships: the RGB frame (top left), metric depth shown as inverse depth (top right), semantic segmentation in Cityscapes colours (bottom left) and an edge map computed from the RGB frame (bottom right), from one pose per step. 121 frames at 30 frames per second.*

Generative video models can take over the appearance of a simulated frame while the simulator keeps the geometry, the motion and the labels. NVIDIA's Cosmos 3 Sim-Transfer model generates photorealistic video conditioned on simulator-rendered depth, segmentation, edge or blur control videos and a text prompt<sup><a href="#ref-cosmos3">2</a></sup>, and the Cosmos-Transfer1 report notes that depth and segmentation are freely available from a computer-graphics simulator<sup><a href="#ref-ct1">3</a></sup>. Valdrada renders these channels from the same state as each RGB frame.

![The same drive through Cosmos3-Nano-Sim-Transfer: the Valdrada frame and the model's output conditioned on depth, segmentation and edges](/img/home/sim2real.jpg)

*The same drive through Cosmos3-Nano-Sim-Transfer: the Valdrada frame (top left) and the model's output conditioned on Valdrada's depth (top right), on its semantic segmentation (bottom left) and on edges computed from its RGB frame (bottom right). 121 frames at 30 frames per second and 832 × 480, four sampling steps, seed 2025; about one minute of generation per video on one NVIDIA RTX 6000 Ada GPU. The videos are on the [original project's site](https://mkturkcan.github.io/valdrada/).*

The generated videos follow the layout and motion of their controls, so the simulator's boxes, instance masks and depth label the generated frames to the extent that the frames follow their control. The controls constrain different parts of the image: the edge-conditioned video keeps the stone retaining wall on the left, which the depth-conditioned video turns into a building facade, and the segmentation-conditioned video adds a lane marking that the simulated road does not have.

### One drive, many appearances

A recorded drive fixes the controls; the caption sets the appearance. Depth carries the geometry and the motion but no lighting, so the light, the weather and the content of signs and billboards come from the model; the street, the buildings' masses and the traffic come from the simulation.

<div class="tgrid">

![Seventh Avenue through Times Square: Valdrada, edges in daylight, depth at blue hour, depth at night after rain](/img/home/cosmos_tsq.jpg)

![Park Avenue toward the Helmsley Building: Valdrada, edges in daylight, depth in snowfall, depth at golden hour](/img/home/cosmos_park.jpg)

</div>

*Left: Seventh Avenue through Times Square, driving south. Valdrada (top left); edges, daylight (top right); depth, blue hour (bottom left); depth, night after rain (bottom right). Right: Park Avenue toward the Helmsley Building, behind a taxi: Valdrada; edges, daylight; depth, snowfall; depth, golden hour.*

## How it works

![Public records, the compiled city, the real-time render and its ground truth for one block of Harlem](/img/home/pipeline.jpg)

*From public records to a frame and its ground truth, for one block of Harlem.*

The city is compiled from public records. Building footprints come from NYC Building Footprints and are joined to the tax-lot database (PLUTO) for floors, use and year of construction, and to the facade inspection filings for the wall material. Each building is classified into a facade typology and dressed procedurally: windows on the recorded floor count, cornices, storefronts, fire escapes, stoops and rooftop equipment. Streets come from the city's centreline database with their recorded widths, lane counts, directions and speed limits. They become carriageways, kerbs, crosswalks, lane paint, bus lanes, and the lane and sidewalk graphs that traffic and pedestrians move on. The [data section](/data/) lists every dataset with its ID, cache file and what we use from it.

## The five boroughs, streamed

![The buildings of the five boroughs shaded by height, with the tile grid and the streaming radii around a camera in Harlem](/img/home/coverage.jpg)

*The compiled city: buildings shaded by height, the tile grid and the streaming radii around a camera in Harlem.*

The compiled city holds the buildings of the five boroughs, 1,085,937 in 3,532 tiles of 512 m. The core streams the highest level of detail around the spectator for the simulation, and the export carries coarser far-field tiles beyond it. The Omniverse client's default stage is a 24-tile block plus its far skyline; its opt-in `--stream` mode loads the whole city as tile payloads round the cameras, and was driven at seven places in all five boroughs ([How the whole city loads in Omniverse](/explanation/omniverse-streaming), [World and coverage](/features/world-and-coverage)).

## Gallery

![Six frames from the simulator: Fifth Avenue, 125th Street, Times Square at night, Harlem brownstones, Williamsburg in the rain and Columbia's Low Library](/img/home/gallery.jpg)

*Fifth Avenue, 125th Street, Times Square at night, Harlem brownstones, Williamsburg in the rain and Columbia's Low Library.*

## Citation

Valdrada is developed and maintained by Mehmet Kerem Turkcan. If you use Valdrada, the compiled city or imagery rendered with it, please cite Valdrada itself ([citation page](/data/citation)):

```bibtex
@software{turkcan2026valdrada,
  author  = {Turkcan, Mehmet Kerem},
  title   = {{Valdrada}: a real-data, real-time digital twin of New York City},
  year    = {2026},
  version = {0.7.1},
  url     = {https://github.com/mkturkcan/valdrada}
}
```

## References

<ol class="vd-refs">
<li id="ref-pwm">Z.-H. Huang, G. Lin, J. Lin, Y.-C. Huang, R. Yu, M. Niu, S. Yang, Y.-L. Liu, Y.-Y. Chuang, K. Zhang and Z. Wang. Programmable World Model. arXiv:2609.10540, 2026.</li>
<li id="ref-cosmos3">NVIDIA. Cosmos3-Nano-Sim-Transfer, model card, 2026. <a href="https://huggingface.co/nvidia/Cosmos3-Nano-Sim-Transfer">huggingface.co/nvidia/Cosmos3-Nano-Sim-Transfer</a>.</li>
<li id="ref-ct1">NVIDIA. Cosmos-Transfer1: Conditional World Generation with Adaptive Multimodal Control. arXiv:2503.14492, 2025.</li>
</ol>

</div>
