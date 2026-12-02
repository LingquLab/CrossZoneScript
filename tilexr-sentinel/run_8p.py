"""Check whether both endpoints share storage and run the bounded single-node test."""
import re
import subprocess
import sys
import uuid

from stage import ROOT, REVISION, ssh

SCRIPT = rb'''
set -e
source "$(cat toolkit.path)" > runtime-env.log 2>&1
export LD_LIBRARY_PATH="$PWD/install/lib:$PWD/install/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}"
export ASCEND_GLOBAL_LOG_LEVEL=3
idle() {
    for device in {0..7}; do
        status=$(timeout 3s npu-smi info -t proc-mem -i "$device") || return 1
        case "$status" in *"No process in device"*) ;; *) return 1;; esac
    done
}
if ! idle; then echo STAGE=devices_busy_or_unknown; exit 0; fi
out=$(mktemp -d "$PWD/green-8p.XXXXXX")
base=(install/bin/tilexr-unitest --case alltoall_mem --devices 0,1,2,3,4,5,6,7 --init-timeout 19 --timeout 4 --exit-timeout 8)
for mode in perf correctness; do
    if ! idle; then echo STAGE=devices_busy_or_unknown; exit 0; fi
    if test "$mode" = perf; then args=(--warmup 30 --iterations 300 --batches 5); else args=(--iterations 300 --check-schedule every_iteration); fi
    code=0
    timeout -k 2s 33s "${base[@]}" --mode "$mode" "${args[@]}" --output-dir "$out/$mode" > "$out/$mode.log" 2>&1 || code=$?
    python3 - "$mode" "$out/$mode/result.json" "$code" <<'EOF'
import json
from pathlib import Path
import sys
mode, name, code = sys.argv[1:]
path = Path(name)
report = json.loads(path.read_text()) if path.is_file() else {}
status = report.get("status", "unknown")
error = report.get("error") or ""
measurement = report.get("measurement", {})
summary = measurement.get("maximum_rank_batch_average_us", {}).get("summary", {})
print(f"mode={mode} exit={code} status={status} release_timeout={error.startswith('release timed out')}"
      f" batches={len(report.get('host_batches', []))} last_passed={report.get('last_passed_checkpoint', 0)}"
      f" median_us={summary.get('median_us', 0):.3f} min_us={summary.get('min_us', 0):.3f} max_us={summary.get('max_us', 0):.3f}")
EOF
done
if idle; then echo RELEASED; else echo STAGE=release_unconfirmed; fi
'''

def main():
    marker = ".shared-check-" + uuid.uuid4().hex
    try:
        ssh(30138, f"cd {ROOT} && touch {marker}", timeout=15)
        same = ssh(31414, f"if test -f {ROOT}/{marker}; then echo yes; else echo no; fi", timeout=15)
        print("shared_work_directory=" + same.decode().strip())
    except (OSError, subprocess.SubprocessError):
        print("shared_work_directory=unknown")
    finally:
        try:
            ssh(30138, f"rm -f {ROOT}/{marker}", timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
    print(f"revision={REVISION} ranks=8 bytes_per_peer=2048")
    try:
        output = ssh(30138, f"cd {ROOT} && bash -s", stdin=SCRIPT, timeout=110).decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        print("STAGE=ssh_execution")
        return 0
    allowed = re.compile(r"(?:STAGE=[a-z_]+|RELEASED|mode=(?:perf|correctness) exit=\d+ status=[a-z_]+ release_timeout=(?:True|False) batches=\d+ last_passed=\d+ median_us=\d+\.\d+ min_us=\d+\.\d+ max_us=\d+\.\d+)")
    for line in output.splitlines():
        if allowed.fullmatch(line):
            print(line)
    return 0

if __name__ == "__main__":
    sys.exit(main())
