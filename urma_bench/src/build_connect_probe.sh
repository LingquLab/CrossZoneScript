#!/usr/bin/env bash
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SDK="${ASCEND_HOME_PATH:-${ASCEND_TOOLKIT_HOME:-/usr/local/Ascend/ascend-toolkit/latest}}"
OUT="${1:-$SCRIPT_DIR/urma_bench_connect.so}"

INCLUDE_FILE="$(find -L "$SDK" -maxdepth 6 -path '*/hccl/hccl_rank_graph.h' -print -quit)"
LIB_FILE="$(find -L "$SDK" -maxdepth 6 -name libhccl.so -print -quit)"

if [[ -z "$INCLUDE_FILE" || -z "$LIB_FILE" ]]; then
    echo "ERROR: Could not locate CANN HCCL headers or libhccl.so under SDK=$SDK" >&2
    exit 1
fi

INC_DIR="$(dirname "$(dirname "$INCLUDE_FILE")")"
LIB_DIR="$(dirname "$LIB_FILE")"

echo "Building $OUT"
echo "  SDK=$SDK"
echo "  INC_DIR=$INC_DIR"
echo "  LIB_DIR=$LIB_DIR"

g++ -std=c++17 -Wall -Wextra -O2 -fPIC -shared \
    -I"$SCRIPT_DIR" \
    -I"$INC_DIR" \
    "$SCRIPT_DIR/urma_bench_connect.cpp" \
    -L"$LIB_DIR" -lascendcl -lhccl_fwk -lhccl -lhcomm -lc_sec \
    -Wl,-z,defs \
    -o "$OUT"

sha256sum "$OUT"
