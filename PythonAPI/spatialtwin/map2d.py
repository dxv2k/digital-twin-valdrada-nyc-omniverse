"""A 2D map of the city as an image, rasterised in pure Python from the map queries (no renderer, no third-party package).

    m = world.get_map()
    img = m.render_2d(center=Location(1024, 2939), radius=300, size=1024, labels=True)
    img.save_to_disk("map.png")
    img.legend                                   # {'hospital': (214, 48, 49), 'walk-up apartment building': (...), ...}
    u, v = img.world_to_pixel(Location(1050, 2950))

The layers, bottom to top: the roads (Map.get_road_segments: a polyline per segment, drawn as wide as the roadway, with a
casing), the junction discs (Map.get_junctions), the building footprints (World.get_buildings, filled with courtyards left
open and outlined), the street names. The image is square: `size` pixels cover 2 x `radius` metres on a side.
"""
from __future__ import annotations

import colorsys
import math
import zlib
from typing import Dict, List, Optional, Sequence, Tuple

from .geometry import Location
from .png import write_png

Color = Tuple[int, int, int]

BACKGROUND: Color = (236, 233, 226)
ROAD: Color = (255, 255, 255)
ROAD_CASING: Color = (150, 152, 158)
JUNCTION: Color = (255, 255, 255)
SIGNAL: Color = (255, 214, 102)
LABEL: Color = (40, 40, 48)
LABEL_HALO: Color = (255, 255, 255)

# Uses with a colour of their own, grouped by family: homes in oranges, shops and offices in blues, health in reds,
# schools and colleges in yellows, worship in purples, parks in greens, the city's own buildings in teals. A use not
# listed gets a hue from a checksum of its name, so a colour never depends on what else is in the picture.
_USE_COLORS: Dict[str, Color] = {
    "hospital": (214, 48, 49), "clinic": (232, 107, 107), "health facility": (232, 107, 107), "nursing home": (240, 140, 140),
    "adult care facility": (240, 140, 140), "asylum or home": (244, 170, 150), "hospital staff housing": (190, 90, 90),
    "public school": (246, 200, 40), "parochial school": (240, 214, 90), "private school": (240, 214, 90),
    "college or university": (232, 160, 20), "city university": (214, 140, 20), "educational facility": (244, 214, 120),
    "dormitory": (222, 184, 90), "library": (200, 160, 40), "theological seminary": (190, 140, 60),
    "church, synagogue or chapel": (140, 90, 190), "religious building": (170, 130, 210), "rectory": (190, 160, 220),
    "convent": (190, 160, 220),
    "walk-up apartment building": (232, 190, 140), "elevator apartment building": (214, 150, 105),
    "three-family walk-up": (240, 208, 160), "two-family house": (244, 222, 184), "one-family house": (248, 234, 208),
    "condominium unit": (206, 140, 120), "co-op apartment building": (196, 126, 100),
    "residence with stores or offices": (224, 168, 130), "single room occupancy residence": (236, 180, 150),
    "apartment hotel": (220, 160, 120), "hostel": (226, 176, 120), "hotel": (212, 130, 90),
    "store": (110, 160, 224), "office building": (86, 128, 196), "office building with commercial space": (100, 144, 208),
    "office building with apartments": (110, 150, 200), "bank": (70, 110, 180), "restaurant": (150, 190, 232),
    "department store": (130, 170, 230), "shopping center": (130, 170, 230), "professional building or funeral home": (120, 150, 200),
    "warehouse": (160, 160, 150), "factory": (140, 140, 130), "utility": (120, 130, 140), "garage or gas station": (150, 150, 160),
    "gas station": (150, 150, 160), "auto repair shop": (150, 150, 160), "parking garage": (176, 176, 190),
    "parking lot": (200, 200, 208), "transportation facility": (130, 140, 160),
    "park": (150, 200, 130), "playground": (170, 214, 130), "outdoor recreation": (160, 210, 140),
    "community garden": (140, 196, 120), "swimming pool": (120, 200, 220), "vacant land": (214, 220, 190),
    "vacant land (school site)": (214, 220, 190),
    "police station": (40, 70, 160), "fire station": (230, 90, 40), "government installation": (60, 150, 150),
    "post office": (70, 160, 170), "jail": (90, 100, 110), "community center": (90, 180, 150),
    "community center (YMCA, YWCA)": (90, 180, 150), "public assembly": (120, 180, 160), "museum": (100, 170, 140),
    "theater": (170, 90, 150), "lodge": (190, 140, 170),
}
_UNKNOWN: Color = (200, 200, 200)
_HEIGHT_BANDS = ((10, "< 10 m", (250, 236, 200)), (20, "10-20 m", (244, 200, 140)), (40, "20-40 m", (232, 150, 90)),
                 (80, "40-80 m", (200, 90, 70)), (1e9, ">= 80 m", (120, 40, 60)))


