#!/usr/bin/env bash
# Stage the C/Python user SDK into a fixed prefix for the compile/run sandboxes.
# Usage: docker/build_sdk.sh [PREFIX]   (default: /opt/fogsim)
set -euo pipefail

APP_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PREFIX="${1:-/opt/fogsim}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

mkdir -p "${PREFIX}/include/sim" "${PREFIX}/include/car" "${PREFIX}/lib" \
         "${PREFIX}/python/user/api"

# C API + sim_api headers (same layout as user/api, so c_api.h includes work).
cp "${APP_ROOT}/user/api/c_api/c_api.h" "${PREFIX}/include/c_api.h"
cp "${APP_ROOT}/user/api/sim_api/sim_api.h" "${PREFIX}/include/sim_api.h"
cp "${APP_ROOT}/user/api/c_api/sim/c_api_handles.h" "${PREFIX}/include/sim/c_api_handles.h"
cp "${APP_ROOT}/user/api/c_api/car/c_api_handles.h" "${PREFIX}/include/car/c_api_handles.h"

# Prebuilt sim_api shared/static libraries and the sim backend C API archive.
make -C "${APP_ROOT}/user/api/sim_api" all >/dev/null
cp "${APP_ROOT}/user/api/sim_api/build/libsim_api.so" "${PREFIX}/lib/libsim_api.so"
cp "${APP_ROOT}/user/api/sim_api/build/libsim_api.a" "${PREFIX}/lib/libsim_api.a"

cc -O2 -std=c99 -Wall -Wextra -fPIC -DC_API_BACKEND_SIM \
   -I"${APP_ROOT}/user/api/c_api" -I"${APP_ROOT}/user/api/sim_api" \
   -c "${APP_ROOT}/user/api/c_api/sim/c_api_sim.c" -o "${TMP}/c_api_sim.o"
ar rcs "${PREFIX}/lib/libfogsim_c_api.a" "${TMP}/c_api_sim.o"

# Python wrapper package: PYTHONPATH=<prefix>/python allows
# `from user.api import py_api`; SIM_API_LIB points at libsim_api.so.
cp "${APP_ROOT}/user/__init__.py" "${PREFIX}/python/user/__init__.py"
cp "${APP_ROOT}/user/api/__init__.py" "${PREFIX}/python/user/api/__init__.py"
rm -rf "${PREFIX}/python/user/api/py_api"
cp -R "${APP_ROOT}/user/api/py_api" "${PREFIX}/python/user/api/py_api"
find "${PREFIX}/python" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true

chmod -R a+rX "${PREFIX}"
