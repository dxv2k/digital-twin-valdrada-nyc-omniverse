---
title: How to fix port and uv errors
kind: how-to
---

# How to fix port and uv errors

Fixes for five errors that stop a run before any simulation code executes: a TCP port already held, a renderer that
never reaches the core, `uv` aborting on an unreadable parent directory, `uv` aborting on an unreadable global config,
and the docs build failing on the same parent directory. Match the error text to a section below.

```mermaid
flowchart LR
  S["your script<br/>spatialtwin.Client"] -- "TCP 127.0.0.1:PORT" --> C["core<br/>node tools/core/serve.mjs --port PORT"]
  K["renderer container<br/>kit_host.py --host H --port PORT"] -- "TCP H:PORT, host network" --> C
  U["uv run ..."] -. "walks up from the working directory" .-> V["unreadable .venv in a parent directory<br/>I/O error"]
```

![Decision flow for five environment errors, each mapped from the exact text to its cause and fix](/diagrams/howto-hb-port-uv-decision.svg)

*Match the error text, not the tool name. Rows 3 and 5 come from an unreadable `.venv` in a parent directory, which both
`uv` and esbuild walk into; row 4 is an unreadable global `uv.toml`.*

## A port is already in use

Three programs print this, each in its own words:

| Program | Text | Exit |
|---|---|---|
| `tools/usd/omniverse/run_omniverse.py` | `run_omniverse: port N is taken by …, and it does not speak the Valdrada protocol. Pick another: --port N` | 2 |
| `check_m0.py`, `check_m1.py`, `check_against_core.py` (in `tools/usd/omniverse/valdrada_omni/`) | `FATAL: something already listens on 127.0.0.1:2012; refusing to start a second core` | 2 |
| `node tools/core/serve.mjs` | `[core-api] ERROR cannot listen on 127.0.0.1:2000: listen EADDRINUSE: address already in use 127.0.0.1:2000` | 2 |

1. Find the owner:

   ```bash
   ss -ltnp | grep -E ':2000|:201[0-9]'
   pgrep -af "tools/core/serve.mjs"
   ```

2. Stop it (`kill <pid>`), or use another port: `--port N` on `run_omniverse.py`, `serve.mjs` or the check.
   `run_omniverse.py --status` tells you whether the holder is a core it started, and `run_omniverse.py --stop`
   stops the core and the container it started.

Default ports: 2000 for `serve.mjs`, `run_omniverse.py` and `kit_host.py`; 2012 for `check_m0.py`, `check_m1.py` and
`check_against_core.py`; 2013 `check_m1_walkers.py`; 2014 `check_pools_host.py`; 2015 `check_ground_classes.py`; 2016
`check_walkers_pool_host.py`; 2011 for the core that `tools/usd/sim_to_usd.py` records from.

An interrupted check can leave a container as well as a core:

```bash
docker rm -f m0host m1host m1walkers
```

## The renderer starts but the core never sees it

The container reaches the core at `127.0.0.1:PORT`, so it must share the host's network. `run_omniverse.py` starts it
that way, with the same port for both. For a container you start by hand:

| Setup | What to set |
|---|---|
| Compose | the `core` and `renderer` services in the root `docker-compose.yml` have `network_mode: host`; set `PORT` (default `2000`) to move both programs. The renderer reaches the core at `127.0.0.1`; for a core on another machine use `docker run` with `VALDADA_CORE_HOST` (spelled with one R in the entrypoint; use it as written) |
| `docker run` | pass `--network host`; a bridge network cannot reach `127.0.0.1` on the host |
| Direct `kit_host.py` | `--host` and `--port`, defaults `127.0.0.1` and `2000` |

The host and port must equal the core's. A mismatch gives a running container that never sends `render.hello`. To
check: `spatialtwin.Client("127.0.0.1", 2000).get_server_info()["renderer"]` is `None` until the hello arrives and a
list of renderers afterwards.

## uv fails inside the repository

When a parent directory of the working directory holds an unreadable `.venv` (on the machine this page was written on,
`/media/ubuntu_data/.venv`), every `uv run` started below that directory aborts before Python starts:

```text
error: failed to query metadata of symlink `/media/ubuntu_data/.venv`: Input/output error (os error 5)
```

`uv` looks for a virtual environment in every parent directory, and that entry cannot be read. The repository does not
cause it and cannot fix it. Start `uv` from `/tmp` and pass absolute paths:

```bash
export REPO=/path/to/valdrada       # your checkout
cd /tmp
uv run --no-config --no-project --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_m0.py"
```

The checks find the repository from their own file path. The city, tree and far exporters read `data/...` relative to
the working directory, so they cannot run from `/tmp` as they are; use the launcher in
[Export the city to USD](/how-to/export-usd#start-the-exporters-outside-the-repository-tree), which starts `uv` in
`/tmp` and then changes directory. The flags `--isolated`, `--no-sync` and `--frozen` were tried and do not skip the
check. Removing the unreadable entry fixes every command at once.

## uv aborts on a global config

An unreadable global `uv.toml` also fails before Python runs. Pass `--no-config`, or set `UV_NO_CONFIG=1` (which
`tools/usd/omniverse/install.sh` exports):

```bash
uv run --no-config --no-project …
UV_NO_CONFIG=1 uv run --no-project …
```

## The docs site fails to build

`vitepress build` runs esbuild, which walks up from the site directory into the same unreadable entry:

```text
error: Cannot read directory "../../..": input/output error
error: Could not resolve ".../docs-vitepress/.vitepress/config.mjs"
```

Build from a copy outside the tree. The copy includes `node_modules`, so nothing is installed:

```bash
cp -a "$REPO/docs-vitepress" /tmp/vitepress
cd /tmp/vitepress
npm run build
```

The output is `/tmp/vitepress/.vitepress/dist`. On a machine without the unreadable `.venv`, build in place.

Node is not affected: `node tools/core/serve.mjs` runs from the repository, because only `uv` and esbuild search the
parent directories.

Related: [Run the Omniverse checks](/how-to/run-omniverse-checks), [Command lines and
environment](/reference/cli-and-env).
