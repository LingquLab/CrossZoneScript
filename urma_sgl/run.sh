#!/usr/bin/env bash
set -eo pipefail
umask 077
cd "$1"
mode=$2
output=$3
bootstrap=$4
index=$5
port=$6
mkdir "$output"
devices=()
for device in 0 1 2 3 4 5 6 7; do
    if ! usage=$(LC_ALL=C timeout 6 npu-smi info -t proc-mem -i "$device" 2>"$output/npu-$device.stderr"); then
        printf 'device=%s state=query_failed\n' "$device" >> "$output/npu-occupancy.log"
    elif grep -Eq 'Process [Ii][Dd][[:space:]]*:' <<< "$usage"; then
        printf 'device=%s state=busy\n' "$device" >> "$output/npu-occupancy.log"
    elif grep -Eq "NPU ID[[:space:]]*:[[:space:]]*$device([[:space:]]|$)|No running processes found" <<< "$usage"; then
        printf 'device=%s state=idle\n' "$device" >> "$output/npu-occupancy.log"
        devices+=("$device")
        if [[ ${#devices[@]} -eq 2 ]]; then break; fi
    else
        printf 'device=%s state=unrecognized\n' "$device" >> "$output/npu-occupancy.log"
    fi
done
if [[ ${#devices[@]} -ne 2 ]]; then
    printf '{"stage":"npu_occupancy","idle":%s,"busy":%s,"query_failed":%s,"unrecognized":%s}\n' \
        "${#devices[@]}" \
        "$(grep -c 'state=busy$' "$output/npu-occupancy.log" || true)" \
        "$(grep -c 'state=query_failed$' "$output/npu-occupancy.log" || true)" \
        "$(grep -c 'state=unrecognized$' "$output/npu-occupancy.log" || true)"
    exit 2
fi
source "$(cat cann-path.txt)" > "$output/cann.log" 2>&1
export LD_LIBRARY_PATH="$PWD/install/lib:$PWD/install/lib64:${LD_LIBRARY_PATH:-}"
export ASCEND_PROCESS_LOG_PATH="$PWD/$output"
printf '%s\n' "${devices[@]}" > "$output/devices.txt"
options=(--devices "${devices[@]}" --port "$port" --timeout 90)
if [[ "$mode" = clos ]]; then
    options+=(--plane clos --nodes 2 --node-index "$index" --comm-ip "$bootstrap")
fi
if [[ "$mode" = fullmesh-wrap* ]]; then
    options+=(--sges 2 --wrap-only)
fi
if [[ "$mode" = fullmesh-wrap-smoke ]]; then
    options+=(--directions read --builders simt)
fi
if [[ "$mode" = fullmesh-smoke ]]; then
    options+=(--directions read --builders simt --sges 1)
fi
status=0
run_cases() {
    python3 source/tools/urma_coalesce_bench/probe/run.py --build build/urma_sgl \
        --output "$output" "${options[@]}" "$@" >> "$output/launcher.log" 2>&1 || status=$?
}
if [[ "$mode" = fullmesh-remaining ]]; then
    run_cases --port "$port" --directions read --builders simt --sges 2 3 4
    run_cases --port "$((port + 12))" --directions read --builders simd
    run_cases --port "$((port + 28))" --directions write
elif [[ "$mode" = fullmesh-wrap-remaining ]]; then
    run_cases --directions read --builders simd
    run_cases --port "$((port + 4))" --directions write
else
    run_cases
fi

python3 - "$output" "$index" "$mode" "$status" <<'PY'
from collections import Counter
import json
from pathlib import Path
import re
import sys

output = Path(sys.argv[1])
index, mode, status = sys.argv[2:]
rows = [json.loads(path.read_text()) for path in sorted(output.glob(f"*/node{index}.json"))]
pass_count = sum(row["passed"] for row in rows)
failures = []
depths = set()
wrap_splits = set()
wrap_verified_ranks = 0
next_phase_ranks = 0
signal_counts = Counter()
cqe_codes = Counter()
cqe_pattern = re.compile(r"CQE error/timeout rank=(\d+) ordinal=(\d+) status_substatus=(\d+)")
signals = {
    "environment": r"RootInfo|rootinfo|libtile-comm.so|error while loading shared libraries",
    "communicator": r"创建 UDMA communicator|comm.*init.*failed",
    "register": r"注册 MR|注册 AIV",
    "compare_wqe": r"WQE 字节差异",
    "cqe": r"CQE error/timeout|CQE owner",
    "payload": r"payload|间隙",
    "sync": r"等待 AIV|同步 rank",
    "runtime": r"507035|aclrtSetDevice|rtKernelLaunch",
}
for row in rows:
    path = output / row["case"]
    events = set()
    for log in sorted(path.glob("rank*.log")):
        lines = log.read_text(errors="replace").splitlines()
        rank_splits = []
        for line in lines:
            if line.startswith("PASS rank="):
                match = re.search(r"sq_depth=(\d+) view_sq_depth=(\d+) cq_depth=(\d+)", line)
                if match:
                    depths.add(tuple(map(int, match.groups())))
            elif line.startswith("WQE rank="):
                match = re.search(r"first_bytes=(\d+) second_bytes=(\d+)", line)
                if match:
                    split = tuple(map(int, match.groups()))
                    wrap_splits.add(split)
                    rank_splits.append(split)
            elif not row["passed"]:
                events.update(name for name, pattern in signals.items() if re.search(pattern, line, re.I))
                if (match := cqe_pattern.search(line)):
                    cqe_codes[int(match[3])] += 1
        wrap_verified_ranks += bool(rank_splits and rank_splits[0] == (64, 64))
        next_phase_ranks += len(rank_splits) > 1
    if not row["passed"]:
        signal_counts.update(events or {"unclassified"})
        failures.append({"case": row["case"], "exit": row["exit"], "signals": sorted(events)})
smoke_cqes = []
if mode == "fullmesh-remaining":
    previous = Path("a5precancheck-fullmesh-smoke/fullmesh-read-simt-sge1-sq0-wrap0")
    for log in sorted(previous.glob("rank*.log")):
        for rank, ordinal, code in cqe_pattern.findall(log.read_text(errors="replace")):
            smoke_cqes.append([int(rank), int(ordinal), int(code)])
expected = {"fullmesh-smoke": 1, "fullmesh": 16, "fullmesh-remaining": 15,
            "fullmesh-wrap": 4, "fullmesh-wrap-smoke": 1, "fullmesh-wrap-remaining": 3, "clos": 16}[mode]
report = {"stage": mode, "cases": len(rows), "passed": pass_count, "expected": expected,
          "devices": list(map(int, (output / "devices.txt").read_text().split())),
          "exit": int(status), "queue_depths": sorted(depths), "wqe_splits": sorted(wrap_splits),
          "failed_examples": failures[:2], "failure_counts": signal_counts,
          "cqe_codes": cqe_codes}
if smoke_cqes:
    report["prior_read_simt_sge1_cqes"] = smoke_cqes
ok = status == "0" and pass_count == expected
if mode.startswith("fullmesh-wrap"):
    ok = ok and wrap_verified_ranks == expected * 2
    report["wrap_verified_ranks"] = wrap_verified_ranks
    report["next_cq_phase_ranks"] = next_phase_ranks
print(json.dumps(report, separators=(",", ":")))
raise SystemExit(0 if ok else 1)
PY
