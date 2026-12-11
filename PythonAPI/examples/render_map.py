"""Draw a 2D map of the streets and buildings round W 120th St & Amsterdam Ave: the road graph, building footprints coloured by
use, street names. No renderer and no third-party package: the core's map queries, rasterised in pure Python.

    python render_map.py [--host 127.0.0.1] [--port 2000] [--out map.png] [--radius 300] [--size 1024] [--color-by use]
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # run from a source checkout
import spatialtwin  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2000)
    ap.add_argument("--out", default="map.png")
    ap.add_argument("--radius", type=float, default=300.0, help="half the side of the square window, metres")
    ap.add_argument("--size", type=int, default=1024, help="pixels per side")
    ap.add_argument("--color-by", default="use", choices=("use", "landuse", "height"))
    a = ap.parse_args()

    world = spatialtwin.Client(a.host, a.port).get_world()
    m = world.get_map()
    here = m.geolocation_to_location(40.80955, -73.95905)                 # W 120th St & Amsterdam Ave
    print(f"{len(m.get_road_segments())} road segments, {len(m.get_street_names())} streets in the loaded graph")
    j = m.get_junctions(here, 60.0)[0]                                    # nearest first
    print(f"nearest junction: {' & '.join(j.names)} at {j.location}")

    t = time.time()
    img = m.render_2d(here, a.radius, a.size, color_by=a.color_by, labels=True)
    print(f"rendered {img.width}x{img.height} px, {img.scale:.2f} m/px, in {time.time() - t:.2f} s")
    print(f"wrote {img.save_to_disk(a.out)}")

    print(f"legend ({a.color_by}):")
    for name, (r, g, b) in img.legend.items():
        print(f"  #{r:02x}{g:02x}{b:02x}  {name}")
    u, v = img.world_to_pixel(here)                                       # the start is the image centre
    print(f"W 120th & Amsterdam is pixel ({u:.0f}, {v:.0f}); pixel (0, 0) is {img.pixel_to_world(0, 0)}")


if __name__ == "__main__":
    main()