def _hash_color(name: str) -> Color:
    h = (zlib.crc32(name.encode("utf-8")) % 360) / 360.0
    r, g, b = colorsys.hsv_to_rgb(h, 0.45, 0.86)
    return (int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5))


def use_color(use: Optional[str]) -> Color:
    """The colour a building use is drawn in (the same in every picture): the table's, else a hue from the name."""
    if not use:
        return _UNKNOWN
    return _USE_COLORS.get(use) or _hash_color(use)


# ----------------------------------------------------------------------------------------------------------- the font
# A 5 x 7 pixel font for street names (the city's names are upper case): rows of '#' and '.', '/' between rows.
_FONT_ROWS = {
    "A": ".###./#...#/#...#/#####/#...#/#...#/#...#", "B": "####./#...#/#...#/####./#...#/#...#/####.",
    "C": ".###./#...#/#..../#..../#..../#...#/.###.", "D": "####./#...#/#...#/#...#/#...#/#...#/####.",
    "E": "#####/#..../#..../####./#..../#..../#####", "F": "#####/#..../#..../####./#..../#..../#....",
    "G": ".###./#...#/#..../#.###/#...#/#...#/.###.", "H": "#...#/#...#/#...#/#####/#...#/#...#/#...#",
    "I": ".###./..#../..#../..#../..#../..#../.###.", "J": "..###/...#./...#./...#./...#./#..#./.##..",
    "K": "#...#/#..#./#.#../##.../#.#../#..#./#...#", "L": "#..../#..../#..../#..../#..../#..../#####",
    "M": "#...#/##.##/#.#.#/#.#.#/#...#/#...#/#...#", "N": "#...#/##..#/#.#.#/#..##/#...#/#...#/#...#",
    "O": ".###./#...#/#...#/#...#/#...#/#...#/.###.", "P": "####./#...#/#...#/####./#..../#..../#....",
    "Q": ".###./#...#/#...#/#...#/#.#.#/#..#./.##.#", "R": "####./#...#/#...#/####./#.#../#..#./#...#",
    "S": ".####/#..../#..../.###./....#/....#/####.", "T": "#####/..#../..#../..#../..#../..#../..#..",
    "U": "#...#/#...#/#...#/#...#/#...#/#...#/.###.", "V": "#...#/#...#/#...#/#...#/#...#/.#.#./..#..",
    "W": "#...#/#...#/#...#/#.#.#/#.#.#/##.##/#...#", "X": "#...#/#...#/.#.#./..#../.#.#./#...#/#...#",
    "Y": "#...#/#...#/.#.#./..#../..#../..#../..#..", "Z": "#####/....#/...#./..#../.#.../#..../#####",
    "0": ".###./#...#/#..##/#.#.#/##..#/#...#/.###.", "1": "..#../.##../..#../..#../..#../..#../.###.",
    "2": ".###./#...#/....#/...#./..#../.#.../#####", "3": ".###./#...#/....#/..##./....#/#...#/.###.",
    "4": "...#./..##./.#.#./#..#./#####/...#./...#.", "5": "#####/#..../####./....#/....#/#...#/.###.",
    "6": "..##./.#.../#..../####./#...#/#...#/.###.", "7": "#####/....#/...#./..#../.#.../.#.../.#...",
    "8": ".###./#...#/#...#/.###./#...#/#...#/.###.", "9": ".###./#...#/#...#/.####/....#/...#./.##..",
    " ": "...../...../...../...../...../...../.....", ".": "...../...../...../...../...../.##../.##..",
    "-": "...../...../...../#####/...../...../.....", "'": ".##../..#../.#.../...../...../...../.....",
    "&": ".##../#..#./#.#../.#.../#.#.#/#..#./.##.#", "/": "....#/....#/...#./..#../.#.../#..../#....",
}
_GLYPHS: Dict[str, List[str]] = {c: r.split("/") for c, r in _FONT_ROWS.items()}


