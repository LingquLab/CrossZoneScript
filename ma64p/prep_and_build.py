import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
PATCH = os.path.join(HERE, "our_5121114.patch")
USER = "d00943142"
REPO_NAME = "DeepGEMM-Ascend-5121114"
NFS_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/{REPO_NAME}"
LOCAL_BUILD = f"/tmp/tilexr/{USER}/ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/build/pooled_full5"

def run_py(args, timeout=240):
    p = subprocess.run([sys.executable, MA] + args, capture_output=True, text=True, timeout=timeout)
    return {"rc": p.returncode, "out": p.stdout, "err": p.stderr}

res = {}

# 1. Upload patch dir named patch-5121114 via modelarts_workers upload --kind repo
parent_td = tempfile.mkdtemp(prefix="ma_up_")
try:
    patch_dir = os.path.join(parent_td, "patch-5121114")
    os.makedirs(patch_dir, exist_ok=True)
    shutil.copy2(PATCH, os.path.join(patch_dir, "our_5121114.patch"))
    up = run_py(["upload", "--input", JOB, "--src", patch_dir, "--kind", "repo", "--user", USER, "--json"], timeout=90)
    res["patch_upload"] = {"rc": up["rc"], "out": up["out"][-600:], "err": up["err"][-400:]}
finally:
    shutil.rmtree(parent_td, ignore_errors=True)

# 2. On worker-0: inspect current NPU occupant (read-only), inspect launch env hints, AND CPU-compile 5121114!
build_cmd = f"""set -eo pipefail
echo '===NPU_OCCUPANT==='
ps -eo pid,ppid,user,etime,args 2>/dev/null | grep -E 'python3|full5_distributed' | grep -v grep | head -n 12 || true
npu-smi info 2>/dev/null | awk '/Process id/{{flag=1;next}} flag{{print}}' | head -n 14 || true
echo '===ENV_HINTS==='
ls -la /mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/20261222_091748_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923 /mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/20261222_091748_ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/nodes/worker-0/logs 2>/dev/null | head -n 20 || true
ls -la /mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs 2>/dev/null | head -n 10 || true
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

r_bld = run_py(["exec", "--input", JOB, "--workers", "worker-0", "--json", "--cmd", build_cmd], timeout=280)
try:
    j = json.loads(r_bld["out"])
    w0 = j["workers"][0] if j.get("workers") else {}
    res["build"] = {"rc": w0.get("exit_code"), "stdout": (w0.get("stdout") or "")[-3500:], "stderr": (w0.get("stderr") or "")[-1200:]}
except Exception:
    res["build_raw"] = {"rc": r_bld["rc"], "out": r_bld["out"][-2000:], "err": r_bld["err"][-1000:]}

# 3. Quick re-check if all 8 workers are idle after build
npu_check_cmd = (
    "set +e; "
    "out=$(npu-smi info 2>/dev/null | awk '/Process id/{flag=1;next} flag{print}'); "
    "if echo \"$out\" | grep -q 'No running processes'; then echo IDLE; "
    "else echo BUSY=$(echo \"$out\" | grep -E '^\\|[[:space:]]*[0-9]' | wc -l); fi"
)
r_npu = run_py(["exec", "--input", JOB, "--json", "--cmd", npu_check_cmd], timeout=60)
try:
    j = json.loads(r_npu["out"])
    res["npu_after_build"] = {w["name"]: w["stdout"].strip() for w in j.get("workers", [])}
except Exception:
    res["npu_after_build_raw"] = r_npu["out"][-1000:]

print(json.dumps(res, ensure_ascii=False))
