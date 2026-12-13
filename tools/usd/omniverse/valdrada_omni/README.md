# valdrada_omni — transport and state half of the Omniverse renderer client

Speaks the core's `valdrada.render/0` protocol (docs-vitepress/specs/render-protocol.md) and decodes the actor state it sends, so
that the same code runs on the host without Kit and later inside Isaac Sim / Kit 106.5 as the renderer's front half.
It draws nothing: USD, Replicator, render products and tiles belong to the layers above.

Python 3.10, numpy and the standard library only. `tools/usd/omniverse/valdrada_omni/` contains no `omni`, `isaacsim`,
`pxr` or `usd` import, so it can be unit-tested and driven from a plain Python process.

## Layout

| module | contents |
|---|---|
| `link.py` | `[u32 BE length N][u8 kind][N-1 bytes]` framing (kind 1 JSON, kind 2 blob; `blobs: n` followed by n blobs); a reader thread that connects with a 1 s retry, parses whole messages into a queue and reconnects; sends serialised by a lock from any thread; a fresh-connection edge so the caller sends `render.hello` again; pending-capture bookkeeping and `cancel_pending()` for `renderer_exiting`. Mirrors Unreal's `FValdradaLink`. |
| `protocol.py` | message constants, `hello_params(...)`, `loaded_params(...)`, `result_params(...)`, `error_result_params(...)`, `build_result(...)`, the plane encoders (`rgba8`, `class_u8`, `instance_rgba8`, `depth_f32`) and the parsers `parse_load` / `parse_state` / `parse_capture` / `parse_hello` / `parse_error`. Instance ids: `code = id * 3635641 mod 2^24`, `id = code * 5029001 mod 2^24` (`ID_MUL` / `ID_INV`). |
| `actors.py` | `parse_frame_block(blob)` decodes the ATRK v1 frame block of `render.state` (52-byte vehicles, 44-byte walkers, signal bytes, 72-byte train cars) with `numpy.frombuffer` structured dtypes; `FrameBlock` exposes ids, positions, quaternions/yaws, speeds, wheel spin, steering, bend, lamps, kind index, gait phase, amplitude and pace; `ActorTable` applies `actors.add` / `actors.remove` and the frame block and returns an `ActorDiff` (adds, removes, moved vehicle/walker/train ids). Frames are the tiles': metres, x east, y up, z south. `api_to_tile` / `tile_to_api` convert API poses (x east, y north, z up). |
| `client.py` | `RendererClient`: sends `render.hello`, answers `render.load` with `render.loaded` (echoing `seq`, pending from `on_load`, 0 by default), decodes `render.state` into the table and calls `on_state`, answers `render.capture` from `on_capture` with `render.result`; `SolidCapture` is the stub handler that returns synthetic planes. |
| `__main__.py` | `python -m valdrada_omni --host 127.0.0.1 --port 2000` runs the client with the stub handler. |
| `check_against_core.py` | starts the real headless core on port 2012, attaches this client, drives a taxi + RGB camera through the Python API and asserts hello, load, state and capture behaviour end to end. |
| `check_unsupported_outputs.py` | starts the real headless core on port 2061 and checks the documented failure for an output the renderer does not serve: with rgb/depth/semantic only, `world.tick()` raises `needs_renderer` for instance/bounding-box sensors while the served sensors still deliver, and a renderer that serves everything is unchanged. |

`handlers` may be a dict or an object with any of `on_hello`, `on_load`, `on_state`, `on_capture`, `on_error`.

## Running without Kit

```sh
cd tools/usd/omniverse
python -m valdrada_omni --host 127.0.0.1 --port 2000     # Ctrl-C stops; outstanding captures answered renderer_exiting
```

