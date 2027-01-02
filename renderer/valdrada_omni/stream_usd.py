"""The USD half of the tile stream: `TileAdapter` over the master stage's payload prims (pxr only, no `omni`).

The master (`out/usd_full/scene_full.usda`, export/city_full_to_usd.py) holds one `/World/Tiles/T<tx>_n<tz>` prim per
near tile (origin translate, `customData tile`, one payload of `tiles/<key>.usda`: city + trees + furniture, or
`<key>_night.usda` with the night emission and lamp lights) and one `/World/Far/F<fx>_n<fz>` prim per far cell
(`customData farTile`, payload `far/<key>.usdc`). It is opened with `UsdContextInitialLoadSet.LOAD_NONE`, so nothing is
composed until `StageTiles.apply` runs `stage.LoadAndUnload` on the wanted paths. Nothing outside those prims is touched:
`/Sim` (the actor pools), `/Lights`, `/Env`, `/Sun`, `/Cam` live beside them and never load or unload with a tile.

What a tile load needs after the composition, which `open_stage` did once for the static block (scene.py):

* ground release: the core fills the ground classes (`scene.release_ground_labels`), so each loaded tile's
  `Ground/{Asphalt,Sidewalk,Grass,Terrain}` and `Roads` group labels are blocked in the SESSION layer;
* the night variant: a tile whose weather variant differs from the master's gets `SetPayloads([<key>_night.usda])` in the
  session layer before it loads (an explicit list overrides the root layer's payload), and is reloaded in place when the
  weather flips while it is in;
* on unload, the tile's session-layer specs (ground blocks, the variant) are removed, so the session layer does not grow
  by one `over` per tile ever visited.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Sequence

from . import scene as scene_mod
from .stream import Toggle

NEAR_ROOT = "/World/Tiles"
FAR_ROOT = "/World/Far"


def prim_key(prim, key_name: str) -> str | None:
    """The tile key of a master prim: its `customData` key, else the prim name (`T2_n6` -> `2_-6`, `Fn1_3` -> `-1_3`)."""
    value = prim.GetCustomDataByKey(key_name)
    if isinstance(value, str) and value:
        return value
    name = prim.GetName()
    if len(name) > 1 and name[0] in "TF":
        body = name[1:].replace("n", "-")
        head, sep, tail = body.partition("_")
        try:
            return f"{int(head)}_{int(tail)}" if sep else None
        except ValueError:
            return None
    return None


class StageTiles:
    """Toggle the master stage's tile payloads: `apply(toggles)` is ONE `LoadAndUnload` (two when a tile changes variant).

    Far cells (`far_cells.json` next to the master: near key -> the cell prim under the far tile's payload) are hidden and
    shown with a `visibility` opinion in the session layer, written at the Sdf level so it also stands while the far tile
    is not loaded; it is removed again when the cell is shown, so a fully unloaded stage has a clean session layer.
    """

    def __init__(self, stage, *, log=print, ground: bool = True, far_cells_file=None, drop_cells: bool = False):
        from pxr import Sdf

        self.stage = stage
        self.log = log
        self.ground = bool(ground)
        self.drop_cells = bool(drop_cells)        # a hidden far cell is deactivated: it takes no GPU memory or descriptors
        self.near = self._scan(NEAR_ROOT, "tile")
        self.far = self._scan(FAR_ROOT, "farTile")
        layer = stage.GetRootLayer()
        self.base_night = bool((layer.customLayerData or {}).get("night", False))
        real = layer.realPath
        self.tiles_dir = Path(real).parent / "tiles" if real else None
        self.after_load = None                    # called with the paths of the tiles just loaded, before Kit's next update
        self.loaded: set = set()                  # Sdf.Path of every payload this adapter has in
        self.stats = {"calls": 0, "loads": 0, "unloads": 0, "reloads": 0, "ground_released": 0, "apply_ms_max": 0.0,
                      "apply_ms_total": 0.0, "cells_hidden": 0, "cells_shown": 0}
        self._Sdf = Sdf
        self._quiet = lambda *_a, **_k: None
        self.last_apply_ms = 0.0
        self.cell_prims: dict[str, object] = {}   # near key -> Sdf.Path of its far cell
        if far_cells_file is None and real:
            far_cells_file = Path(real).parent / "far_cells.json"
        if far_cells_file is not None and Path(far_cells_file).exists():
            try:
                doc = json.loads(Path(far_cells_file).read_text())
                self.cell_prims = {str(k): Sdf.Path(str(v["prim"])) for k, v in doc.get("cellToFarTile", {}).items()}
            except (OSError, ValueError, KeyError, TypeError):
                self.cell_prims = {}
    # ---- what the stage has -----------------------------------------------------
    def _scan(self, root: str, key_name: str) -> dict:
        prim = self.stage.GetPrimAtPath(root)
        out = {}
        for child in (prim.GetAllChildren() if prim else ()):       # GetChildren() skips prims whose payload is unloaded
            key = prim_key(child, key_name)
            if key is not None:
                out[key] = child.GetPath()
        return out

    def near_keys(self) -> list[str]:
        return list(self.near)

    def far_keys(self) -> list[str]:
        return list(self.far)

    def variant_file(self, key: str, night: bool) -> Path | None:
        if self.tiles_dir is None:
            return None
        return self.tiles_dir / f"{key}{'_night' if night else ''}.usda"

    # ---- the toggles --------------------------------------------------------------
    def apply(self, toggles: Sequence[Toggle]) -> list[Toggle]:
        failed: list[Toggle] = []
        loads: list[tuple[Toggle, object]] = []
        unloads: list[tuple[Toggle, object]] = []
        cells: list[Toggle] = []
        for t in toggles:
            if t.kind == "cell":
                if t.key in self.cell_prims:
                    cells.append(t)
                else:
                    failed.append(t)
                continue
            path = (self.near if t.kind == "near" else self.far).get(t.key)
            if path is None:
                failed.append(t)
                continue
            if t.load and t.kind == "near" and t.night != self.base_night:
                f = self.variant_file(t.key, t.night)
                if f is None or not f.exists():
                    failed.append(t)
                    continue
            (loads if t.load else unloads).append((t, path))
        reload_keys = {t.key for t, _ in loads if t.kind == "near"} & {t.key for t, _ in unloads if t.kind == "near"}
        t0 = time.perf_counter()
        pending_unload = [p for _, p in unloads]
        if reload_keys and pending_unload:                      # a tile that changes variant leaves before it is re-authored
            self._load_and_unload([], pending_unload)
            self._forget([p for t, p in unloads if t.kind == "near"])
            pending_unload = []
            self.stats["reloads"] += len(reload_keys)
        for t, path in loads:
            if t.kind == "near":
                self._author_variant(path, t.key, t.night)
        self._load_and_unload([p for _, p in loads], pending_unload)
        if pending_unload:
            self._forget([p for t, p in unloads if t.kind == "near"])
        if self.after_load is not None and loads:
            self.after_load([path for _, path in loads])
        if self.ground:
            self._release_ground([path for t, path in loads if t.kind == "near"])
        for t in cells:
            self._set_cell_visible(self.cell_prims[t.key], t.load)
            self.stats["cells_shown" if t.load else "cells_hidden"] += 1
        ms = (time.perf_counter() - t0) * 1000.0
        self.last_apply_ms = ms
        self.stats["calls"] += 1
        self.stats["loads"] += len(loads)
        self.stats["unloads"] += len(unloads)
        self.stats["apply_ms_total"] += ms
        self.stats["apply_ms_max"] = max(self.stats["apply_ms_max"], ms)
        return failed

    def _load_and_unload(self, load_paths, unload_paths) -> None:
        if not load_paths and not unload_paths:
            return
        self.stage.LoadAndUnload(set(load_paths), set(unload_paths))
        self.loaded.update(load_paths)
        self.loaded.difference_update(unload_paths)

    def _author_variant(self, path, key: str, night: bool) -> None:
        """The session layer's payload for a tile whose variant differs from the master's (an explicit list wins)."""
        if night == self.base_night:
            return
        from pxr import Usd

        prim = self.stage.GetPrimAtPath(path)
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            prim.GetPayloads().SetPayloads([self._Sdf.Payload(str(self.variant_file(key, night)))])

    def _forget(self, paths) -> None:
        """Drop the session layer's specs of the unloaded tiles (ground blocks, the payload override)."""
        session = self.stage.GetSessionLayer()
        edit = self._Sdf.BatchNamespaceEdit()
        any_spec = False
        for path in paths:
            if session.GetPrimAtPath(path) is not None:
                edit.Add(path, self._Sdf.Path.emptyPath)
                any_spec = True
        if any_spec:
            session.Apply(edit)

    def _set_cell_visible(self, path, visible: bool) -> None:
        """Hide a far cell (`visibility = invisible` in the session layer) or show it again (the opinion removed)."""
        Sdf = self._Sdf
        session = self.stage.GetSessionLayer()
        if self.drop_cells:
            if not visible:
                Sdf.CreatePrimInLayer(session, path).active = False
            elif (spec := session.GetPrimAtPath(path)) is not None:
                spec.ClearInfo("active")
                self._prune(path)
            return
        attr_path = path.AppendProperty("visibility")
        if not visible:
            spec = Sdf.CreatePrimInLayer(session, path)
            attr = session.GetAttributeAtPath(attr_path) or Sdf.AttributeSpec(spec, "visibility", Sdf.ValueTypeNames.Token)
            attr.default = "invisible"
            return
        attr = session.GetAttributeAtPath(attr_path)
        if attr is not None:
            session.GetPrimAtPath(path).RemoveProperty(attr)
            self._prune(path)

    def _prune(self, path) -> None:
        """Remove the session layer's prim spec at `path` and its ancestors while each is an empty `over` (nothing else is there)."""
        Sdf = self._Sdf
        session = self.stage.GetSessionLayer()
        while path != Sdf.Path.absoluteRootPath:
            spec = session.GetPrimAtPath(path)
            if (spec is None or spec.properties or spec.nameChildren or spec.specifier != Sdf.SpecifierOver
                    or set(spec.ListInfoKeys()) - {"specifier"}):
                return
            edit = Sdf.BatchNamespaceEdit()
            edit.Add(path, Sdf.Path.emptyPath)
            session.Apply(edit)
            path = path.GetParentPath()

    def loaded_paths(self) -> list:
        """Every tile and far payload the stage has in (its load set), whoever put it there."""
        out = []
        for p in self.stage.GetLoadSet():
            s = str(p)
            if s.startswith(NEAR_ROOT + "/") or s.startswith(FAR_ROOT + "/"):
                out.append(p)
        return out

    def unload_all(self) -> int:
        """Unload every tile and far payload and clean the session layer (teardown of a host, or a stage that was not left
        empty): the next stream starts from an empty stage whatever the last one left in."""
        paths = self.loaded_paths()
        if paths:
            self.stage.LoadAndUnload(set(), set(paths))
        self._forget([p for p in paths if str(p).startswith(NEAR_ROOT + "/")])
        for path in self.cell_prims.values():
            self._set_cell_visible(path, True)
        self.loaded.clear()
        return len(paths)

    def _release_ground(self, paths) -> None:
        tiles = [self.stage.GetPrimAtPath(p) for p in paths]
        tiles = [t for t in tiles if t]
        if not tiles:
            return
        applied = scene_mod.release_ground_labels(self.stage, log=self._quiet, tiles=tiles)
        self.stats["ground_released"] += sum(applied.get("labels", {}).values())
