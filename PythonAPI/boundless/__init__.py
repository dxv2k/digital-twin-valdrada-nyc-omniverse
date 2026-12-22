"""boundless: the former name of the spatialtwin package (Valdrada, formerly BoundlessNYC, a NYC digital twin).

Scripts written for boundless keep working: this package imports spatialtwin, maps the old submodule names onto the new
ones (boundless.util, boundless.png, ...) and keeps the old error class name, BoundlessError. Import spatialtwin instead.

The submodule files next to this one (world.py, ...) are one-line re-exports for IDEs and type checkers; at run time the
loop below puts the spatialtwin modules themselves into sys.modules, so `boundless.world is spatialtwin.world`.
"""
import importlib as _importlib
import sys as _sys
import warnings as _warnings

_warnings.warn("the boundless package is now spatialtwin (Valdrada, formerly BoundlessNYC); import spatialtwin instead",
               FutureWarning, stacklevel=2)

from spatialtwin import *  # noqa: E402,F401,F403
from spatialtwin import __all__ as _all, __version__, SpatialTwinError, ValdradaError  # noqa: E402,F401

from spatialtwin import BoundlessError  # noqa: E402,F401
__all__ = list(_all)

for _m in ("actors", "client", "geometry", "png", "radar", "sensor_data", "transport", "util", "world",):
    _sys.modules[__name__ + "." + _m] = _importlib.import_module("spatialtwin." + _m)
    globals()[_m] = _sys.modules[__name__ + "." + _m]
