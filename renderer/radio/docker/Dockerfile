# The radio renderer's image: Sionna RT on Python 3.12. Nothing of the repository is copied in; compose mounts it
# read-only at /workspace/valdrada. Dr.Jit loads libcuda and libnvoptix from the host driver, which the NVIDIA runtime
# mounts in with NVIDIA_DRIVER_CAPABILITIES=all; libatomic is a Dr.Jit dependency and libllvm is what it needs to run on the CPU when there is no GPU.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 libllvm19 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir sionna-rt==2.2.1 numpy

ENV NVIDIA_DRIVER_CAPABILITIES=all \
    DRJIT_LIBLLVM_PATH=/usr/lib/x86_64-linux-gnu/libLLVM.so.19.1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /workspace/valdrada/renderer
CMD ["python", "-m", "radio"]
