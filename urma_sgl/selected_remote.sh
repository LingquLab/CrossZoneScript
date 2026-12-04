#!/usr/bin/env bash
set -eo pipefail
umask 077
action=$1
job=$2
shift 2

if [[ "$action" = occupancy ]]; then
    own=$1
    export LC_ALL=C
    for dev in {0..7}; do
        (
            state=unknown
            if usage=$(timeout 5 npu-smi info -t proc-mem -i "$dev" 2>/dev/null); then
                pids=$(sed -nE 's/^[[:space:]|]*Process [Ii][Dd][[:space:]]*:[[:space:]]*([0-9]+).*/\1/p' <<< "$usage")
                if [[ -n "$pids" ]]; then
                    state=idle
                    while read -r pid; do
                        exe=$(readlink "/proc/$pid/exe" 2>/dev/null || :)
                        if [[ -n "$own" && "$exe" = "$own" ]]; then
                            continue
                        fi
                        state=busy
                    done <<< "$pids"
                elif grep -Eqi 'Process [Ii][Dd][[:space:]]*:' <<< "$usage"; then
                    state=unknown
                elif grep -Eq "NPU ID[[:space:]]*:[[:space:]]*$dev([[:space:]]|$)|No running processes found" <<< "$usage"; then
                    state=idle
                fi
            fi
            printf '%s %s\n' "$dev" "$state"
        ) &
    done
    wait
    exit 0
fi

cd "$job"
if [[ "$action" = build ]]; then
    digest=$1
    if [[ -x build/urma_sgl/urma_bench && -s build/urma_sgl/urma_coalesce_kernel.o &&
          -s archive-sha256.txt && "$(cat archive-sha256.txt)" = "$digest" ]]; then
        printf 'built_existing\n'
        exit 0
    fi
    bash build.sh "$job" "$digest"
    test -x build/urma_sgl/urma_bench
    printf '%s\n' "$digest" > archive-sha256.txt
    printf 'built\n'
    exit 0
fi

attempt=$1
name=$2
index=$3
shift 3
out="$job/attempts/$attempt"
if [[ "$action" = run ]]; then
    mkdir -p attempts
    mkdir "$out"
    source "$(cat cann-path.txt)" > "$out/cann.log" 2>&1
    export LD_LIBRARY_PATH="$job/install/lib:$job/install/lib64:${LD_LIBRARY_PATH:-}"
    export ASCEND_PROCESS_LOG_PATH="$out"
    cd "$out"
    status=0
    python3 "$job/source/tools/urma_coalesce_bench/run.py" --build "$job/build/urma_sgl" \
        --output "$out" --node-index "$index" "$@" > "$out/launcher.log" 2>&1 || status=$?
    printf '%s\n' "$status" > "$out/exit-code"
fi
python3 - "$out" "$name" "$index" <<'PY'
import json
from pathlib import Path
import sys

out = Path(sys.argv[1])
name, index = sys.argv[2:]
root = out / name
def validation_failed():
    for path in root.glob("rank*.log"):
        with path.open("rb") as log:
            log.seek(max(0, path.stat().st_size - 8192))
            tail = log.read()
        if "payload 校验失败".encode() in tail or "正式用例参数无效".encode() in tail:
            return True
    return False


try:
    status = int((out / "exit-code").read_text())
    node = json.loads((root / f"node{index}.json").read_text())
except (OSError, ValueError):
    print(json.dumps({"status": "incomplete", "validation_failed": validation_failed()}))
    sys.exit(0)
if status == 0 and node["name"] == name and node["passed"] is True and node["exit"] == [0] * 8:
    result = {"status": "passed"}
    if index == "0":
        evidence = json.loads((root / "result.json").read_text())
        if evidence["world"] != 64 or evidence["samples"] != 25 or evidence["bandwidth_divisor"] != 64:
            sys.exit(4)
        result["bandwidth_gb_s_per_rank"] = evidence["bandwidth_gb_s_per_rank"]
        result["alignment"] = evidence["alignment"]
else:
    result = {"status": "failed", "rank_exit": node.get("exit"), "launcher_exit": status,
              "validation_failed": validation_failed()}
print(json.dumps(result, separators=(",", ":")))
PY