def _text_bitmap(text: str) -> List[List[int]]:
    """The text as rows of 0/1, 5 x 7 glyphs with a one-pixel gap; characters the font lacks are dropped."""
    rows = [[] for _ in range(7)]
    for ch in text.upper():
        g = _GLYPHS.get(ch)
        if g is None:
            continue
        if rows[0]:
            for r in rows:
                r.append(0)
        for y in range(7):
            rows[y].extend(1 if c == "#" else 0 for c in g[y])
    return rows


# ------------------------------------------------------------------------------------------------------------ canvas
class _Canvas:
    def __init__(self, w: int, h: int, color: Color):
        self.w, self.h = w, h
        self.buf = bytearray(bytes(color)) * (w * h)

    def fill_poly(self, rings: Sequence[Sequence[Tuple[float, float]]], color: Color) -> None:
        """Even-odd scanline fill of rings (a hole is a ring inside the outer one) in pixel coordinates: a pixel is set
        when its centre (u + 0.5, v + 0.5) is inside."""
        W, H = self.w, self.h
        ymin = min(p[1] for r in rings for p in r)
        ymax = max(p[1] for r in rings for p in r)
        r0, r1 = max(0, math.ceil(ymin - 0.5)), min(H - 1, math.ceil(ymax - 0.5) - 1)
        if r1 < r0:
            return
        rows: List[List[float]] = [[] for _ in range(r1 - r0 + 1)]
        for ring in rings:
            x0, y0 = ring[-1]
            for x1, y1 in ring:
                if y0 != y1:
                    if y0 < y1:
                        ya, yb, xa, xb = y0, y1, x0, x1
                    else:
                        ya, yb, xa, xb = y1, y0, x1, x0
                    ra, rb = max(r0, math.ceil(ya - 0.5)), min(r1, math.ceil(yb - 0.5) - 1)
                    if ra <= rb:
                        slope = (xb - xa) / (yb - ya)
                        for r in range(ra, rb + 1):
                            rows[r - r0].append(xa + (r + 0.5 - ya) * slope)
                x0, y0 = x1, y1
        px, buf = bytes(color), self.buf
        for i, xs in enumerate(rows):
            if len(xs) < 2:
                continue
            xs.sort()
            base = (r0 + i) * W * 3
            for k in range(0, len(xs) - 1, 2):
                a, b = max(0, math.ceil(xs[k] - 0.5)), min(W, math.ceil(xs[k + 1] - 0.5))
                if b > a:
                    buf[base + 3 * a:base + 3 * b] = px * (b - a)

    def disc(self, cx: float, cy: float, r: float, color: Color) -> None:
        W, H = self.w, self.h
        r0, r1 = max(0, math.ceil(cy - r - 0.5)), min(H - 1, math.floor(cy + r - 0.5))
        px, buf = bytes(color), self.buf
        for row in range(r0, r1 + 1):
            dy = row + 0.5 - cy
            s = r * r - dy * dy
            if s < 0:
                continue
            half = math.sqrt(s)
            a, b = max(0, math.ceil(cx - half - 0.5)), min(W, math.ceil(cx + half - 0.5))
            if b > a:
                o = row * W * 3
                buf[o + 3 * a:o + 3 * b] = px * (b - a)

    def thick(self, pts: Sequence[Tuple[float, float]], width: float, color: Color) -> None:
        """A polyline `width` pixels wide with round joins and caps."""
        hw = width / 2.0
        W, H = self.w, self.h
        for x, y in pts:
            if -hw <= x <= W + hw and -hw <= y <= H + hw:
                self.disc(x, y, hw, color)
        for i in range(1, len(pts)):
            ax, ay = pts[i - 1]
            bx, by = pts[i]
            if max(ax, bx) < -hw or min(ax, bx) > W + hw or max(ay, by) < -hw or min(ay, by) > H + hw:
                continue
            dx, dy = bx - ax, by - ay
            ln = math.hypot(dx, dy)
            if ln < 1e-9:
                continue
            nx, ny = -dy / ln * hw, dx / ln * hw
            self.fill_poly([[(ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny)]], color)

    def line(self, ring: Sequence[Tuple[float, float]], color: Color) -> None:
        """A closed ring as a one-pixel outline."""
        W, H, buf = self.w, self.h, self.buf
        px = bytes(color)
        x0, y0 = ring[-1]
        for x1, y1 in ring:
            # clip the edge to the image first (Liang-Barsky): a footprint far outside costs nothing
            t0, t1 = 0.0, 1.0
            dx, dy = x1 - x0, y1 - y0
            for p, q in ((-dx, x0), (dx, W - 1e-6 - x0), (-dy, y0), (dy, H - 1e-6 - y0)):
                if p == 0:
                    if q < 0:
                        t0, t1 = 1.0, 0.0
                        break
                else:
                    r = q / p
                    if p < 0:
                        t0 = max(t0, r)
                    else:
                        t1 = min(t1, r)
                if t0 > t1:
                    break
            if t0 <= t1:
                ax, ay, bx, by = x0 + dx * t0, y0 + dy * t0, x0 + dx * t1, y0 + dy * t1
                n = int(max(abs(bx - ax), abs(by - ay))) + 1
                for i in range(n + 1):
                    t = i / n
                    u, v = int(ax + (bx - ax) * t), int(ay + (by - ay) * t)
                    if 0 <= u < W and 0 <= v < H:
                        o = (v * W + u) * 3
                        buf[o:o + 3] = px
            x0, y0 = x1, y1

    def text(self, bitmap: List[List[int]], cx: float, cy: float, angle: float, scale: int, color: Color, halo: Color) -> Tuple[int, int, int, int]:
        """Draw a text bitmap centred on (cx, cy), turned by `angle` (radians, counter-clockwise on the screen, i.e. the
        text runs along (cos, -sin) in pixel coordinates), each bitmap pixel `scale` pixels wide, with a one-pixel halo.
        Returns the pixel box (u0, v0, u1, v1) it covers."""
        th, tw = len(bitmap), len(bitmap[0])
        ca, sa = math.cos(angle), math.sin(angle)
        hw, hh = tw * scale / 2.0, th * scale / 2.0
        ext_x = abs(ca) * hw + abs(sa) * hh + 2
        ext_y = abs(sa) * hw + abs(ca) * hh + 2
        u0, u1 = int(cx - ext_x), int(cx + ext_x) + 1
        v0, v1 = int(cy - ext_y), int(cy + ext_y) + 1
        ink = set()
        for v in range(v0, v1):
            for u in range(u0, u1):
                dx, dy = u + 0.5 - cx, v + 0.5 - cy
                tx = (dx * ca - dy * sa) / scale + tw / 2.0       # screen -> text frame (x along the text, y down)
                ty = (dx * sa + dy * ca) / scale + th / 2.0
                ix, iy = int(math.floor(tx)), int(math.floor(ty))
                if 0 <= ix < tw and 0 <= iy < th and bitmap[iy][ix]:
                    ink.add((u, v))
        W, H, buf = self.w, self.h, self.buf
        for col, pts in ((halo, {(u + a, v + b) for u, v in ink for a in (-1, 0, 1) for b in (-1, 0, 1)}), (color, ink)):
            px = bytes(col)
            for u, v in pts:
                if 0 <= u < W and 0 <= v < H:
                    o = (v * W + u) * 3
                    buf[o:o + 3] = px
        return (u0 - 1, v0 - 1, u1 + 1, v1 + 1)


