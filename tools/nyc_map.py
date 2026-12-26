"""The voxels of a NYC scenario from above beside a picture of the same area of our USD city.

    tools/isaac.sh -m tools.nyc_map render nyc_small_high out/nyc-map/nyc_small.png      # Isaac Sim: straight down
    uv run python -m tools.nyc_map draw nyc_small out/nyc-map/nyc_small.png docs/spatialos/reports/nyc_map_small.jpg
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np

from spatialos.config import grid_of, load_config, rng_stream

HEIGHT_M = 20_000.0          # the camera is this high: rays are within 1.5 degrees of vertical over 1 km


def render(city, path: Path, pixels: int) -> None:
    """The grid's area seen from straight above, north up."""
    from PIL import Image

    sx, sy, _ = (float(v) for v in city.cfg["grid"]["world_size_m"])
    city.resize(pixels, pixels)
    fov = math.degrees(2 * math.atan(0.5 * sy / HEIGHT_M))
    city.set_camera((0.5 * sx, 0.5 * sy, HEIGHT_M), (0.5 * sx, 0.5 * sy, 0.0), fov, up=(0.0, 1.0, 0.0))
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(city.capture(8)[0]).save(path)


def draw(scenario: str, picture: Path, out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from PIL import Image

    from spatialos.world.city import load_or_generate_city, place_pads
    from spatialos.world.stub import StubWorld

    cfg = load_config(scenario)
    grid = grid_of(cfg)
    static = load_or_generate_city(cfg, grid, rng_stream(1, "city"))
    pads = place_pads(cfg, grid, static, rng_stream(1, "pads"))
    towers = np.array([p for _, p, _ in StubWorld(cfg, grid, static).towers()])
    with np.load(cfg["city"]["static_occupancy"]) as z:
        top, land = z["top_m"], z["land"]
    sx, sy, _ = grid.size_m
    edges = [0, 10, 30, 50, 70, 90, 110, 200, 300, 400, 500]
    shown = np.where(top > 0, top, np.nan)
    colors = plt.get_cmap("turbo")(np.linspace(0.05, 0.98, len(edges) - 1))
    fig, (a, b) = plt.subplots(1, 2, figsize=(19, 9.4), constrained_layout=True)
    a.imshow(Image.open(picture), extent=(0, sx, 0, sy))
    a.set_title("USD city in Isaac Sim, from above")
    b.imshow(np.where(land, 0.86, 0.6).T, origin="lower", extent=(0, sx, 0, sy), cmap="gray", vmin=0, vmax=1)
    im = b.imshow(shown.T, origin="lower", extent=(0, sx, 0, sy), cmap=ListedColormap(colors), norm=BoundaryNorm(edges, len(colors)))
    size = 60 if sx <= 1000 else 9 if sx <= 4000 else 1
    b.scatter(pads[:, 0], pads[:, 1], s=size, c="white", edgecolors="black", linewidths=0.8 if sx <= 4000 else 0.2, label=f"{len(pads)} pads (seed 1)")
    b.scatter(towers[:, 0], towers[:, 1], s=2.5 * size + 10, marker="^", c="magenta", edgecolors="black", linewidths=0.6, label=f"{len(towers)} radar towers")
    b.set_title(f"static_occupancy.npz, {scenario}: {grid.nx} × {grid.ny} × {grid.nz}, {static.sum():,} static voxels")
    b.legend(loc="lower left")
    fig.colorbar(im, ax=b, label="highest building in the cell (m)", shrink=0.9)
    for ax in (a, b):
        ax.set_xlabel("x east (m)")
        ax.set_ylabel("y north (m)")
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=75)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("step", choices=["render", "draw"])
    p.add_argument("scenario")
    p.add_argument("picture", type=Path)
    p.add_argument("out", type=Path, nargs="?")
    p.add_argument("--pixels", type=int, default=1400)
    args = p.parse_args()
    if args.step == "draw":
        draw(args.scenario, args.picture, args.out)
        return 0
    from spatialos.isaac.bridge import KitCity

    city = KitCity(load_config(args.scenario), width=args.pixels, height=args.pixels)
    city.open(context_m=0.0)
    render(city, args.picture, args.pixels)
    city.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
