"""valdrada: the former name of the spatialtwin package (the Python API of the Valdrada simulator).

Scripts written for valdrada keep working: this package imports spatialtwin, maps the old submodule names onto the new
ones (valdrada.util, valdrada.png, ...) and keeps the old error class name, ValdradaError (the same class as
spatialtwin.SpatialTwinError). Import spatialtwin instead.

The submodule files next to this one (world.py, ...) are one-line re-exports for IDEs and type checkers; at run time the
loop below puts the spatialtwin modules themselves into sys.modules, so `valdrada.world is spatialtwin.world`.
"""
import importlib as _importlib
import sys as _sys
import warnings as _warnings

_warnings.warn("the valdrada Python package is now spatialtwin; import spatialtwin instead (valdrada remains as an alias)",
               DeprecationWarning, stacklevel=2)

from spatialtwin import *  # noqa: E402,F401,F403
from spatialtwin import __all__, __version__, SpatialTwinError, ValdradaError, BoundlessError  # noqa: E402,F401

for _m in ("actors", "client", "geometry", "png", "radar", "sensor_data", "transport", "util", "world",):
    _sys.modules[__name__ + "." + _m] = _importlib.import_module("spatialtwin." + _m)
    globals()[_m] = _sys.modules[__name__ + "." + _m]
