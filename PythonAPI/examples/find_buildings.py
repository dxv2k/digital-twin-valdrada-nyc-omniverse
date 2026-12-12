"""Find buildings by what they are: hospitals, schools and police stations, then the ones next to a point.

Needs a core and nothing else: no renderer, no streamed tiles. The answers come from the building metadata sidecar (a tile's shard is read when a query reaches it).

    python find_buildings.py [--host 127.0.0.1] [--port 2000]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # run from a source checkout
import spatialtwin  # noqa: E402


def show(b):
    print(f"  {b.id:<9} {b.name or b.use:<34} {b.bldgclass} {b.address or '-':<28} {b.floors:>2} fl {b.height:5.1f} m")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2000)
    a = ap.parse_args()

    world = spatialtwin.Client(a.host, a.port).get_world()
    print(f"{len(world.get_buildings())} buildings in the tiles the core has loaded")

    for use in ("hospital", "police station", "school"):
        hits = world.get_buildings(use=use)
        print(f"{use}: {len(hits)}  {hits.count_by('use')}")
    print("hospitals:")
    for b in world.get_buildings(bldgclass="I1"):                 # exact PLUTO class: no 'hospital staff housing'
        show(b)

    # the spectator starts at W 120th St & Amsterdam Ave: what is closest to it?
    here = world.get_map().geolocation_to_location(40.80955, -73.95905)
    print("nearest to W 120th St & Amsterdam Ave:")
    for b in world.get_buildings(near=here, radius=60, limit=5):
        show(b)
        print(f"            {b.distance:.1f} m away, {b.use}, built {b.year or 'unknown'}")

    # a point inside a footprint names its building; a street names none
    sinai = world.get_building("1_-5:39")
    print("building at its own centroid:", world.get_building_at(sinai.location))
    print("building in the street:      ", world.get_building_at(here))


if __name__ == "__main__":
    main()
