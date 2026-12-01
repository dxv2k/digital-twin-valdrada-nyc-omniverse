# NVIDIA Omniverse (Isaac Sim 4.5, Kit 106.5) runtime for the Valdrada USD scene.
#
# Public base image, no NGC login: Isaac Sim is installed from pypi.nvidia.com like tools/usd/omniverse/install.sh does.
# Isaac Sim 4.5 needs a host driver of 535 or newer; the CUDA 12.4 base runs on drivers 550 and up.
# By running a container from this image you accept NVIDIA's Omniverse licence (see OMNI_KIT_ACCEPT_EULA in docker-compose.yml).
FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    NVIDIA_VISIBLE_DEVICES=all \
    NVIDIA_DRIVER_CAPABILITIES=all

# X11, GL, Vulkan loader and the libraries the Kit window needs; the NVIDIA Vulkan/GL driver itself is injected by the
# NVIDIA Container Toolkit (NVIDIA_DRIVER_CAPABILITIES=all includes graphics and display).
# The default Ubuntu mirrors (archive.ubuntu.com, security.ubuntu.com) are unreachable from some networks and IPv6 routes are
# sometimes broken: apt uses IPv4 and a mirror that can be changed with --build-arg APT_MIRROR=https://<mirror>/ubuntu
ARG APT_MIRROR=https://mirrors.edge.kernel.org/ubuntu
RUN echo 'Acquire::ForceIPv4 "true";' > /etc/apt/apt.conf.d/99ipv4 \
    && sed -i "s#http://archive.ubuntu.com/ubuntu#${APT_MIRROR}#g; s#http://security.ubuntu.com/ubuntu#${APT_MIRROR}#g" /etc/apt/sources.list \
    && apt-get update && apt-get install -y --no-install-recommends \
        python3.10 python3.10-venv python3-pip ca-certificates curl \
        libvulkan1 libgl1 libegl1 libglu1-mesa libglib2.0-0 \
        libx11-6 libxext6 libxrandr2 libxi6 libxinerama1 libxcursor1 libxt6 libsm6 libice6 \
        libxkbcommon0 libxkbcommon-x11-0 libxcb-xinerama0 libnss3 libasound2 \
        libgomp1 libpython3.10 libatomic1 libxrender1 libxfixes3 libfontconfig1 libfreetype6 libdbus-1-3 \
    && rm -rf /var/lib/apt/lists/*

RUN python3.10 -m venv /opt/isaac
RUN --mount=type=cache,target=/root/.cache/pip \
    /opt/isaac/bin/pip install "isaacsim[all,extscache]==4.5.0.0" \
        --extra-index-url https://pypi.nvidia.com

COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

# Omniverse caches, data and logs live in one volume so the shader cache survives container restarts.
VOLUME /opt/ov
WORKDIR /workspace/valdrada
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
