"""Download ArcVexa on the green PC, upload it to servers, and preflight locally."""
import argparse
import concurrent.futures
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

from common import report

HOSTS = ("ma-0", "ma-1", "ma-2")
URL = "https://github.com/LingquLab/ArcVexa.git"
COMMIT = "1003a6212d0445e991863caf7984d6c02bb4f974"
REMOTE_ROOT = "/home/c00996840/ai/ArcVexa"

REMOTE = r'''set -u
archive=$1
root=/home/c00996840/ai/ArcVexa
expected=1003a6212d0445e991863caf7984d6c02bb4f974
mkdir -p /home/c00996840/ai
if [ -e "$root" ]; then
  marker="$root/.arcvexa/deployed-commit"
  if [ -f "$marker" ] && [ "$(cat "$marker")" = "$expected" ]; then
    echo "already_deployed=$root commit=$expected"
  else
    echo "BLOCKED existing target without matching deployment marker: $root"
    exit 20
  fi
else
  stage="${root}.stage.$$"
  rm -rf "$stage"
  mkdir -p "$stage"
  tar -xzf "$archive" -C "$stage"
  [ -f "$stage/REVISION" ] || { echo "missing REVISION after extraction"; rm -rf "$stage"; exit 21; }
  actual=$(head -1 "$stage/REVISION" | tr -d '\r\n ')
  [ "$actual" = "$expected" ] || { echo "commit mismatch: $actual"; rm -rf "$stage"; exit 22; }
  mkdir -p "$stage/.arcvexa"
  printf '%s\n' "$expected" > "$stage/.arcvexa/deployed-commit"
  mv "$stage" "$root"
  echo "deployed=$root commit=$expected"
fi
mkdir -p "$root/run/scripts/deploy"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
log="$root/run/scripts/deploy/preflight-$stamp.log"
{
  echo "host=$(hostname)"
  echo "commit=$(cat "$root/.arcvexa/deployed-commit")"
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
echo "RESULT host=$(hostname) commit=$expected preflight_log=$log"
tail -80 "$log"
'''

def check(result, label):
    if result.returncode:
        raise RuntimeError(f"{label} exited {result.returncode}: {result.stderr.decode('utf-8','replace')[-1200:]}")

def run_host(host, archive):
    remote_archive = "/tmp/arcvexa-1003a6212d0445.tar.gz"
    scp = subprocess.run(["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                          str(archive), f"{host}:{remote_archive}"], capture_output=True, timeout=180)
    if scp.returncode:
        return {"host": host, "stage": "upload", "exit_code": scp.returncode,
                "stderr_tail": scp.stderr.decode("utf-8", "replace")[-1500:]}
    proc = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                           host, "bash -s --", remote_archive], input=REMOTE.encode(),
                          capture_output=True, timeout=180)
    return {"host": host, "stage": "extract-preflight", "exit_code": proc.returncode,
            "stdout_tail": proc.stdout.decode("utf-8", "replace")[-7500:],
            "stderr_tail": proc.stderr.decode("utf-8", "replace")[-1500:]}

parser = argparse.ArgumentParser()
parser.add_argument("--phase", choices=("deploy",), default="deploy")
parser.add_argument("--args-file", type=pathlib.Path, help="Bridge-provided argument file; phase is already validated")
args = parser.parse_args()
with tempfile.TemporaryDirectory(prefix="arcvexa-stage-") as temp:
    checkout = pathlib.Path(temp) / "ArcVexa"
    clone = subprocess.run(["git", "clone", "--branch", "main", "--depth", "1", URL, str(checkout)],
                           capture_output=True, timeout=180)
    check(clone, "green-PC git clone")
    actual = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    if actual != COMMIT:
        raise RuntimeError(f"green-PC checkout commit mismatch: {actual}")
    archive = pathlib.Path(temp) / "arcvexa-1003a6212d0445.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for path in checkout.rglob("*"):
            if ".git" in path.parts or "run" in path.parts or "backup" in path.parts:
                continue
            tar.add(path, arcname=path.relative_to(checkout))
        # The commit marker is part of the transferred source identity.
        marker = pathlib.Path(temp) / "REVISION"
        marker.write_text(COMMIT + "\n", encoding="ascii")
        tar.add(marker, arcname="REVISION")
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(run_host, host, archive) for host in HOSTS]
        results = [f.result() for f in futures]
result = {"phase": args.phase, "green_pc_download": True, "servers_downloaded": False,
          "workloads_launched": False, "source_url": URL, "expected_commit": COMMIT,
          "archive_bytes": archive.stat().st_size, "hosts": results}
assert len(json.dumps(result).encode()) < 32000
report("arcvexa-stage-upload-preflight", result)
if any(x["exit_code"] != 0 for x in results):
    sys.exit(1)
