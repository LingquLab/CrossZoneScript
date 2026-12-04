#!/usr/bin/env bash
set -euo pipefail
umask 077
job=$1
group=$2
index=$3
nodes=$4
shift 4
out="$job/groups/$group"
mkdir -p "$job/groups"
mkdir "$out"
source "$(cat "$job/cann-path.txt")" > "$out/cann.log" 2>&1
export LD_LIBRARY_PATH="$job/install/lib:$job/install/lib64:${LD_LIBRARY_PATH:-}"
export ASCEND_PROCESS_LOG_PATH="$out"
cd "$out"
status=0
python3 "$job/source/tools/urma_coalesce_bench/run.py" --build "$job/build/urma_sgl" \
    --output "$out" --node-index "$index" --nodes "$nodes" "$@" \
    > "$out/launcher.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$out/exit-code"

python3 - "$out" "$index" "$nodes" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
index, nodes = map(int, sys.argv[2:])
rows = {}
for direction in ("read", "write"):
    for pack in range(1, 5):
        key = f"{direction}{pack}"
        matches = list(root.glob(f"clos_fullmesh-bs*-{direction}-simt-k{pack}-*/node{index}.json"))
        if len(matches) != 1:
            continue
        path = matches[0]
        node = json.loads(path.read_text())
        passed = node["passed"] is True and node["exit"] == [0] * 8
        rows[key] = {"passed": passed}
        if passed and index == 0:
            evidence = json.loads(path.with_name("result.json").read_text())
            assert evidence["world"] == evidence["bandwidth_divisor"] == nodes * 8
            assert evidence["samples"] == 25 and evidence["alignment"] == "sleep_at_same_stream"
            rows[key].update(case=evidence["case"], bandwidth=evidence["bandwidth_gb_s_per_rank"])
print(json.dumps({"exit": int((root / "exit-code").read_text()), "rows": rows},
                 separators=(",", ":")))
PY
