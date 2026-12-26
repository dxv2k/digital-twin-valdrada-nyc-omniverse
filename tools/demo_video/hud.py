"""2D overlay on a rendered frame: text, counter cards, callouts (Pillow). `Hud` is the night design of render.py and
nyc.py, `DayHud` the daylight one of the two-tier film."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = Path(__file__).resolve().parents[2] / "data/fonts"
WHITE, DIM, RED, AMBER, CYAN = (238, 243, 250), (156, 172, 194), (255, 82, 82), (255, 184, 64), (104, 214, 255)
PANEL = (9, 14, 24, 205)


@lru_cache(maxsize=None)
def font(size: int, weight: int = 500) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONTS / f"Inter-{weight}.ttf"), size)
    return f


class Hud:
    def __init__(self, frame: np.ndarray) -> None:
        self.image = Image.fromarray(frame)
        self.d = ImageDraw.Draw(self.image, "RGBA")
        self.w, self.h = self.image.size
        self._labels: list[tuple[float, float, float, float]] = []
        self._callouts: list[tuple] = []

    def array(self) -> np.ndarray:
        """The finished picture: leader lines first, so that none crosses a label."""
        for (x0, y0, x1, y1), (px, py), _, color, alpha, _ in self._callouts:
            self.d.line((px, py, min(max(px, x0), x1), min(max(py, y0), y1)), fill=(*color, int(255 * alpha)), width=2)
        for rect, _, lines, color, alpha, size in self._callouts:
            self.d.rounded_rectangle(rect, 7, fill=(9, 14, 24, int(225 * alpha)), outline=(*color, int(255 * alpha)), width=2)
            for i, s in enumerate(lines):
                self.text((rect[0] + rect[2]) / 2, rect[1] + 5 + (size + 6) * (i + 0.5), s, size, 600,
                          color if i == 0 else WHITE, "mm", alpha)
        return np.asarray(self.image)

    def text(self, x, y, s, size=28, weight=500, color=WHITE, anchor="la", alpha=1.0) -> float:
        """Draws and returns the width."""
        f = font(size, weight)
        self.d.text((x, y), s, font=f, fill=(*color, int(255 * alpha)), anchor=anchor)
        return f.getlength(s)

    def clock(self, right, y, t, speed) -> None:
        """Simulation time and playback speed."""
        self.panel(right - 300, y, right, y + 68, (*PANEL[:3], 255))
        self.text(right - 276, y + 46, f"t = {t:,.0f} s", 32, 600, WHITE, "ls")
        self.text(right - 24, y + 46, speed, 32, 600, CYAN, "rs")

    def panel(self, x0, y0, x1, y1, fill=PANEL, radius=12) -> None:
        self.d.rounded_rectangle((x0, y0, x1, y1), radius, fill=fill)

    def title(self, margin, y, head, sub, color=WHITE, right=False) -> None:
        w = max(font(46, 700).getlength(head), font(24, 500).getlength(sub))
        x = self.w - margin - w - 48 if right else margin
        self.panel(x, y, x + w + 48, y + 112)
        self.text(x + 24, y + 14, head, 46, 700, color)
        self.text(x + 24, y + 72, sub, 24, 500, DIM)

    def cards(self, x, y, items, width=220) -> None:
        """items: (label, value text, colour); a row of counters."""
        self.panel(x, y, x + width * len(items), y + 128)
        self.block((x, y, x + width * len(items), y + 128))
        for i, (label, value, color) in enumerate(items):
            cx = x + width * (i + 0.5)
            self.text(cx, y + 78, value, 62, 700, color, "ms")
            self.text(cx, y + 110, label, 23, 500, DIM, "ms")
            if i:
                self.d.line((x + width * i, y + 24, x + width * i, y + 104), fill=(255, 255, 255, 36), width=1)

    def legend(self, right, bottom, items) -> None:
        """items: (kind, colour, text); kind is "ring", "fill" or "none"."""
        size, row = 23, 34
        w = max(font(size).getlength(t) for _, _, t in items) + 80
        y0 = bottom - row * len(items) - 20
        self.panel(right - w, y0, right, bottom)
        self.block((right - w, y0, right, bottom))
        for i, (kind, color, text) in enumerate(items):
            y = y0 + 10 + row * (i + 0.5)
            x = right - w + 30
            if kind == "ring":
                self.d.ellipse((x - 10, y - 10, x + 10, y + 10), outline=color, width=3)
            elif kind == "fill":
                self.d.rounded_rectangle((x - 12, y - 9, x + 12, y + 9), 3, fill=(*color, 120), outline=color, width=2)
            elif kind == "disc":
                self.d.ellipse((x - 7, y - 7, x + 7, y + 7), fill=color)
            self.text(x + 28, y, text, size, 500, WHITE, "lm")

    def callout(self, at, lines, color, alpha=1.0, size=23, dx=0, dy=-58) -> None:
        """A label with a leader line to a point of the picture; moved up while it covers an earlier label."""
        px, py = at
        widths = [font(size, 600).getlength(s) for s in lines]
        w, h = max(widths) + 22, len(lines) * (size + 6) + 10
        x0 = min(max(px + dx - w / 2, 12), self.w - w - 12)
        y0 = max(py + dy - h, 12)
        for _ in range(12):
            hit = next((r for r in self._labels if x0 < r[2] and x0 + w > r[0] and y0 < r[3] and y0 + h > r[1]), None)
            if hit is None:
                break
            y0 = hit[1] - h - 6
        if y0 < 0:
            return
        self._labels.append((x0, y0, x0 + w, y0 + h))
        self._callouts.append(((x0, y0, x0 + w, y0 + h), at, lines, color, alpha, size))

    def block(self, *rects) -> None:
        """Areas callouts must keep out of."""
        self._labels += rects


# ---- the daylight design: white cards, dark text, one colour per drone class

BLUE, ORANGE = (30, 110, 235), (240, 120, 20)          # small drones, big drones
GREEN, REFUSED = (14, 138, 76), (208, 36, 46)
VIOLET, WARN = (118, 66, 196), (184, 112, 0)           # weather
INK, GREY, FAINT, CARD = (18, 24, 36), (86, 96, 114), (222, 226, 233), (252, 253, 255)
STATES = ("registered", "requested", "granted", "flying", "landed")
# DejaVu Sans Mono (Bitstream Vera licence) where the machine has it, else Inter
_MONO = Path("/usr/share/fonts/truetype/dejavu")
_MARGIN = 28                                            # room for the shadow around a card


def rgb01(color) -> np.ndarray:
    """A colour of this module as the floats gl.py takes."""
    return np.array(color, dtype=np.float32) / 255.0


@lru_cache(maxsize=None)
def mono(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    path = _MONO / ("DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf")
    return ImageFont.truetype(str(path), size) if path.exists() else font(size, 700 if bold else 500)


@lru_cache(maxsize=64)
def _card_base(w: int, h: int, radius: int) -> Image.Image:
    m = _MARGIN
    mask = Image.new("L", (w + 2 * m, h + 2 * m))
    ImageDraw.Draw(mask).rounded_rectangle((m, m + 6, m + w, m + h + 6), radius, fill=84)
    out = Image.new("RGBA", mask.size, (10, 16, 30, 0))
    out.putalpha(mask.filter(ImageFilter.GaussianBlur(9)))
    card = Image.new("RGBA", mask.size)
    ImageDraw.Draw(card).rounded_rectangle((m, m, m + w, m + h), radius, fill=(*CARD, 246))
    return Image.alpha_composite(out, card)


def _fade(color, a: float) -> tuple:
    """`color` on a card at strength `a`: cards are opaque, so a fade is a mix with their white."""
    return tuple(int(c * a + bg * (1 - a)) for c, bg in zip(color, CARD))


class Card:
    """A white card being drawn; coordinates are relative to its top left corner."""

    def __init__(self, w: int, h: int, radius: int = 16) -> None:
        self.w, self.h = w, h
        self.image = _card_base(w, h, radius).copy()
        self.d = ImageDraw.Draw(self.image)

    def text(self, x, y, s, size=24, weight=500, color=INK, anchor="la", face=None) -> None:
        self.d.text((x + _MARGIN, y + _MARGIN), s, font=face or font(size, weight), fill=color, anchor=anchor)

    def rect(self, x0, y0, x1, y1, radius=0, fill=None, outline=None, width=1) -> None:
        m = _MARGIN
        self.d.rounded_rectangle((x0 + m, y0 + m, x1 + m, y1 + m), radius, fill=fill, outline=outline, width=width)

    def line(self, x0, y0, x1, y1, fill=FAINT, width=2) -> None:
        m = _MARGIN
        self.d.line((x0 + m, y0 + m, x1 + m, y1 + m), fill=fill, width=width)

    def dot(self, x, y, r, fill=None, outline=None, width=3) -> None:
        m = _MARGIN
        self.d.ellipse((x - r + m, y - r + m, x + r + m, y + r + m), fill=fill, outline=outline, width=width)


def _width(s: str, size: int, weight: int = 500) -> float:
    return font(size, weight).getlength(s)


def _crosses(a, b, rects) -> bool:
    """Does the segment a-b pass through one of the rectangles."""
    t = np.linspace(0.0, 1.0, 48)[:, None]
    x, y = (np.asarray(a) + t * (np.asarray(b) - np.asarray(a))).T
    return any(((x > x0) & (x < x1) & (y > y0) & (y < y1)).any() for x0, y0, x1, y1 in rects)


class DayHud(Hud):
    """One frame of the daylight film. Every component takes its position and an `alpha`, returns its rectangle
    (x0, y0, x1, y1) and keeps labels out of it. `array()` gives the finished picture."""

    def __init__(self, frame: np.ndarray) -> None:
        super().__init__(np.ascontiguousarray(frame))
        self._pending: list[tuple] = []

    def _put(self, card: Card, x, y, alpha) -> tuple:
        x, y = int(round(x)), int(round(y))
        rect = (x, y, x + card.w, y + card.h)
        if alpha > 0:
            mask = card.image.getchannel("A")
            if alpha < 1:
                mask = mask.point(lambda v: int(v * alpha + 0.5))
            self.image.paste(card.image, (x - _MARGIN, y - _MARGIN), mask)
            self.block(rect)
        return rect

    def wash(self, amount: float) -> None:
        """Lightens the whole picture towards white: under title and end cards."""
        if amount > 0:
            self.image = Image.blend(self.image, Image.new("RGB", self.image.size, (246, 248, 252)), min(amount, 1.0))
            self.d = ImageDraw.Draw(self.image, "RGBA")

    def title_card(self, number, title: str, line: str, x=960, y=540, alpha=1.0, color=BLUE) -> tuple:
        """Chapter opener centred on (x, y) over the lightened picture. `number`: of the chapter, or a word instead."""
        self.wash(0.55 * alpha)
        w = int(max(_width(title, 80, 700), _width(line, 34), 560)) + 140
        c = Card(w, 310, 24)
        c.rect(w / 2 - 44, 34, w / 2 + 44, 42, 4, fill=color)
        c.text(w / 2, 86, f"CHAPTER {number}" if isinstance(number, int) else number, 28, 700, color, "mm")
        c.text(w / 2, 164, title, 80, 700, INK, "mm")
        c.text(w / 2, 248, line, 34, 500, GREY, "mm")
        return self._put(c, x - w / 2, y - 155, alpha)

    def chapter_tag(self, x, y, number, title: str, alpha=1.0, color=BLUE) -> tuple:
        w = int(_width(title, 28, 600)) + 104
        c = Card(w, 60, 14)
        c.rect(10, 10, 62, 50, 8, fill=color)
        c.text(36, 30, str(number), 28, 700, (255, 255, 255), "mm")
        c.text(80, 30, title, 28, 600, INK, "lm")
        return self._put(c, x, y, alpha)

    def clock(self, right, y, t, speed, alpha=1.0) -> tuple:
        """Simulation time (seconds since the start, shown as h:mm:ss) and playback speed, right aligned."""
        s = int(t)
        c = Card(318, 60, 14)
        c.text(22, 30, "time", 22, 500, GREY, "lm")
        c.text(82, 30, f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}", 30, 700, INK, "lm")
        c.line(226, 14, 226, 46)
        c.text(296, 30, speed, 28, 700, BLUE, "rm")
        return self._put(c, right - c.w, y, alpha)

    def call_panel(self, x, y, title: str, call: str, rows, status=None, reply=(), progress=1.0, alpha=1.0,
                   color=BLUE, width=600) -> tuple:
        """`title` as "drone S-0412 → Spatial OS", `call` as "claim(route)", `rows` [(key, value)] of the request,
        `status` (word, colour) and `reply` [(key, value)] of the answer. `progress` 0..1 brings them one by one; the
        card keeps its size."""
        rows, reply = list(rows), list(reply)
        key_w = max((mono(24).getlength(k) for k, _ in rows + reply), default=0) + 40
        need = max([_width(title, 28, 700) + 56, mono(28, True).getlength(call) + 56]
                   + [key_w + mono(24).getlength(str(v)) + 60 for _, v in rows + reply])
        w = int(max(width, need))
        h = 150 + 38 * len(rows) + ((92 + 38 * len(reply)) if status else 0)
        c = Card(w, h)
        c.rect(0, 0, w, 14, 7, fill=color)
        c.rect(0, 8, w, 14, 0, fill=CARD)
        c.text(28, 48, title, 28, 700, INK, "lm")
        c.line(28, 76, w - 28, 76)
        c.text(28, 108, call, face=mono(28, True), color=color, anchor="lm")
        shown = progress * (len(rows) + (1 + len(reply) if status else 0))
        step = iter(range(len(rows) + len(reply) + 1))

        def row(yy, key, value) -> None:
            a = min(max(shown - next(step), 0.0), 1.0)
            if a > 0:
                c.text(48, yy, key, face=mono(24), color=_fade(GREY, a), anchor="lm")
                c.text(48 + key_w, yy, str(value), face=mono(24), color=_fade(INK, a), anchor="lm")

        yy = 150
        for key, value in rows:
            row(yy, key, value)
            yy += 38
        if status:
            word, hue = status
            a = min(max(shown - next(step), 0.0), 1.0)
            if a > 0:
                c.line(28, yy - 6, w - 28, yy - 6, fill=_fade(FAINT, a))
                c.text(28, yy + 30, "← Spatial OS", 22, 600, _fade(GREY, a), "lm")
                sw = _width(word, 28, 700) + 40
                c.rect(w - 28 - sw, yy + 8, w - 28, yy + 54, 10, fill=_fade(hue, a))
                c.text(w - 28 - sw / 2, yy + 31, word, 28, 700, _fade((255, 255, 255), a), "mm")
            yy += 82
            for key, value in reply:
                row(yy, key, value)
                yy += 38
        return self._put(c, x, y, alpha)

    def state_strip(self, x, y, current: str, states=STATES, alpha=1.0, color=BLUE) -> tuple:
        """The states of one drone in a row, `current` filled, the passed ones ticked."""
        now = states.index(current)
        widths = [int(_width(s, 24, 600)) + 36 for s in states]
        w = sum(widths) + 34 * (len(states) - 1) + 32
        c = Card(w, 72, 14)
        xx = 16
        for i, (name, sw) in enumerate(zip(states, widths)):
            if i == now:
                c.rect(xx, 14, xx + sw, 58, 10, fill=color)
            elif i < now:
                c.rect(xx, 14, xx + sw, 58, 10, outline=color, width=2)
            c.text(xx + sw / 2, 36, name, 24, 600, (255, 255, 255) if i == now else INK if i < now else GREY, "mm")
            xx += sw
            if i < len(states) - 1:
                c.d.line([(xx + _MARGIN + a, 36 + _MARGIN + b) for a, b in ((13, -7), (21, 0), (13, 7))],
                         fill=color if i < now else (168, 176, 190), width=3, joint="curve")
                xx += 34
        return self._put(c, x, y, alpha)

    def tier_bar(self, x, y, small, big, alpha=1.0, column=200, names=("Small drones", "Big drones")) -> tuple:
        """Two rows of counters, `small` and `big` = [(label, value)], 4 to 6 each."""
        n = max(len(small), len(big))
        head = int(max(_width(s, 26, 700) for s in names)) + 76
        c = Card(head + column * n + 12, 212)
        for k, (name, hue, cells) in enumerate(zip(names, (BLUE, ORANGE), (small, big))):
            top = 8 + 100 * k
            c.rect(14, top + 26, 26, top + 70, 4, fill=hue)
            c.text(42, top + 48, name, 26, 700, INK, "lm")
            for i, (label, value) in enumerate(cells):
                cx = head + column * (i + 0.5)
                text = f"{value:,}" if isinstance(value, (int, np.integer)) else str(value)
                c.text(cx, top + 56, text, 46, 700, hue, "ms")
                c.text(cx, top + 86, label, 22, 500, GREY, "ms")
        c.line(14, 106, c.w - 14, 106)
        return self._put(c, x, y, alpha)

    def station_card(self, x, y, name: str, pads, bays_taken: int, bays: int, queue: int, stock=None, alpha=1.0,
                     color=BLUE, columns=8) -> tuple:
        """`pads`: the state of each, "free", "claimed" (a granted route ends there) or "occupied"."""
        pads = list(pads)
        cell, rows = 36, max((len(pads) + columns - 1) // columns, 1)
        w = int(max(columns * cell + 56, _width(name, 30, 700) + 56, 440))
        h = 130 + rows * cell + 166 + (44 if stock is not None else 0)
        c = Card(w, h)
        c.rect(28, 24, 40, 56, 4, fill=color)
        c.text(54, 40, name, 30, 700, INK, "lm")
        c.text(28, 90, "landing pads", 22, 600, GREY, "lm")
        looks = {"free": dict(outline=(176, 184, 198), width=2), "occupied": dict(fill=color),
                 "claimed": dict(fill=_fade(color, 0.22), outline=color, width=3)}
        for i, state in enumerate(pads):
            px, py = 28 + cell * (i % columns), 112 + cell * (i // columns)
            c.rect(px, py, px + 28, py + 28, 6, **looks[state])
        yy = 112 + rows * cell + 18
        xx = 28
        for state in ("free", "claimed", "occupied"):
            c.rect(xx, yy - 9, xx + 18, yy + 9, 4, **looks[state])
            c.text(xx + 28, yy, state, 22, 500, GREY, "lm")
            xx += 28 + _width(state, 22) + 24
        yy += 28
        c.line(28, yy, w - 28, yy)
        yy += 32
        c.text(28, yy, "charging bays", 24, 500, INK, "lm")
        c.text(w - 28, yy, f"{bays_taken} of {bays} taken", 24, 700, INK, "rm")
        c.rect(28, yy + 22, w - 28, yy + 36, 7, fill=FAINT)
        if bays_taken:
            c.rect(28, yy + 22, 28 + max((w - 56) * min(bays_taken / bays, 1.0), 14), yy + 36, 7, fill=color)
        yy += 68
        for label, value in (("drones in the queue", queue), ("parcels in stock", stock)):
            if value is None:
                continue
            c.text(28, yy, label, 24, 500, INK, "lm")
            c.text(w - 28, yy, f"{value:,}", 28, 700, INK, "rm")
            yy += 44
        return self._put(c, x, y, alpha)

    def notice_card(self, x, y, title: str, rows, alpha=1.0, color=VIOLET) -> tuple:
        """The weather notice: a coloured head and [(key, value)] rows."""
        key_w = max(_width(k, 24) for k, _ in rows) + 36
        w = int(max([_width(title, 30, 700) + 112, 440] + [key_w + _width(str(v), 24, 700) + 56 for _, v in rows]))
        c = Card(w, 100 + 40 * len(rows))
        c.rect(0, 0, w, 72, 16, fill=color)
        c.rect(0, 50, w, 72, 0, fill=color)
        cx, cy = 46 + _MARGIN, 36 + _MARGIN
        c.d.polygon([(cx, cy - 20), (cx + 22, cy + 17), (cx - 22, cy + 17)], fill=(255, 255, 255))
        c.text(46, 40, "!", 24, 700, color, "mm")
        c.text(84, 36, title, 30, 700, (255, 255, 255), "lm")
        for i, (key, value) in enumerate(rows):
            yy = 106 + 40 * i
            c.text(28, yy, key, 24, 500, GREY, "lm")
            c.text(28 + key_w, yy, str(value), 24, 700, INK, "lm")
        return self._put(c, x, y, alpha)

    def legend(self, right, bottom, items, alpha=1.0) -> tuple:
        """items: (kind, colour, text), kind "disc", "ring", "fill" or "line"; anchored at its bottom right."""
        w = int(max(_width(t, 24) for _, _, t in items)) + 100
        c = Card(w, 40 * len(items) + 24, 14)
        for i, (kind, color, text) in enumerate(items):
            y, x = 32 + 40 * i, 36
            if kind == "disc":
                c.dot(x, y, 11, fill=color, outline=INK, width=2)
            elif kind == "ring":
                c.dot(x, y, 11, outline=color, width=4)
            elif kind == "fill":
                c.rect(x - 15, y - 11, x + 15, y + 11, 4, fill=_fade(color, 0.3), outline=color, width=3)
            else:
                c.line(x - 16, y, x + 16, y, fill=color, width=8)
            c.text(x + 34, y, text, 24, 500, INK, "lm")
        return self._put(c, right - w, bottom - c.h, alpha)

    def numbers(self, x, y, rows, alpha=1.0) -> tuple:
        """A card with one number per row, the first one large: rows [(label, whole number, colour)]."""
        sizes = [84] + [46] * (len(rows) - 1)
        w = int(max(_width(f"{v:,}", s, 700) + _width(label, 28) for (label, v, _), s in zip(rows, sizes))) + 100
        c = Card(max(w, 460), 140 + 62 * (len(rows) - 1), 18)
        for i, ((label, value, color), s) in enumerate(zip(rows, sizes)):
            yy = 74 if i == 0 else 92 + 62 * i
            c.text(32, yy, f"{value:,}", s, 700, color, "lm")
            c.text(c.w - 32, yy + (12 if i == 0 else 2), label, 28, 500, INK, "rm")
        return self._put(c, x, y, alpha)

    def banner(self, text: str, color, y=32, alpha=1.0) -> tuple:
        """One line in a coloured bar, top centre."""
        c = Card(int(_width(text, 34, 700)) + 72, 68, 14)
        c.rect(0, 0, c.w, c.h, 14, fill=color)
        c.text(c.w / 2, 34, text, 34, 700, (255, 255, 255), "mm")
        return self._put(c, self.w / 2 - c.w / 2, y, alpha)

    def end_card(self, cells, title: str, x=960, y=540, alpha=1.0) -> tuple:
        """Four numbers: cells [(value text, label of one or two lines split by "\\n", colour)], centred on (x, y)."""
        self.wash(0.72 * alpha)
        cw = int(max([380] + [_width(v, 84, 700) + 56 for v, _, _ in cells]
                     + [_width(s, 26) + 48 for _, label, _ in cells for s in label.split("\n")]))
        gap = 28
        total = cw * len(cells) + gap * (len(cells) - 1)
        head = Card(int(_width(title, 52, 700)) + 96, 104, 20)
        head.text(head.w / 2, 52, title, 52, 700, INK, "mm")
        rect = self._put(head, x - head.w / 2, y - 232, alpha)
        for i, (value, label, color) in enumerate(cells):
            c = Card(cw, 300, 20)
            c.rect(cw / 2 - 40, 32, cw / 2 + 40, 40, 4, fill=color)
            c.text(cw / 2, 134, value, 84, 700, color, "mm")
            for k, s in enumerate(label.split("\n")):
                c.text(cw / 2, 222 + 36 * k, s, 26, 500, INK, "mm")
            last = self._put(c, x - total / 2 + (cw + gap) * i, y - 92, alpha)
        return (int(x - total / 2), rect[1], last[2], last[3])

    def label(self, at, lines, color=BLUE, alpha=1.0, size=26, dx=0, dy=-64) -> None:
        """A label with a leader line to the point `at` (pixels). Placed when the picture is finished, after all cards:
        moved up while it covers one of them or an earlier label, dropped if there is no room or a card hides the
        point or its leader line."""
        if alpha > 0 and 0 <= at[0] < self.w and 0 <= at[1] < self.h:
            self._pending.append((tuple(at), list(lines), color, alpha, size, dx, dy))

    def array(self) -> np.ndarray:
        cards = list(self._labels)
        for at, lines, color, alpha, size, dx, dy in self._pending:
            if _crosses(at, at, cards):
                continue
            self.callout(at, lines, color, alpha, max(size, 22), dx, dy)
            if self._callouts and self._callouts[-1][1] == at:
                x0, y0, x1, y1 = self._callouts[-1][0]
                if _crosses(at, ((x0 + x1) / 2, y1 if y1 < at[1] else y0), cards):
                    self._callouts.pop()
                    self._labels.pop()
        leaders = Image.new("RGBA", self.image.size) if self._callouts else None
        if leaders:
            d = ImageDraw.Draw(leaders)
            for (x0, y0, x1, y1), (px, py), _, color, alpha, _ in self._callouts:
                end = (min(max(px, x0 + 10), x1 - 10), min(max(py, y0), y1))
                d.line((px, py, *end), fill=(255, 255, 255, int(230 * alpha)), width=7)
                d.line((px, py, *end), fill=(*color, int(255 * alpha)), width=3)
                d.ellipse((px - 7, py - 7, px + 7, py + 7), fill=(*color, int(255 * alpha)),
                          outline=(255, 255, 255, int(255 * alpha)), width=2)
            self.image.paste(leaders, (0, 0), leaders.getchannel("A"))
        for (x0, y0, x1, y1), _, lines, color, alpha, size in self._callouts:
            c = Card(int(x1 - x0), int(y1 - y0), 9)
            c.rect(0, 6, 5, c.h - 6, 2, fill=color)
            for i, s in enumerate(lines):
                c.text(c.w / 2 + 2, 5 + (size + 6) * (i + 0.5), s, size, 700 if i == 0 else 500,
                       color if i == 0 else INK, "mm")
            x, y = int(round(x0)), int(round(y0))
            mask = c.image.getchannel("A").point(lambda v: int(v * alpha + 0.5))
            self.image.paste(c.image, (x - _MARGIN, y - _MARGIN), mask)
        self._pending, self._callouts = [], []
        return np.asarray(self.image)