# ----------------------------------------------------------------------------------------------------------- the image
class Map2D:
    """A rendered 2D map: `width` x `height` pixels (always `size` x `size`), `pixels` the RGB bytes (a bytearray: yours to
    draw on), top row first.

    The image covers the square of 2 x `radius` metres round `center` (ENU, metres); `scale` is metres per pixel.
    north_up=True (the default): north is the top of the image and east the right. north_up=False: the rows run the
    other way, image row = world y (north at the bottom; a mirror image, for code that treats pixels as (x, y)).
    `legend` maps what the colours of the buildings mean (a use, a land-use name or a height band) to the colour, for the
    ones drawn, most numerous first. The other colours are the attributes background, road, road_casing, junction,
    signal (a signalized junction) and label."""

    background, road, road_casing, junction, signal, label = BACKGROUND, ROAD, ROAD_CASING, JUNCTION, SIGNAL, LABEL

    def __init__(self, width: int, height: int, pixels: bytearray, center: Location, radius: float, north_up: bool,
                 legend: Dict[str, Color], color_by: str):
        self.width, self.height, self.pixels = width, height, pixels
        self.center, self.radius, self.north_up = center, radius, north_up
        self.scale: float = 2.0 * radius / width
        self.legend, self.color_by = legend, color_by

    def __repr__(self):
        return f"Map2D({self.width}x{self.height}, {self.scale:.3f} m/px, center={self.center!r}, {len(self.legend)} legend entries)"

    def world_to_pixel(self, location) -> Tuple[float, float]:
        """(u, v) of the point's (x, y) in the image, u to the right, v down; pixel (i, j) covers [i, i+1) x [j, j+1).
        Points outside the image give values outside [0, width) x [0, height)."""
        x, y = (location.x, location.y) if hasattr(location, "x") else (location[0], location[1])
        u = (x - (self.center.x - self.radius)) / self.scale
        v = ((self.center.y + self.radius) - y) / self.scale if self.north_up else (y - (self.center.y - self.radius)) / self.scale
        return u, v

    def pixel_to_world(self, u: float, v: float) -> Location:
        """The Location (x, y, at the centre's z) at image position (u, v): the inverse of world_to_pixel."""
        x = self.center.x - self.radius + u * self.scale
        y = self.center.y + self.radius - v * self.scale if self.north_up else self.center.y - self.radius + v * self.scale
        return Location(x, y, self.center.z)

    def get_pixel(self, u: int, v: int) -> Color:
        """The (r, g, b) of pixel (u, v)."""
        if not (0 <= u < self.width and 0 <= v < self.height):
            raise IndexError(f"pixel ({u}, {v}) is outside the {self.width} x {self.height} image")
        o = (v * self.width + u) * 3
        return (self.pixels[o], self.pixels[o + 1], self.pixels[o + 2])

    def save_to_disk(self, path: str) -> str:
        """Write the image as an RGB PNG (spatialtwin.png, no PIL); returns the path."""
        return write_png(path, self.width, self.height, self.pixels, channels=3)

    def to_numpy(self):
        """The image as a (height, width, 3) uint8 array. Needs numpy (ImportError without it)."""
        import numpy as np
        return np.frombuffer(self.pixels, dtype=np.uint8).reshape(self.height, self.width, 3)


