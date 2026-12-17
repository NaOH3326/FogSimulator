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
  exec setpriv --reuid="${UID_NUM}" --regid="${GID_NUM}" --keep-groups -- "$@"
fi

export HOME="${HOME:-/home/fogsim}"
exec "$@"
