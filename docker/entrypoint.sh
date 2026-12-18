#!/usr/bin/env bash
# Drop privileges after fixing bind-mount ownership so ./data on the host stays
# editable by the invoking user (FOGSIM_UID/FOGSIM_GID, default 1000:1000).
set -euo pipefail

UID_NUM="${FOGSIM_UID:-1000}"
GID_NUM="${FOGSIM_GID:-1000}"

if [ "$(id -u)" = "0" ]; then
  for d in /data /home/fogsim /tmp/fogsim; do
    if [ -e "$d" ]; then
      chown -R "${UID_NUM}:${GID_NUM}" "$d" 2>/dev/null || true
    fi
  done
  mkdir -p /home/fogsim /tmp/fogsim /tmp/.X11-unix
  chown -R "${UID_NUM}:${GID_NUM}" /home/fogsim /tmp/fogsim 2>/dev/null || true
  chmod 1777 /tmp/.X11-unix 2>/dev/null || true
  export HOME=/home/fogsim
  # This image ships Mesa (Intel/AMD) userspace but not NVIDIA's driver stack.
  # Hide NVIDIA DRM nodes unless explicitly requested, otherwise VirtualGL/EGL
  # may select the unusable NVIDIA render node and stall Webots startup.
  if [ "${FOGSIM_KEEP_NVIDIA_DRI:-0}" != "1" ]; then
    for node in /dev/dri/card* /dev/dri/renderD*; do
      [ -e "$node" ] || continue
      name="$(basename "$node")"
      vendor="$(cat "/sys/class/drm/${name}/device/vendor" 2>/dev/null || true)"
      if [ "$vendor" = "0x10de" ]; then
        rm -f "$node" 2>/dev/null || true
      fi
    done
  fi
  # GPU device nodes often belong to host-specific video/render GIDs. Grant
  # the unprivileged runtime user those supplementary groups dynamically so
  # /dev/dri/card* and renderD* are usable without hard-coding host GIDs.
  DRI_GROUPS=""
  for dev in /dev/dri/card* /dev/dri/renderD*; do
    [ -e "$dev" ] || continue
    gid="$(stat -c '%g' "$dev" 2>/dev/null || true)"
    case "$gid" in ''|*[!0-9]*) continue ;; esac
    case ",${DRI_GROUPS}," in
      *",${gid},"*) ;;
      *) DRI_GROUPS="${DRI_GROUPS:+${DRI_GROUPS},}${gid}" ;;
    esac
  done
  exec setpriv --reuid="${UID_NUM}" --regid="${GID_NUM}" \
    --groups "${GID_NUM}${DRI_GROUPS:+,${DRI_GROUPS}}" -- "$@"
fi

export HOME="${HOME:-/home/fogsim}"
exec "$@"
