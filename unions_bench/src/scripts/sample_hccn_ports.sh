#!/usr/bin/env bash
# Copyright (c) 2026 TileXR Project.
# 功能：按 TileXR 实测 SOP 执行单卡逐口 hccn_tool 带宽与 PFC/ECN/重传计数采样。
# 注意：严禁单机同时并发采集 16 个端口（会导致读数偏低）；每次调用仅采单张 NPU 的指定端口列表。
# 用法：
#   bash sample_hccn_ports.sh snapshot <dev_id> <out_file> [ports...]
#   bash sample_hccn_ports.sh bw       <dev_id> <time_ms> <out_file> <u/p...>
set -euo pipefail

MODE="${1:-}"
DEV_ID="${2:-}"

if [[ -z "${MODE}" || -z "${DEV_ID}" ]]; then
    echo "Usage:" >&2
    echo "  $0 snapshot <dev_id> <out_file> [u/p ...]" >&2
    echo "  $0 bw       <dev_id> <time_ms> <out_file> <u/p ...>" >&2
    exit 1
fi

case "${MODE}" in
    snapshot)
        OUT_FILE="${3:?missing out_file}"
        shift 3
        {
            echo "=== HCCN_STAT_SNAPSHOT dev=${DEV_ID} ts_ns=$(date +%s%N) ==="
            if [[ $# -eq 0 ]]; then
                hccn_tool -i "${DEV_ID}" -stat -g 2>&1 || true
            else
                for up in "$@"; do
                    u="${up%/*}"
                    p="${up#*/}"
                    echo "--- PORT=${up} ---"
                    hccn_tool -i "${DEV_ID}" -u "${u}" -p "${p}" -stat -g 2>&1 || true
                done
            fi
        } > "${OUT_FILE}"
        echo "[OK] Saved hccn_tool stat snapshot -> ${OUT_FILE}"
        ;;
    bw)
        TIME_MS="${3:?missing time_ms}"
        OUT_FILE="${4:?missing out_file}"
        shift 4
        if [[ $# -eq 0 ]]; then
            echo "ERROR: provide explicit u/p port list (single NPU only, <= 8 ports)" >&2
            exit 2
        fi
        if [[ $# -gt 8 ]]; then
            echo "WARNING: sampling >8 ports concurrently on one host may cause hccn_tool contention!" >&2
        fi
        : > "${OUT_FILE}"
        PIDS=()
        TMP_DIR="$(mktemp -d)"
        trap 'rm -rf "${TMP_DIR}"' EXIT
        IDX=0
        for up in "$@"; do
            u="${up%/*}"
            p="${up#*/}"
            (
                hccn_tool -g -bandwidth -i "${DEV_ID}" -u "${u}" -p "${p}" -time "${TIME_MS}" 2>&1 |
                    sed "s|^|[NPU=${DEV_ID} PORT=${up}] |" > "${TMP_DIR}/${IDX}.log"
            ) &
            PIDS+=("$!")
            IDX=$((IDX + 1))
        done
        for pid in "${PIDS[@]}"; do
            wait "${pid}" || true
        done
        cat "${TMP_DIR}"/*.log > "${OUT_FILE}"
        echo "[OK] Saved single-NPU hccn_tool bandwidth -> ${OUT_FILE}"
        ;;
    *)
        echo "ERROR: unknown mode '${MODE}' (expected snapshot|bw)" >&2
        exit 1
        ;;
esac
