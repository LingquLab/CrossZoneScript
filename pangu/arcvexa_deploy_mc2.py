"""Deploy ArcVexa to the three green hosts and run bounded read-only preflight."""
import argparse
import concurrent.futures
import json
import pathlib
import shlex
import subprocess
import sys

from common import report

HOSTS = ("ma-0", "ma-1", "ma-2")
URL = "https://github.com/LingquLab/ArcVexa.git"
COMMIT = "1003a6212d0445e991863caf7984d6c02bb4f974"
REMOTE = r'''set -u
root=/home/c00996840/ai/ArcVexa
expected=1003a6212d0445e991863caf7984d6c02bb4f974
url=https://github.com/LingquLab/ArcVexa.git
mkdir -p /home/c00996840/ai
if [ ! -d "$root/.git" ]; then
  if [ -e "$root" ]; then echo "BLOCKED existing non-git target: $root"; exit 20; fi
  git clone --branch main --depth 1 "$url" "$root" >/tmp/arcvexa-clone.log 2>&1 || { tail -30 /tmp/arcvexa-clone.log; exit 21; }
else
  remote=$(git -C "$root" remote get-url origin 2>/dev/null || true)
  dirty=$(git -C "$root" status --porcelain 2>/dev/null || true)
  case "$remote" in https://github.com/LingquLab/ArcVexa.git|git@github.com:LingquLab/ArcVexa.git) ;; *) echo "BLOCKED unexpected origin: $remote"; exit 22;; esac
  if [ -n "$dirty" ]; then echo "BLOCKED dirty existing checkout"; exit 23; fi
  git -C "$root" fetch --depth 1 origin main >/tmp/arcvexa-fetch.log 2>&1 || { tail -30 /tmp/arcvexa-fetch.log; exit 24; }
  git -C "$root" checkout --detach "$expected" >/dev/null 2>&1 || { echo "checkout expected commit failed"; exit 25; }
fi
actual=$(git -C "$root" rev-parse HEAD)
[ "$actual" = "$expected" ] || { echo "commit mismatch: $actual"; exit 26; }
mkdir -p "$root/run/scripts/deploy"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
log="$root/run/scripts/deploy/preflight-$stamp.log"
{
  echo "host=$(hostname)"
  echo "commit=$actual"
  echo "python=$(command -v python3 || true)"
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
echo "RESULT host=$(hostname) commit=$actual preflight_log=$log"
tail -80 "$log"
'''

def run_host(host):
    proc = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                           "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3", host, "bash -s"],
                          input=REMOTE.encode(), capture_output=True, timeout=180)
    text = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    return {"host": host, "exit_code": proc.returncode, "stdout_tail": text[-7000:],
            "stderr_tail": err[-1200:]}

parser = argparse.ArgumentParser()
parser.add_argument("--phase", choices=("deploy",), default="deploy")
args = parser.parse_args()
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    futures = [pool.submit(run_host, host) for host in HOSTS]
    results = [f.result() for f in futures]
result = {"phase": args.phase, "read_only_preflight": True, "workloads_launched": False,
          "source_url": URL, "expected_commit": COMMIT, "hosts": results}
assert len(json.dumps(result).encode()) < 30000
report("arcvexa-deploy-preflight", result)
if any(x["exit_code"] != 0 for x in results):
    sys.exit(1)