Against the real core (needs `node` and the repo's node_modules; `uv` supplies numpy for the host Python):

```sh
cd tools/usd/omniverse
uv run --no-config --no-project --with numpy python valdrada_omni/check_against_core.py
```

The check starts `node tools/core/serve.mjs --port 2012 --start-lat 40.80955 --start-lon -73.95905 --seed 1
--idle-fps 0` with `DISPLAY` removed, spawns `vehicle.taxi2` on autopilot near W 120th St & Amsterdam Ave with a
1280x720 `sensor.camera.rgb`, ticks 20 times and checks: the hello is accepted, `render.load` arrives and
`world.wait_until_loaded()` returns, every tick has a decoded vehicle table with the spawned id within 1 cm of
`actor.get_transform()` in the tile frame, every capture carries the camera pose and group fields, and `camera.listen`
fires once per tick on the stub's synthetic rgba8 frames. It prints the hello answer, a message-count/timing summary
and stops the core and client.

## Where the Kit side plugs in

The USD layer is a set of handlers; `client.py` never touches a stage.

1. **Host loop.** Construct `RendererClient(host, port, handlers=renderer)` inside the `SimulationApp` process. For a
   standalone Kit app whose loop is yours, do **not** call `start()`: call `client.link.start()` once and then
   `client.pump()` on every `simulation_app.update()`, so every handler runs on Kit's main thread and USD writes are
   legal. If the client runs on its own thread (`client.start()`), handlers run there: hand diffs and capture requests
   to the main thread through a queue and write USD only there (`ActorTable` itself is only touched on the dispatch
   thread).

2. **`on_hello(hello)`** — build the renderer's tables once: the class table (`protocol.class_names(hello)`), the
   vehicle kinds (`hello.vehicle_kinds`: size, wheelbase, hubs, articulated pivot), the walker variants
   (`hello.walker_variants`) and the environment. Keep `hello.formats` for the capture side.

3. **`on_load(load)`** — the USD layer resolves `load.tiles` (or `cells` / `chunks` later) to payloads and returns the
   number still loading; Kit may not report textures and shader compilation as done immediately, so pending stays > 0
   until then and `world.wait_until_loaded` waits. `load.seq` is echoed by the client automatically.

4. **`on_state(table)`** — write the frame: `table.diff` has `adds` (bind a pooled actor prim to the id and its static
   fields), `removes` (hide/unbind), and the ids whose body pose moved (`moved_vehicles` / `moved_walkers` /
   `moved_trains`). `table.vehicles` / `walkers` / `trains` are the tick's structured numpy rows, `table.by_id(id)` the
   merged static + per-tick record, `table.signal_states()` the junction bytes decoded with the core's signal list.
   Poses are already in the USD stages' frame (x east, y up, z south, metres); a vehicle faces +z with its left at +x,
   a walker faces +z at yaw 0, and a train car faces +x. The frame block carries only a per-session kind index: the
   client registers `hello.vehicle_kinds` with `table.set_kinds(...)` on the hello, so `table.kind_name(kind_index)` /
   `table.vehicle_kind_names()` resolve it to the prototype key (`out/usd/vehicles/<kind>.usda`) and
   `table.kind_entry(...)` gives its size, wheelbase, hubs and articulated pivot. A vehicle's quaternion applies directly
   to the prototype's native frame (metres, +Y up, +Z forward, +X left); wheels turn by `spin`, the front pair steers by
   `steer` inside the steered frame, an articulated rear body by `bend`, and lamps follow the `lamps` byte (brake = tail).
   Pooled prims, one `Sdf.ChangeBlock` per tick are proposal §3. Parked vehicles arrive as `actors.add`
   `type: "parked"` and never appear in the frame block (their `kind` name and pose are in the add record).

5. **`on_capture(request)`** — `request.camera` holds `pos` and `quat` in the tile frame, `fov_y_deg`, `aspect`,
   `near`, `far`; `request.transform` is the same group in the API frame; `request.outputs` is the plane order,
   `request.width` / `height` the image size, `request.exposure` the RGB camera's metering. Render, then encode with
   `protocol.rgba8` (H x W x 4), `class_u8` (semantic ids), `instance_rgba8_from_ids` (road-user label ids -> codes),
   `depth_f32` (metres along the view axis, little-endian) and return `CaptureReply(params, blobs)` or
   `protocol.build_result(request, planes, labels=..., depth_max=...)`. `labels` travel in the params with no blob.
   An output the renderer cannot serve is answered with `protocol.error_result_params(request.capture,
   "unsupported_output", ...)`; the core then reports `needs_renderer` for that sensor.

6. **Shutdown.** `client.stop()` answers every capture the core still waits for with
   `renderer_exiting` and closes the socket, as Unreal's `EndPlay` does. Call it before the Kit process exits.

What this half deliberately does not do: resolve load sets to USD, draw actors, run Replicator, manage render
products, or stream tiles. `SolidCapture` exists only to prove the capture path on the host.
