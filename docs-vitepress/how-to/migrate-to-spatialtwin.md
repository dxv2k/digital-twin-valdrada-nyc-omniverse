---
title: How to migrate to spatialtwin
kind: how-to
---

# How to migrate to spatialtwin

As of version 0.3.0 the Python API is the `spatialtwin` package. The import name changed; the product, the wire
protocol and the simulator did not. `import valdrada` still works and emits a `DeprecationWarning` that names the new
package, so existing scripts keep running while you move them.

## What was renamed

| Old | New |
|---|---|
| Import name `valdrada` | `spatialtwin` |
| Distribution and wheel `valdrada-0.2.1-py3-none-any.whl` | `spatialtwin-0.3.0-py3-none-any.whl` |
| Package directory `PythonAPI/valdrada/` | `PythonAPI/spatialtwin/` |
| Exception base class `ValdradaError` | `SpatialTwinError` |

`ValdradaError` remains an alias of `SpatialTwinError` (and `BoundlessError` of both), so `except
valdrada.ValdradaError` and `except spatialtwin.SpatialTwinError` catch the same class.

## What was not renamed

- The product name, **Valdrada**, and the repository, URLs and citation key.
- The wire protocol `valdrada.render/0` and the engine id `valdrada-core`.
- The environment variables `VALDRADA_*`, and the Omniverse tools' one-R `VALDADA_*` names.
- The USD attributes `valdrada:*`, the semantic type `valdrada_key`, and the `valdrada_omni` renderer client.
- The container and image names (`valdrada-omni-renderer`, `valdrada-omniverse:4.5.0`) and the Unreal C++ names.

## The change

```python
import valdrada
client = valdrada.Client("127.0.0.1", 2000)
world = client.get_world()
```

becomes

```python
import spatialtwin
client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()
```

Submodules move with the package: `from valdrada.util import project_point` becomes
`from spatialtwin.util import project_point`. The old spelling still resolves, because the compatibility package maps
`valdrada.client`, `valdrada.world`, `valdrada.util` and the other submodules onto the new ones.

## Find and silence the warning

`DeprecationWarning` shows by default when your own script imports `valdrada`. To turn every one into an error and get
a traceback at the line that still uses the alias:

```bash
python -W error::DeprecationWarning your_script.py
```

To keep an old script quiet without editing it, filter the warning before the import:

```python
import warnings
warnings.filterwarnings("ignore", message="the valdrada Python package is now spatialtwin")
import valdrada
```

The `boundless` import, the name before `valdrada`, still works too and reports a `FutureWarning` that points at
`spatialtwin`.
