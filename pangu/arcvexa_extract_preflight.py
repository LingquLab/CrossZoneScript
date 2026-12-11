"""Extract the already uploaded ArcVexa archive and run local MC2 preflight."""
import concurrent.futures
import json
import subprocess
import sys

from common import report

HOSTS = ("ma-0", "ma-1", "ma-2")
REMOTE = r'''set -u
archive=/tmp/arcvexa-1003a6212d0445.tar.gz
root=/home/c00996840/ai/ArcVexa
expected=1003a6212d0445e991863caf7984d6c02bb4f974
[ -f "$archive" ] || { echo "missing uploaded archive"; exit 20; }
mkdir -p /home/c00996840/ai
if [ -e "$root" ]; then
  marker="$root/.arcvexa/deployed-commit"
  [ -f "$marker" ] && [ "$(cat "$marker")" = "$expected" ] || { echo "BLOCKED existing target"; exit 21; }
else
  stage="${root}.stage.$$"
  rm -rf "$stage"
  mkdir -p "$stage"
  tar -xzf "$archive" -C "$stage" || { rm -rf "$stage"; exit 22; }
  actual=$(head -1 "$stage/REVISION" | tr -d '\r\n ')
  [ "$actual" = "$expected" ] || { echo "commit mismatch: $actual"; rm -rf "$stage"; exit 23; }
  mkdir -p "$stage/.arcvexa"
  printf '%s\n' "$expected" > "$stage/.arcvexa/deployed-commit"
  mv "$stage" "$root"
fi
mkdir -p "$root/run/scripts/deploy"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
log="$root/run/scripts/deploy/preflight-$stamp.log"
{
  echo "host=$(hostname)"
  echo "commit=$(cat "$root/.arcvexa/deployed-commit")"
  python3 --version 2>&1 || true
  echo "cann_home=${ASCEND_HOME_PATH:-}"
  python3 "$root/arcvexa" --help >/dev/null && echo "arcvexa_help=PASS" || echo "arcvexa_help=FAIL"
  python3 "$root/arcvexa" doctor 2>&1 || true
  python3 "$root/arcvexa" install mc2 --dry-run 2>&1 || true
  python3 - <<'PY'
try:
 import torch
 print('torch_import=PASS version='+str(torch.__version__))
except Exception as e: print('torch_import=FAIL '+type(e).__name__+': '+str(e))
try:
 import torch_npu
 print('torch_npu_import=PASS version='+str(torch_npu.__version__))
except Exception as e: print('torch_npu_import=FAIL '+type(e).__name__+': '+str(e))
PY
  if command -v npu-smi >/dev/null 2>&1; then npu-smi info 2>&1 | head -80; else echo "npu_smi=UNAVAILABLE"; fi
} >"$log" 2>&1
echo "RESULT host=$(hostname) commit=$expected preflight_log=$log"
tail -100 "$log"
'''

def run(host):
    p = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, "bash -s"],
                       input=REMOTE.encode(), capture_output=True, timeout=180)
    return {"host": host, "exit_code": p.returncode,
            "stdout_tail": p.stdout.decode("utf-8", "replace")[-8500:],
            "stderr_tail": p.stderr.decode("utf-8", "replace")[-1500:]}

with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    results = list(pool.map(run, HOSTS))
result = {"read_only_preflight": False, "archive_reused": True, "workloads_launched": False,
          "hosts": results}
assert len(json.dumps(result).encode()) < 32000
report("arcvexa-extract-preflight", result)
if any(x["exit_code"] != 0 for x in results):
    sys.exit(1)
