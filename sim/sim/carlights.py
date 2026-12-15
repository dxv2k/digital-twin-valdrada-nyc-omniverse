"""Headless stub for CarLights (mirrors API called by `Traffic`, no Three.js meshes)."""
from __future__ import annotations


class CarLights:
    def __init__(self, scene=None, max_cars: int = 320, lamp_anchors=None) -> None:
        self.lamps = lamp_anchors
        self.max = max_cars * 7
        self.count = 0

    def update(self, *args, **kwargs) -> None:
        self.count = 0
