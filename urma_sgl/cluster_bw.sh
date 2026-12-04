#!/usr/bin/env bash
set -eo pipefail
umask 077
action=$1
job=$2
digest=$3
shift 3
cd "$job"

if [[ "$action" = build ]]; then
    if [[ -x build/urma_sgl/urma_bench && -s build/urma_sgl/urma_coalesce_kernel.o &&
          -s archive-sha256.txt && "$(cat archive-sha256.txt)" = "$digest" ]]; then
        printf 'stage=built_existing\n'
        exit 0
    fi
    test ! -e source
    bash build.sh "$job" "$digest"
    test -x build/urma_sgl/urma_bench
    printf '%s\n' "$digest" > archive-sha256.txt
    printf 'stage=built_benchmark\n'
    exit 0
fi

test "$(cat archive-sha256.txt)" = "$digest"
test -x build/urma_sgl/urma_bench
test -s build/urma_sgl/urma_coalesce_kernel.o
out=$1
index=$2
expect=$3
shift 3
mkdir "$out"
source "$(cat cann-path.txt)" > "$out/cann.log" 2>&1
export LD_LIBRARY_PATH="$PWD/install/lib:$PWD/install/lib64:${LD_LIBRARY_PATH:-}"
export ASCEND_PROCESS_LOG_PATH="$PWD/$out"
status=0
python3 source/tools/urma_coalesce_bench/run.py --build build/urma_sgl --output "$out" "$@" \
    > "$out/launcher.log" 2>&1 || status=$?
python3 - "$out" "$index" "$expect" "$status" <<'PY'
from collections import Counter
import json
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
index, expect, status = map(int, sys.argv[2:])
summaries = [json.loads(path.read_text()) for path in sorted(root.glob(f"*/node{index}.json"))]
failures = [case for case in summaries if not case["passed"]]
signals = {
    "communicator": r"创建 communicator|comm.*init.*failed",
    "rootinfo": r"RootInfo|rootinfo",
    "stream_timeout": r"等待 AIV|507035|SynchronizeStreamWithTimeout",
    "payload": r"payload mismatch|校验 payload|数据不一致",
    "capacity": r"队列容量",
    "registration": r"注册 MR|注册 AIV",
    "qp": r"Shared QP",
}
failure_kinds = Counter()
for case in failures[:8]:
    categories = set()
    for log in (root / case["name"]).glob("rank*.log"):
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 8192))
            data = stream.read(8192).decode(errors="replace")
        categories.update(name for name, pattern in signals.items() if re.search(pattern, data, re.I))
    failure_kinds.update(categories or {"unclassified"})
report = {"cases": len(summaries), "passed": len(summaries) - len(failures),
          "exit": status, "failure_kinds": failure_kinds,
          "failed_cases": [{"case": row["name"], "exit": row.get("exit")} for row in failures[:2]]}
if index == 0:
    peaks = {}
    for path in root.glob("*/result.json"):
        result = json.loads(path.read_text())
        case = result["case"]
        key = ":".join(case[field] for field in ("scenario", "direction", "builder"))
        bw = result["bandwidth_gb_s"]
        if key not in peaks or bw["total"]["median"] > peaks[key]["median_gb_s"]:
            peaks[key] = {
                "bs": case["bs"], "pack": case["pack"], "batch": case["batch"],
                "median_gb_s": round(bw["total"]["median"], 3),
                "p95_gb_s": round(bw["total"]["p95"], 3),
                "max_gb_s": round(bw["total"]["max"], 3),
                "median_us": round(result["slowest_rank_us"]["median"], 3),
                "plane_median_gb_s": {plane: round(value["median"], 3)
                                     for plane, value in bw.items() if plane != "total"},
            }
    report["peaks"] = peaks
print(json.dumps(report, separators=(",", ":")))
sys.exit(0 if status == 0 and len(summaries) == expect and not failures else 1)
PY
