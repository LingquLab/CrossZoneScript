#!/usr/bin/env bash
set -euo pipefail
umask 077

job=$1
hidden=$2
index=$3
bootstrap=$4
port=$5
case_timeout=$6
out="$job/hidden-$hidden"
mkdir "$out"
source "$(cat "$job/cann-path.txt")" > "$out/cann.log" 2>&1
export LD_LIBRARY_PATH="$job/install/lib:$job/install/lib64:${LD_LIBRARY_PATH:-}"
export ASCEND_PROCESS_LOG_PATH="$out"
cd "$out"
status=0
python3 "$job/source/tools/urma_coalesce_bench/run_grouped_32p.py" \
    --build "$job/build/urma_sgl" --output "$out" --node-index "$index" --comm-ip "$bootstrap" \
    --port "$port" --hidden "$hidden" --compare-flat --timeout "$case_timeout" > "$out/launcher.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$out/exit-code"

python3 - "$out" "$index" "$hidden" <<'PY'
from itertools import product
import json
import math
from pathlib import Path
import sys

root = Path(sys.argv[1])
index, hidden = map(int, sys.argv[2:])
rows = {}
for bs, direction, pack, mode in product((32, 64, 128, 256, 512), ("read", "write"), range(1, 5), ("group32p", "flat64p")):
    name = f"clos_fullmesh-bs{bs}-{direction}-single-k{pack}-db16-qp16_8-expert_peer-direct-sq0-{mode}-h{hidden}"
    status_path = root / name / f"node{index}.json"
    if not status_path.is_file():
        continue
    node = json.loads(status_path.read_text())
    passed = node["passed"] is True and node["exit"] == [0] * 8
    key = f"{bs}-{direction}-{pack}-{mode}"
    rows[key] = passed
    if not passed or index != 0:
        continue
    result = json.loads(status_path.with_name("result.json").read_text())
    case = result["case"]
    assert case["hidden"] == hidden and case["builder"] == "single" and case["routing"] == "uniform"
    assert case["rank_group_size"] == (32 if mode == "group32p" else 64)
    assert (case["bs"], case["direction"], case["pack"]) == (bs, direction, pack)
    assert result["world"] == result["bandwidth_divisor"] == 64
    assert result["samples"] == 25 and result["alignment"] == "sleep_at_same_stream"
    clos = result["bandwidth_gb_s_per_rank"]["clos"]["mean"]
    assert math.isfinite(clos) and clos > 0
    rows[key] = clos
print(json.dumps({"rows": rows}, separators=(",", ":")))
PY