# --------------------------------------------------------------------------------------------------------- the render
def _building_key(b, color_by: str) -> Tuple[str, Color]:
    if color_by == "use":
        k = b.use or "unknown"
        return k, use_color(b.use)
    if color_by == "landuse":
        k = b.landuse_label or "unknown"
        return k, use_color(k) if b.landuse_label else _UNKNOWN
    for hi, label, col in _HEIGHT_BANDS:      # 'height'
        if b.height < hi:
            return label, col
    raise AssertionError("unreachable")


def _place_labels(canvas: _Canvas, segs, to_px, size: int) -> None:
    """Street names along the streets: for each name its longest segments that are long enough for the text, at most two
    well apart, no two labels overlapping; the text turned to the street's direction, never upside down."""
    scale = max(1, round(size / 512))
    by_name: Dict[str, list] = {}
    for s in segs:
        if s.name and s.polyline:
            by_name.setdefault(s.name, []).append(s)
    placed: List[Tuple[int, int, int, int]] = []
    marks: List[Tuple[str, float, float]] = []
    for name in sorted(by_name, key=lambda n: -sum(s.length for s in by_name[n])):
        bm = _text_bitmap(name)
        if not bm[0]:
            continue
        tw = len(bm[0]) * scale
        for s in sorted(by_name[name], key=lambda s: -s.length):
            pts = [to_px(p) for p in s.polyline]
            half = sum(math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]) for i in range(1, len(pts))) / 2.0
            if half * 2 < tw * 1.15:
                continue
            acc, cx, cy, ang = 0.0, pts[0][0], pts[0][1], 0.0
            for i in range(1, len(pts)):
                seg = math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
                if acc + seg >= half and seg > 0:
                    t = (half - acc) / seg
                    cx, cy = pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * t, pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * t
                    ang = math.atan2(-(pts[i][1] - pts[i - 1][1]), pts[i][0] - pts[i - 1][0])
                    break
                acc += seg
            if ang > math.pi / 2:
                ang -= math.pi
            elif ang <= -math.pi / 2:
                ang += math.pi
            hw, hh = tw / 2.0, len(bm) * scale / 2.0
            ex, ey = abs(math.cos(ang)) * hw + abs(math.sin(ang)) * hh, abs(math.sin(ang)) * hw + abs(math.cos(ang)) * hh
            if cx - ex < 2 or cy - ey < 2 or cx + ex > size - 2 or cy + ey > size - 2:
                continue
            box = (cx - ex - 3, cy - ey - 3, cx + ex + 3, cy + ey + 3)
            if any(box[0] < p[2] and box[2] > p[0] and box[1] < p[3] and box[3] > p[1] for p in placed):
                continue
            if any(m[0] == name and math.hypot(m[1] - cx, m[2] - cy) < size * 0.3 for m in marks):
                continue
            canvas.text(bm, cx, cy, ang, scale, LABEL, LABEL_HALO)
            placed.append(box)
            marks.append((name, cx, cy))
            if sum(1 for m in marks if m[0] == name) >= 2:
                break


