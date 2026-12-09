---
title: How to fix port and uv errors
kind: how-to
---

# How to fix port and uv errors

Three environment failures account for most lost time on this workstation: a port already held by an earlier run,
`uv` refusing to start inside the repository, and the docs build failing on the same filesystem. Each has a short fix.

![Decision flow for five environment errors, each mapped from the exact text to its cause and fix](/diagrams/howto-hb-port-uv-decision.svg)

*Match the error text, not the tool name. The first two rows are runtime/network; rows 3 and 5 are the broken
`/media/ubuntu_data/.venv` ancestor (`uv` and esbuild both walk into it before any project code runs); row 4 is a
separate unreadable global `uv.toml`.*

## A port is already in use

If you started the renderer with `tools/usd/omniverse/run_omniverse.py`, it checks the port first and exits 2 with
`port N is taken by …`; pick another with `--port N` (the script uses the same one), or `run_omniverse.py --status` to see
whether the holder is its own core. `run_omniverse.py --stop` stops the core and the container it started.

The checks refuse to share a core:

```text
FATAL: something already listens on 127.0.0.1:2012; refusing to start a second core
```

and a directly started core exits with:

```text
[core-api] ERROR cannot listen on 127.0.0.1:2000: listen EADDRINUSE: address already in use 127.0.0.1:2000
```

Find the owner and stop it:

```bash
ss -ltnp | grep -E ':2000|:201[0-9]'
pgrep -af "tools/core/serve.mjs"
```

`kill <pid>`, or start elsewhere: pass `--port` to `serve.mjs` or to the check. Default ports are 2012 for M0, M1 and
the against-core check, 2013 for walkers, 2014 for the vehicle pool, 2015 for ground classes, 2016 for the walker pool,
and 2011 for the core that `sim_to_usd.py` records from. The renderer is not given a port of its own; it connects to
the core's.

An interrupted check can leave its container as well as its core. Remove both:

```bash
docker rm -f m0host m1host m1walkers
```

## The renderer starts but the core never sees it

The renderer must reach the core's loopback address, so the container needs the host network. `run_omniverse.py` always
starts it that way and uses one port for both; the notes below are for a hand-started container:

- Compose: the `renderer` service already uses `network_mode: host`.
- Direct `docker run`: pass `--network host`. A default bridge network cannot route to `127.0.0.1` on the host.
- Different core host or port: `VALDADA_CORE_HOST` / `VALDADA_CORE_PORT` with compose, or `--host` / `--port` to
  `kit_host.py`. They must match the core. A mismatch looks like a healthy container with no `render.hello`.

`get_server_info()["renderer"]` stays empty until the hello arrives; that is the quick confirmation.

## uv fails inside the repository

On this workstation every `uv run` whose working directory is under `/media/ubuntu_data` aborts before Python starts:

```text
error: failed to query metadata of symlink `/media/ubuntu_data/.venv`: Input/output error (os error 5)
```

The ancestor entry `/media/ubuntu_data/.venv` is unreadable. Nothing in the repository causes it and nothing in the
repository fixes it; `uv` only has to start outside the tree.

```bash
cd /tmp
uv run --no-config --no-project --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m0.py
```

Pass the script's absolute path; the checks and most tools resolve the repository themselves. The city, tree and far
exporters instead resolve `client/public/...` from the working directory. Do not `cd` into the tree: start `uv` in
`/tmp` and use the launcher in
[Export the city to USD](/how-to/export-usd#start-the-exporters-outside-the-repository-tree), which changes directory
after `uv` has started.

There is no `uv` flag that skips the check (`--isolated`, `--no-sync` and `--frozen` were tested and do not help). If
you can remove the broken symlink, doing so fixes every command at once; otherwise keep using `/tmp`.

## uv aborts on a global config

A global `uv.toml` that `uv` cannot read produces an I/O error before Python runs. Every command in this site passes
`--no-config`; `install.sh` instead exports `UV_NO_CONFIG=1`. Use one of the two:

```bash
uv run --no-config --no-project …
UV_NO_CONFIG=1 uv run --no-project …
```

## The docs site fails to build

`vitepress build` runs esbuild, which walks up from the site directory on the same filesystem and hits the same broken
entry:

```text
error: Cannot read directory "../../..": input/output error
error: Could not resolve ".../docs-vitepress/.vitepress/config.mjs"
```

Build from a copy outside the tree:

```bash
cp -a /media/ubuntu_data/self-project/valdrada/docs-vitepress /tmp/vitepress
cd /tmp/vitepress
npm run build
```

The copy keeps `node_modules`, so no install is needed. The built output is in `/tmp/vitepress/.vitepress/dist`. On a
checkout without the broken ancestor symlink, build in place.

Node itself is unaffected: `node tools/core/serve.mjs` runs fine from the repository, which is why only the Python
tooling and esbuild show this error.

For the checks that print these errors, see [Run the Omniverse checks](/how-to/run-omniverse-checks); the exact
command lines are in [Command lines and environment](/reference/cli-and-env).
