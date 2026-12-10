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
| Package directory `PythonAPI/valdrada/` | `PythonAPI/spatialtwin/` (`PythonAPI/valdrada/` is now only the alias) |
| Exception base class `ValdradaError` | `SpatialTwinError` |

`ValdradaError` remains an alias of `SpatialTwinError` (and `BoundlessError` of both), so `except
valdrada.ValdradaError` and `except spatialtwin.SpatialTwinError` catch the same class.

## What was not renamed

- The product name, **Valdrada**, and the repository, URLs and citation key.
- The wire protocol `valdrada.render/0` and the engine id `valdrada-core`.
- The environment variables `VALDRADA_*`, and the Omniverse tools' one-R `VALDADA_*` names.
- The USD attributes `valdrada:*`, the semantic type `valdrada_key`, and the `valdrada_omni` renderer client.
- The container and image names (`valdrada-omni-renderer`, `valdrada-omniverse:4.5.0`) and the Unreal C++ names.

## Upgrade the installation

`spatialtwin` is not published on PyPI: `pip install spatialtwin` finds nothing. Install it from the wheel in the release
folder or from a checkout (a checkout builds the wheel with `uv build --wheel PythonAPI`, which writes
`PythonAPI/dist/spatialtwin-<version>-py3-none-any.whl`). Which steps you need depends on how `valdrada` 0.2.x got onto
your machine.

**Installed from the wheel.** Remove the old distribution first, then install the new wheel (the file from the release
folder, or the one built above):

```bash
pip uninstall valdrada
pip install spatialtwin-0.3.0-py3-none-any.whl
```

The order matters. The new wheel carries the alias package `valdrada/` itself, in the same folder the old wheel used, so
it overwrites the old files in place. The old distribution still owns those files, though: a later `pip uninstall
valdrada` deletes them, and `import valdrada` then fails with `ModuleNotFoundError` while `import spatialtwin` keeps
working. If that is where you are, reinstall the wheel: `pip install --force-reinstall --no-deps
spatialtwin-0.3.0-py3-none-any.whl`.

**Editable install from a checkout (`pip install -e PythonAPI`).** The old editable install only knows the name
`valdrada`, so after you pull 0.3.0 `import spatialtwin` fails until you install again:

```bash
pip uninstall valdrada
pip install -e PythonAPI
```

**No installation (uv).** Nothing to remove. Put the package on the path for one run with the checkout as an editable
requirement:

```bash
export REPO=/path/to/valdrada
uv run --with-editable "$REPO/PythonAPI" --with numpy python your_script.py
```

Check it: `python -c "import spatialtwin; print(spatialtwin.__version__)"` prints `0.3.0`.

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
`valdrada.client`, `valdrada.world`, `valdrada.util` and the other submodules onto the new ones: `valdrada.world is
spatialtwin.world`, so classes, `isinstance` checks, `except` clauses and old pickles behave the same under either name.
The `.py` files in `PythonAPI/valdrada/` next to the package's `__init__.py` are one-line re-exports that only let an
editor or type checker follow `valdrada.world`; Python never loads them.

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

## Why `boundless` warns differently

The `boundless` import, the name before `valdrada`, still works too and reports a `FutureWarning` that points at
`spatialtwin`. The two categories are not the same on purpose: Python hides `DeprecationWarning` unless the import sits in
the script you run (so `valdrada` reaches script authors and stays out of library and test output), while a
`FutureWarning` is shown wherever the import happens. `boundless` kept the `FutureWarning` it already had before the
rename, and it is the older of the two names, so its warning is the one nobody can miss. Filter it the same way as above with
`warnings.filterwarnings("ignore", message="the boundless package is now spatialtwin")`.
