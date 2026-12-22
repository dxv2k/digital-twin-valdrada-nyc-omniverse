# Radio renderer

Serves the `cir` output of `sensor.radar.uwb` with Sionna RT: a `valdrada.render/0` client like the Omniverse renderer.
It traces the test room (`channel.py`) with one target per `static.patient`.

With Docker (NVIDIA Container Toolkit), from the repository root:

    docker compose --profile radio up -d core radio
    RADIO_GPU=1 docker compose --profile radio up -d core radio    # one GPU, by its nvidia-smi index
    docker compose logs -f radio

On the host (Python 3.12 with `sionna-rt==2.2.1` and numpy), against a running core:

    cd renderer && python -m radio --host 127.0.0.1 --port 2000

To pick a GPU on the host by its `nvidia-smi` index, set `CUDA_DEVICE_ORDER=PCI_BUS_ID` with `CUDA_VISIBLE_DEVICES`
(CUDA's default order is fastest first).

Flags: `--origin x,y,z` (floor centre of the room, API world frame, default `0,0,0`), `--every 10` (seconds between
stat lines, 0 for none). `--host` and `--port` default to `VALDADA_CORE_HOST` and `VALDADA_CORE_PORT`.
`--save-captures DIR --save-frames F1,F2,...|all` writes those captures as `capture_<frame>_<sensor>.json` files, which
[`python -m radio.visualize room --capture`](../../docs/how-to/render-rays-and-radio-maps.md) draws.

The stat line ends with the renderer's GPU memory. In a container the driver lists host process ids, so it is reported
only when one compute process is on the visible GPUs, and as `unmeasured` otherwise.
