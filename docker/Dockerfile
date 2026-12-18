FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
# Mesa EGL/GBM + VirtualGL let Webots render on /dev/dri (AMD/Intel iGPU)
# through Xvfb via `vglrun -d egl`; llvmpipe stays available as fallback.
RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb libgl1-mesa-dri libglx-mesa0 libglu1-mesa libxi6 libxmu6 libxrender1 libxrandr2 \
    libglib2.0-0t64 libegl1 libegl-mesa0 libgbm1 libdbus-1-3 libgssapi-krb5-2 libsndio7.0 \
    libxkbcommon0 libxkbcommon-x11-0 libwayland-client0 libwayland-cursor0 libwayland-egl1 \
    libxcb-render0 libxcb-shape0 libxcb-util1 libxcb-xkb1 libxcb-cursor0 \
    fontconfig fonts-dejavu-core mesa-utils util-linux \
    python3 python3-pip python3-venv build-essential gcc g++ make cmake ninja-build \
    bubblewrap ca-certificates wget bzip2 \
    && rm -rf /var/lib/apt/lists/*
# Build nsjail 3.6 (pinned) from source; bubblewrap is installed as fallback.
RUN apt-get update && apt-get install -y --no-install-recommends \
    git autoconf bison flex libprotobuf-dev protobuf-compiler \
    libnl-route-3-dev libseccomp-dev libtool pkg-config \
    && git clone --depth 1 --branch 3.6 --recurse-submodules --shallow-submodules \
         https://github.com/google/nsjail.git /tmp/nsjail \
    && make -C /tmp/nsjail -j"$(nproc)" \
    && install -m 0755 /tmp/nsjail/nsjail /usr/local/bin/nsjail \
    && rm -rf /tmp/nsjail \
    && rm -rf /var/lib/apt/lists/*
# Keep VirtualGL in its own cached layer (download + apt dependency resolution).
RUN apt-get update \
    && wget -q --timeout=120 --tries=3 https://github.com/VirtualGL/virtualgl/releases/download/3.1.2/virtualgl_3.1.2_amd64.deb -O /tmp/virtualgl.deb \
    && apt-get install -y --no-install-recommends /tmp/virtualgl.deb \
    && rm -f /tmp/virtualgl.deb \
    && rm -rf /var/lib/apt/lists/*
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8
ENV HOME=/home/fogsim

# Webots R2025a (fixed version; tarball may extract as webots or webots-*)
RUN wget -q https://github.com/cyberbotics/webots/releases/download/R2025a/webots-R2025a-x86-64.tar.bz2 -O /tmp/webots.tar.bz2 \
    && tar -xjf /tmp/webots.tar.bz2 -C /usr/local \
    && rm -f /tmp/webots.tar.bz2 \
    && if [ ! -d /usr/local/webots ]; then \
         d="$(find /usr/local -maxdepth 1 -mindepth 1 -type d -name 'webots*' | head -n 1)"; \
         if [ -n "$d" ]; then mv "$d" /usr/local/webots; fi; \
       fi \
    && test -x /usr/local/webots/webots
ENV WEBOTS_HOME=/usr/local/webots
ENV PATH=$PATH:/usr/local/webots

# Offline asset cache owned by the unprivileged runtime user (uid 1000).
RUN mkdir -p /home/fogsim/.cache/Cyberbotics/Webots/assets
COPY docker/webots-assets/ /home/fogsim/.cache/Cyberbotics/Webots/assets/

# Locked Python dependencies
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip3 install --break-system-packages -r /app/requirements.txt
# FFmpeg is used by the portal's server-side recorder (three views).
# Keep it before COPY . /app so code-only rebuilds reuse this layer.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
# Pre-populated Webots asset cache (hashed filenames) so scenes load offline
# without trying to download textures/sounds from GitHub at session startup.
COPY docker/webots-assets/ /home/fogsim/.cache/Cyberbotics/Webots/assets/

COPY . /app
ENV FOGSIM_SDK_DIR=/opt/fogsim
RUN mkdir -p /workspace /run/fogsim && touch /run/fogsim/api.sock
RUN bash /app/docker/build_sdk.sh /opt/fogsim \
    && bash /app/docker/build_controllers.sh \
    && cp /app/docker/entrypoint.sh /usr/local/bin/fogsim-entrypoint.sh \
    && chmod +x /usr/local/bin/fogsim-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/fogsim-entrypoint.sh"]
CMD ["uvicorn", "portal.app:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "5"]
