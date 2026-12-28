"""Config loading: configs/defaults.yaml <- configs/<scenario>.yaml <- overrides.

`Cfg` is a dict with attribute access (cfg.kernel.link_timeout). Attribute access on it is slow:
read the values you need once, at construction time, never inside a per-tick or per-actor loop.
"""
from __future__ import annotations

import copy
import zlib
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np
import yaml

from spatialos.grid import Grid
from spatialos.kernel.limits import Limits
from spatialos.kernel.params import DroneClass, KernelParams

CONFIG_DIR = Path(__file__).resolve().parent.parent / "configs"


class Cfg(dict):
    """dict with attribute access; nested mappings are Cfg too."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(f"config has no key {name!r}") from None

    def __setattr__(self, name: str, value: Any) -> None:
        self[name] = _wrap(value)

    def to_dict(self) -> dict:
        return _unwrap(self)


def _wrap(v):
    if isinstance(v, Mapping):
        return Cfg({k: _wrap(x) for k, x in v.items()})
    if isinstance(v, list):
        return [_wrap(x) for x in v]
    return v


def _unwrap(v):
    if isinstance(v, Mapping):
        return {k: _unwrap(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_unwrap(x) for x in v]
    return v


def _merge(base: dict, over: Mapping) -> dict:
    for k, v in over.items():
        if isinstance(v, Mapping) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = copy.deepcopy(_unwrap(v))
    return base


def _set_path(d: dict, dotted: str, value) -> None:
    keys = dotted.split(".")
    for k in keys[:-1]:
        nxt = d.get(k)
        if not isinstance(nxt, dict):
            nxt = d[k] = {}
        d = nxt
    d[keys[-1]] = value


def load_config(
    scenario: str | Path | None = None,
    overrides: Mapping | Iterable[str] | None = None,
    config_dir: str | Path | None = None,
) -> Cfg:
    """Resolved config.

    scenario: a name (`s_small`, `s1k`, `s10k` -> configs/<name>.yaml) or a path to a yaml file; None = defaults.
    overrides: a nested mapping, or strings `"a.b.c=value"` (value parsed as yaml), applied last.
    """
    cdir = Path(config_dir) if config_dir is not None else CONFIG_DIR
    with open(cdir / "defaults.yaml") as f:
        cfg = yaml.safe_load(f)
    if scenario is not None:
        p = Path(scenario)
        if p.suffix not in (".yaml", ".yml"):
            p = cdir / f"{scenario}.yaml"
        with open(p) as f:
            _merge(cfg, yaml.safe_load(f) or {})
    if overrides:
        if isinstance(overrides, Mapping):
            _merge(cfg, overrides)
        else:
            for item in overrides:
                key, sep, val = item.partition("=")
                if not sep:
                    raise ValueError(f"override {item!r} is not key=value")
                _set_path(cfg, key.strip(), yaml.safe_load(val))
    return _wrap(cfg)


def save_config(cfg: Mapping, path: str | Path) -> None:
    with open(path, "w") as f:
        yaml.safe_dump(_unwrap(cfg), f, sort_keys=True)


def grid_of(cfg: Mapping) -> Grid:
    return Grid.from_cfg(cfg["grid"])


def limits_of(cfg: Mapping) -> Limits:
    return Limits(**dict(cfg.get("limits") or {}))


def kernel_params(cfg: Mapping) -> KernelParams:
    """The kernel's tunables, gathered from the config sections that hold them."""
    k = cfg["kernel"]
    g = cfg["grid"]
    classes = (cfg.get("fleet") or {}).get("classes") or {}
    return KernelParams(
        tick_s=float(cfg["time"]["tick_s"]),
        scheduler=str(k["scheduler"]),
        priority=int(k["priority"]),
        counter=int(k["counter"]),
        link_timeout=int(k["link_timeout"]),
        conform_grace=int(k["conform_grace"]),
        clear_ticks=int(k["clear_ticks"]),
        uncovered_timeout=int(k["uncovered_timeout"]),
        reap_ttl=int(k["reap_ttl"]),
        assoc_gate_m=float(k["assoc_gate_m"]),
        track_ttl=int(k["track_ttl"]),
        hold_ttl=int(k["hold_ttl"]),
        hold_release_after=int(k["hold_release_after"]),
        contingency_r0_m=float(k["contingency_r0_m"]),
        contingency_r_max_m=float(k["contingency_r_max_m"]),
        contingency_by_report={"observation": False, "report": True}[k["contingency_clock"]],
        contingency_horizon=int(k["contingency_horizon"]),
        v_max=float(cfg["vehicle"]["v_max"]),
        claims_per_tick=int(k["claims_per_tick"]),
        claim_budget_s=float(k["claim_budget_s"]),
        max_conflicts_reported=int(k["max_conflicts_reported"]),
        tracks_region_max_m=float(k["tracks_region_max_m"]),
        committed_max_hspeed=float(k["committed_max_hspeed"]),
        on_pad_max_m=float(k["on_pad_max_m"]),
        event_buffer=int(k["event_buffer"]),
        free_layers=tuple(int(v) for v in g["free_layers"]),
        classes={n: DroneClass(float(c["ceiling_m"]), float(c["max_wind_mps"]), int(c["payload"]))
                 for n, c in classes.items()},
    )


def rng_stream(seed: int, name: str) -> np.random.Generator:
    """Independent, reproducible random stream per (seed, component name)."""
    return np.random.default_rng([int(seed), zlib.crc32(name.encode())])
