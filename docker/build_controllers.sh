#!/usr/bin/env bash
set -euo pipefail

APP_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WEBOTS_HOME="${WEBOTS_HOME:-/usr/local/webots}"
INC="${WEBOTS_HOME}/include/controller/c"
LIB="${WEBOTS_HOME}/lib/controller"

if [[ ! -d "${INC}" ]]; then
  echo "Webots controller headers not found at ${INC}" >&2
  exit 1
fi

CXX="${CXX:-g++}"
CXXFLAGS=(-std=c++17 -O2 -Wall -Wextra -I"${INC}" -I"${APP_ROOT}/controllers/common")
LDFLAGS=(-L"${LIB}" -lController -Wl,-rpath,"${LIB}")

mkdir -p "${APP_ROOT}/controllers/car_bridge" "${APP_ROOT}/controllers/freecam"

"${CXX}" "${CXXFLAGS[@]}" "${APP_ROOT}/controllers/car_bridge/main.cpp" \
  -o "${APP_ROOT}/controllers/car_bridge/car_bridge" "${LDFLAGS[@]}"
"${CXX}" "${CXXFLAGS[@]}" "${APP_ROOT}/controllers/freecam/main.cpp" \
  -o "${APP_ROOT}/controllers/freecam/freecam" "${LDFLAGS[@]}"

chmod +x "${APP_ROOT}/controllers/car_bridge/car_bridge" "${APP_ROOT}/controllers/freecam/freecam"
echo "controllers built in ${APP_ROOT}/controllers/"