def render_2d(m, center, radius: float, size: int, *, buildings: bool = True, color_by: str = "use", roads: bool = True,
              junctions: bool = True, labels: bool = False, north_up: bool = True) -> Map2D:
    """Map.render_2d (see there); `m` is the Map."""
    if isinstance(size, bool) or not isinstance(size, int) or not 16 <= size <= 8192:
        raise ValueError("size must be an integer from 16 to 8192")
    if not isinstance(radius, (int, float)) or isinstance(radius, bool) or not 1.0 <= radius <= 50000.0:
        raise ValueError("radius must be a number from 1 to 50000 metres")
    if color_by not in ("use", "landuse", "height"):
        raise ValueError("color_by must be 'use', 'landuse' or 'height'")
    world = m._world
    if center is None:
        center = world.get_spectator().get_location()
    elif not isinstance(center, Location):
        center = Location(*(center if not hasattr(center, "x") else (center.x, center.y, getattr(center, "z", 0.0))))
    if not all(math.isfinite(v) for v in (center.x, center.y, center.z)):
        raise ValueError("center must have finite coordinates")
    radius = float(radius)
    canvas = _Canvas(size, size, BACKGROUND)
    img = Map2D(size, size, bytearray(), center, radius, bool(north_up), {}, color_by)
    to_px = lambda p: img.world_to_pixel(p)  # noqa: E731
    reach = radius * math.sqrt(2.0) + 1.0   # the window's corners
    segs = []
    if roads or labels or junctions:
        segs = m.get_road_segments(center, reach + 20.0)
    if roads:
        px_per_m = 1.0 / img.scale
        drawn = [(s, [to_px(p) for p in s.polyline], max(1.5, s.width * px_per_m)) for s in segs if len(s.polyline) >= 2]
        for s, pts, w in drawn:
            canvas.thick(pts, w + 2.0, ROAD_CASING)
        for s, pts, w in drawn:
            canvas.thick(pts, w, ROAD)
    if junctions:
        wide: Dict[str, float] = {}
        for s in segs:
            for j in (s.junction_a, s.junction_b):
                if j is not None:
                    wide[j] = max(wide.get(j, 0.0), s.width)
        for j in m.get_junctions(center, reach + 20.0):
            u, v = to_px(j.location)
            r = max(2.0, wide.get(j.id, 8.0) / 2.0 / img.scale)
            if -r <= u <= size + r and -r <= v <= size + r:
                canvas.disc(u, v, r, SIGNAL if j.signalized else JUNCTION)
    legend: Dict[str, Color] = {}
    if buildings:
        counts: Dict[str, int] = {}
        todo = []
        for b in world.get_buildings(near=center, radius=reach, footprint=True):
            if not b.footprint or len(b.footprint) < 3:
                continue
            key, col = _building_key(b, color_by)
            rings = [[to_px(p) for p in b.footprint]] + [[to_px(p) for p in h] for h in (b.holes or ()) if len(h) >= 3]
            us = [p[0] for p in rings[0]]
            vs = [p[1] for p in rings[0]]
            if max(us) < 0 or min(us) > size or max(vs) < 0 or min(vs) > size:
                continue
            counts[key] = counts.get(key, 0) + 1
            legend[key] = col
            todo.append((b.area, rings, col))
        todo.sort(key=lambda t: -t[0])          # the big footprints first: a building inside another stays visible
        for _, rings, col in todo:
            canvas.fill_poly(rings, col)
            edge = (int(col[0] * 0.6), int(col[1] * 0.6), int(col[2] * 0.6))
            for ring in rings:
                canvas.line(ring, edge)
        legend = {k: legend[k] for k in sorted(legend, key=lambda k: (-counts[k], k))}
    if labels:
        _place_labels(canvas, segs, to_px, size)
    img.pixels = canvas.buf
    img.legend = legend
    return img
