#!/usr/bin/env bash
set -e
umask 077
cd "$1"
dir=hccl-qualify-dev0-1
stage=setup
trap 'rc=$?; printf "{\"stage\":\"%s\",\"exit\":%s}\n" "$stage" "$rc"; exit "$rc"' ERR
mkdir -p "$dir"
if [[ -e "$dir/launched" ]]; then
    printf '{"stage":"already_launched"}\n'
    exit 3
fi
stage=occupancy
for device in 0 1; do
    usage=$(LC_ALL=C timeout 6 npu-smi info -t proc-mem -i "$device" 2>"$dir/npu-$device.stderr")
    if grep -Eq 'Process [Ii][Dd][[:space:]]*:' <<< "$usage" ||
        ! grep -Eq "NPU ID[[:space:]]*:[[:space:]]*$device([[:space:]]|$)|No running processes found" <<< "$usage"; then
        printf '{"stage":"occupancy","device":%s}\n' "$device"
        exit 2
    fi
done
stage=cann_setup
source "$(cat cann-path.txt)" > "$dir/cann.log" 2>&1
stage=tool_search
binary=
shopt -s nullglob
for candidate in "$ASCEND_HOME_PATH"/tools/hccl_test/{bin/,}all_reduce_test \
    /usr/local/Ascend/cann-9.2.0/tools/hccl_test/{bin/,}all_reduce_test \
    /usr/local/Ascend/*/tools/hccl_test/bin/all_reduce_test; do
    if [[ -x "$candidate" ]]; then binary=$candidate; break; fi
done
mpi=$(command -v mpirun || command -v mpiexec || true)
if [[ -z "$mpi" ]]; then
    for candidate in /usr/bin/mpirun* /usr/bin/mpiexec* /usr/local/bin/mpirun* \
        /home/mpich/bin/mpirun /usr/local/mpich/bin/mpirun /opt/*/bin/mpirun \
        /usr/local/mpi*/bin/mpirun /root/*/bin/mpirun; do
        if [[ -x "$candidate" ]]; then mpi=$candidate; break; fi
    done
fi
if [[ -z "$binary" ]]; then printf '{"stage":"hccl_binary_missing"}\n'; exit 3; fi
if [[ -z "$mpi" ]]; then
    mpi_link=absent
    if ldd "$binary" | grep -Eiq 'libmpi|libmpich'; then mpi_link=required; fi
    printf '{"stage":"mpi_launcher_missing","mpi_link":"%s"}\n' "$mpi_link"
    exit 3
fi
mpi_root=$(dirname "$(dirname "$(realpath "$mpi")")")
export LD_LIBRARY_PATH="$mpi_root/lib:$mpi_root/lib64:${LD_LIBRARY_PATH:-}"
stage=check_cli
timeout 12 "$binary" -h > "$dir/help.log" 2>&1 || true
grep -qi 'aiv_only' "$dir/help.log"
timeout 12 "$mpi" --version > "$dir/mpi.log" 2>&1
export ASCEND_RT_VISIBLE_DEVICES=0,1 ASCEND_PROCESS_LOG_PATH="$PWD/$dir"
mpi_flags=()
if grep -Eqi 'Open MPI|OpenRTE' "$dir/mpi.log"; then
    mpi_flags+=(--allow-run-as-root --stdin none)
fi
command=("$mpi" "${mpi_flags[@]}" -n 2 "$binary" -p 2 -b 8K -e 8K -f 2 -d fp32 -o sum -n 2 -w 1 -c 1 -a aiv_only)
printf '%q ' "${command[@]}" > "$dir/command.txt"
printf '\n' >> "$dir/command.txt"
sha256sum "$binary" > "$dir/binary-identity.txt"
printf 'devices=0,1 topology=single_node mode=aiv_only toolkit=%s\n' "$ASCEND_HOME_PATH" > "$dir/environment.txt"
if [[ -r /usr/local/Ascend/driver/version.info ]]; then
    sed -nE '/^[Vv]ersion=[[:alnum:].+_-]+$/p' /usr/local/Ascend/driver/version.info >> "$dir/environment.txt"
fi
stage=run
date -Is > "$dir/launched"
status=0
timeout --kill-after=10 95 "${command[@]}" > "$dir/run.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$dir/exit.txt"
python3 - "$dir/run.log" "$status" <<'PY'
import json
from pathlib import Path
import re
import sys

text = Path(sys.argv[1]).read_text(errors="replace")
status = int(sys.argv[2])
ranks = sorted({int(n) for n in re.findall(r"rank\s*[:=]?\s*(\d+)", text, re.I)})
success = sum("check" in line.lower() and bool(re.search(r"\bsuccess\b|\bpass\b", line, re.I))
              for line in text.splitlines())
failure = sum(bool(re.search(r"\bfail(?:ed|ure)?\b|\berror\b|mismatch", line, re.I))
              for line in text.splitlines())
rows = sum(bool(re.match(r"\s*8192\s+", line)) for line in text.splitlines())
print(json.dumps({"stage": "ran", "exit": status, "ranks_mentioned": ranks,
                  "correctness_success_lines": success, "failure_lines": failure,
                  "payload_size_rows": rows}, separators=(",", ":")))
sys.exit(0 if status == 0 and success and not failure else 1)
PY
