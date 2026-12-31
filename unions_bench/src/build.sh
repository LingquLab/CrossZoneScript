#!/usr/bin/env bash
# Copyright (c) 2026 TileXR Project.
# 功能：独立构建与安装 tools/unions_bench（MEM / URMA 双后端纯 AICore 压测程序）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TILEXR_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
ENABLE_SIMT="${TILEXR_UNIONS_ENABLE_SIMT:-OFF}"
BUILD_DIR="${SCRIPT_DIR}/build"
INSTALL_DIR="${SCRIPT_DIR}/install"

if [[ -f "${TILEXR_ROOT}/scripts/common_env.sh" ]]; then
    # shellcheck disable=SC1091
    source "${TILEXR_ROOT}/scripts/common_env.sh"
fi

cmake -S "${SCRIPT_DIR}" -B "${BUILD_DIR}" \
    -DTILEXR_UNIONS_ENABLE_SIMT="${ENABLE_SIMT}" \
    -DCMAKE_INSTALL_PREFIX="${INSTALL_DIR}"

cmake --build "${BUILD_DIR}" -j"$(nproc)"
cmake --install "${BUILD_DIR}"

echo "[OK] Built tilexr_unions_bench -> ${INSTALL_DIR}/bin/tilexr_unions_bench (SIMT=${ENABLE_SIMT})"
