import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
USER = "d00943142"
REPO_NAME = "DeepGEMM-Ascend-5121114"
NFS_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/{REPO_NAME}"
LOCAL_BUILD = f"/tmp/tilexr/{USER}/ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/build/pooled_full5"

def run_py(args, timeout=330):
    p = subprocess.run([sys.executable, MA] + args, capture_output=True, text=True, timeout=timeout)
    return {"rc": p.returncode, "out": p.stdout, "err": p.stderr}

res = {}

build_cmd = f"""set -eo pipefail
echo '===NPU_OCCUPANT==='
ps -eo pid,ppid,user,etime,args 2>/dev/null | grep -E 'python3|full5_distributed' | grep -v grep | head -n 12 || true
echo '===HZY_LAUNCH_HINTS==='
find /mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/20261222_091748_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923 -maxdepth 3 2>/dev/null | head -n 25 || true
head -n 30 /mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/20261222_091748_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/nodes/worker-0/logs/*.log 2>/dev/null | head -n 30 || true
echo '===BUILD_START==='

SRC_REPO=/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/repos/DeepGEMM-Ascend-f8e149400108
DST_REPO={NFS_REPO}
LOCAL_BUILD={LOCAL_BUILD}
PATCH_FILE=/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/patch-5121114/our_5121114.patch
mkdir -p "$(dirname "$DST_REPO")" "$LOCAL_BUILD"

TX=/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk
CANN_ENV=/usr/local/Ascend/cann-9.2.2/set_env.sh
echo "TILEXR_PREFIX=$TX CANN_ENV=$CANN_ENV"

TMP_REPO="${{DST_REPO}}.staging.$$"
rm -rf "$TMP_REPO"
mkdir -p "$TMP_REPO"
tar -cf - --exclude='.git' --exclude='.build' --exclude='build' -C "$SRC_REPO" . | tar -xf - -C "$TMP_REPO"
cp "$PATCH_FILE" "$TMP_REPO/our_5121114.patch"
(cd "$TMP_REPO" && patch -p1 --batch < our_5121114.patch && rm -f our_5121114.patch)

rm -rf "${{DST_REPO}}.old"
if [ -d "$DST_REPO" ]; then mv "$DST_REPO" "${{DST_REPO}}.old"; fi
mv "$TMP_REPO" "$DST_REPO"
rm -rf "${{DST_REPO}}.old"

source "$CANN_ENV"
export TILEXR_PREFIX="$TX"
export LD_LIBRARY_PATH="$TILEXR_PREFIX/lib64:$ASCEND_HOME_PATH/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${{LD_LIBRARY_PATH:-}}"
cd "$DST_REPO"
bash tests/megamoe_pooled/run_full5_distributed.sh build "$LOCAL_BUILD"

mkdir -p "$DST_REPO/.build/pooled_full5"
for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do
  cp "$LOCAL_BUILD/$f" "$DST_REPO/.build/pooled_full5/$f.tmp.$$"
  mv -f "$DST_REPO/.build/pooled_full5/$f.tmp.$$" "$DST_REPO/.build/pooled_full5/$f"
done
ls -lh "$DST_REPO/.build/pooled_full5/"
echo "BUILD_AND_PUBLISH_OK"
"""

r_bld = run_py(["exec", "--input", JOB, "--workers", "worker-0", "--timeout", "300", "--json", "--cmd", build_cmd], timeout=320)
try:
    j = json.loads(r_bld["out"])
    w0 = j["workers"][0] if j.get("workers") else {}
    res["build"] = {"rc": w0.get("exit_code"), "stdout": (w0.get("stdout") or "")[-4000:], "stderr": (w0.get("stderr") or "")[-1200:]}
except Exception:
    res["build_raw"] = {"rc": r_bld["rc"], "out": r_bld["out"][-2000:], "err": r_bld["err"][-1000:]}

# Refresh NFS cache + check NPU idle on all 8 workers
sync_cmd = (
    f"set +e; ls -la {NFS_REPO}/.build/pooled_full5 >/dev/null 2>&1; "
    "out=$(npu-smi info 2>/dev/null | awk '/Process id/{flag=1;next} flag{print}'); "
    "if echo \"$out\" | grep -q 'No running processes'; then echo IDLE; "
    "else echo BUSY=$(echo \"$out\" | grep -E '^\\|[[:space:]]*[0-9]' | wc -l); fi"
)
r_npu = run_py(["exec", "--input", JOB, "--timeout", "60", "--json", "--cmd", sync_cmd], timeout=80)
try:
    j = json.loads(r_npu["out"])
    res["npu_after_build"] = {w["name"]: w["stdout"].strip() for w in j.get("workers", [])}
except Exception:
    res["npu_after_build_raw"] = r_npu["out"][-1000:]

print(json.dumps(res, ensure_ascii=False))
