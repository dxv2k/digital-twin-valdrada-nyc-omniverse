"""2D overlay on a rendered frame: text, counter cards, callouts (Pillow)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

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
