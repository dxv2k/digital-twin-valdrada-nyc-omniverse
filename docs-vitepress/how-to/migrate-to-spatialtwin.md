---
title: How to migrate to spatialtwin
kind: how-to
---

# How to migrate to spatialtwin

Since version 0.3.0 the Python package is called `spatialtwin` (`PythonAPI/spatialtwin/`); it was `valdrada`. The
classes, calls and wire protocol are unchanged. `import valdrada` still works: `PythonAPI/valdrada/__init__.py` emits a
`DeprecationWarning` and re-exports `spatialtwin`, so old scripts run while you rename.

```mermaid
flowchart TD
  A["import valdrada"] --> B["PythonAPI/valdrada/__init__.py<br/>DeprecationWarning"]
  B --> C["from spatialtwin import *"]
  B --> D["sys.modules['valdrada.world'] = spatialtwin.world<br/>(same for actors, client, geometry, png, sensor_data, transport, util)"]
  E["import boundless"] --> F["PythonAPI/boundless/__init__.py<br/>FutureWarning"]
  F --> C
  F --> G["sys.modules['boundless.world'] = spatialtwin.world<br/>(same for the other submodules)"]
```

## What changed

| Old | New |
|---|---|
| import name `valdrada` | `spatialtwin` |
| wheel `valdrada-0.2.1-py3-none-any.whl` | `spatialtwin-0.3.0-py3-none-any.whl` |
| package directory `PythonAPI/valdrada/` | `PythonAPI/spatialtwin/`; `PythonAPI/valdrada/` stays as the alias |
| exception class `ValdradaError` | `SpatialTwinError` |

`ValdradaError` and `BoundlessError` are other names for the same class as `SpatialTwinError`, so `except
valdrada.ValdradaError` and `except spatialtwin.SpatialTwinError` catch the same exceptions.

These names keep the `valdrada` spelling:

| Name | Example |
|---|---|
| product, repository, URLs | Valdrada |
| wire protocol and engine id | `valdrada.render/0`, `valdrada-core` |
| environment variables | `VALDRADA_*` (core and tools), `VALDADA_*` (Omniverse tools, one R) |
| USD attributes and semantic type | `valdrada:*`, `valdrada_key` |
| renderer client package | `tools/usd/omniverse/valdrada_omni/` |
| container and image | `valdrada-omni-renderer`, `valdrada-omniverse:4.5.0` |

## 1. Install the new package

Prerequisites: a checkout of the repository and Python 3.8 or newer (`requires-python` in `PythonAPI/pyproject.toml`).

`spatialtwin` is not on PyPI, so `pip install spatialtwin` finds nothing. Install from a checkout; pick the case that
matches how `valdrada` 0.2.x got onto your machine.

Installed from a wheel. Build the new wheel, remove the old distribution, install the new one:

```bash
uv build --wheel PythonAPI           # writes PythonAPI/dist/spatialtwin-0.3.0-py3-none-any.whl
pip uninstall valdrada
pip install PythonAPI/dist/spatialtwin-0.3.0-py3-none-any.whl
```

Do the uninstall first. The new wheel contains the alias package `valdrada/` in the same folder the old wheel used, so
it overwrites the old files, but pip still records those files as belonging to the old distribution. A later
`pip uninstall valdrada` would delete them and `import valdrada` would fail with `ModuleNotFoundError` while
`import spatialtwin` kept working. In that state, repair with
`pip install --force-reinstall --no-deps PythonAPI/dist/spatialtwin-0.3.0-py3-none-any.whl`.

Editable install (`pip install -e PythonAPI`). The old editable install registered only the name `valdrada`, so after
you update the checkout `import spatialtwin` fails until you reinstall:

```bash
pip uninstall valdrada
pip install -e PythonAPI
```

No installation (uv). Nothing to remove; add the checkout for one run:

```bash
export REPO=/path/to/valdrada
uv run --with-editable "$REPO/PythonAPI" --with numpy python your_script.py
```

(If `uv` fails with an I/O error, see [Fix port and uv errors](/how-to/fix-port-and-uv-errors).)

Check:

```bash
python -c "import spatialtwin; print(spatialtwin.__version__)"      # 0.3.0
```

Expected output: `0.3.0`.

## 2. Rename the imports

```python
import valdrada
client = valdrada.Client("127.0.0.1", 2000)
```

becomes

```python
import spatialtwin
client = spatialtwin.Client("127.0.0.1", 2000)
```

Submodules follow: `from valdrada.util import project_point` becomes `from spatialtwin.util import project_point`. The
old spelling resolves because the alias package puts the `spatialtwin` modules into `sys.modules` under the old names,
so `valdrada.world is spatialtwin.world` is `True` and `isinstance` checks and `except` clauses behave the same under
either name. The `.py` files in `PythonAPI/valdrada/` next to `__init__.py` are one-line re-exports for editors and
type checkers; Python never loads them.

## 3. Find or silence the warning

Python shows a `DeprecationWarning` when the script you run imports `valdrada`. To turn each one into an error with a
traceback at the line that still uses the old name:

```bash
python -W error::DeprecationWarning your_script.py
```

To keep an old script quiet without editing it, filter the warning before the import:

```python
import warnings
warnings.filterwarnings("ignore", message="the valdrada Python package is now spatialtwin")
import valdrada
```

## `boundless`

`import boundless`, the name before `valdrada`, still works through `PythonAPI/boundless/` and warns with a
`FutureWarning` ("the boundless package is now spatialtwin …"). Python hides a `DeprecationWarning` unless the import
is in the script you run, while a `FutureWarning` is shown wherever the import happens; `boundless` kept the
`FutureWarning` it had before the rename. Silence it with
`warnings.filterwarnings("ignore", message="the boundless package is now spatialtwin")`.

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| `ModuleNotFoundError: No module named 'spatialtwin'` | an old editable install of `valdrada` is still the one registered | `pip uninstall valdrada`, then `pip install -e PythonAPI` |
| `ModuleNotFoundError: No module named 'valdrada'` while `import spatialtwin` works | you ran `pip uninstall valdrada` after installing the new wheel, which deleted the alias files | `pip install --force-reinstall --no-deps PythonAPI/dist/spatialtwin-0.3.0-py3-none-any.whl` |
| `pip install spatialtwin` finds nothing | the package is not on PyPI | install from the checkout (step 1) |
| `DeprecationWarning` does not appear | Python hides it unless the import is in the script you run | `python -W error::DeprecationWarning your_script.py` shows it (step 3) |
