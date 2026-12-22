import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")
PATCH = os.path.join(HERE, "our_5121114.patch")
USER = "d00943142"
REPO_NAME = "DeepGEMM-Ascend-5121114"
NFS_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/{REPO_NAME}"
LOCAL_BUILD = f"/tmp/tilexr/{USER}/ma-job-7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923/build/pooled_full5"

def run_py(args, timeout=180):
    p = subprocess.run([sys.executable, MA] + args, capture_output=True, text=True, timeout=timeout)
    return {"rc": p.returncode, "out": p.stdout, "err": p.stderr}

res = {}

# 1. Check real NPU idle across all 8 workers
npu_check_cmd = (
    "set +e; "
    "out=$(npu-smi info 2>/dev/null | awk '/Process id/{flag=1;next} flag{print}'); "
    "if echo \"$out\" | grep -q 'No running processes'; then "
    "  echo \"IDLE $(hostname)\"; "
    "else "
    "  procs=$(echo \"$out\" | grep -E '^\\|[[:space:]]*[0-9]' | wc -l); "
    "  echo \"BUSY=$procs $(hostname)\"; "
    "fi"
)
r_npu = run_py(["exec", "--input", JOB, "--json", "--cmd", npu_check_cmd], timeout=60)
try:
    j = json.loads(r_npu["out"])
    res["npu_idle"] = {w["name"]: w["stdout"].strip() for w in j.get("workers", [])}
except Exception:
    res["npu_idle_raw"] = r_npu["out"][-1500:]

# 2. Discover TileXR install, CANN options, and any existing run scripts/rootinfo on worker-0
disc_cmd = (
    "set +e; "
    "echo '===INSTALLS==='; ls -ld /mnt/sfsturbo/tilexr/workspaces/*/installs/* /mnt/sfsturbo/tilexr/shared/* 2>/dev/null | head -n 40; "
    "echo '===TILEXR_H==='; find /mnt/sfsturbo/tilexr/workspaces/*/installs /mnt/sfsturbo/tilexr/shared /usr/local /opt -maxdepth 5 -name 'libtile-comm.so' 2>/dev/null | head -n 20; "
    "echo '===HZY_REPO==='; ls -la /mnt/sfsturbo/tilexr/workspaces/hapi-hzy/repos/DeepGEMM-Ascend-f8e149400108 /mnt/sfsturbo/tilexr/workspaces/hapi-hzy/repos/DeepGEMM-Ascend-f8e149400108/.build/pooled_full5 2>/dev/null | head -n 25; "
    "echo '===HZY_RUNS==='; ls -lt /mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs 2>/dev/null | head -n 10; "
    "echo '===DHP_WORKSPACE==='; ls -la /mnt/sfsturbo/tilexr/workspaces/hapi-dhp /mnt/sfsturbo/tilexr/workspaces/d00943142 /mnt/sfsturbo/tilexr/workspaces/d00943142/installs 2>/dev/null | head -n 30; "
    "echo '===NPU_TAIL==='; npu-smi info 2>/dev/null | tail -n 12"
)
r_disc = run_py(["exec", "--input", JOB, "--workers", "worker-0", "--json", "--cmd", disc_cmd], timeout=60)
try:
    j = json.loads(r_disc["out"])
    res["discover"] = j["workers"][0]["stdout"] if j.get("workers") else r_disc["out"][-2000:]
except Exception:
    res["discover_raw"] = r_disc["out"][-2000:]

# 3. Upload our 15KB patch into worker-0 via ssh stdin (immune to banner) and patch + build if TileXR found!
# First upload patch via modelarts_workers upload --kind repo? No, even cleaner: base64-encode patch into cmd!
import base64
patch_b64 = base64.b64encode(open(PATCH, "rb").read()).decode("ascii")

build_cmd = f"""set -eo pipefail
SRC_REPO=/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/repos/DeepGEMM-Ascend-f8e149400108
DST_REPO={NFS_REPO}
LOCAL_BUILD={LOCAL_BUILD}
mkdir -p "$(dirname "$DST_REPO")" "$LOCAL_BUILD"

# Locate TileXR prefix (prefer installs with libtile-comm.so + include/tilexr/comm/api.h)
TX=""
for cand in $(find /mnt/sfsturbo/tilexr/workspaces /mnt/sfsturbo/tilexr/shared /usr/local /opt -maxdepth 5 -name 'libtile-comm.so' 2>/dev/null); do
  p=$(dirname "$(dirname "$cand")")
  if [ -f "$p/include/tilexr/comm/api.h" ] && [ -f "$p/include/tilexr/comm/udma/device/api.h" ]; then
    TX="$p"
    break
  fi
done
echo "FOUND_TILEXR=$TX"
if [ -z "$TX" ]; then
  echo "NO_TILEXR_FOUND"
  exit 0
fi

# Locate CANN (prefer 9.3 if installed on SFS, else /usr/local/Ascend/cann-9.2.2)
CANN_ENV=/usr/local/Ascend/cann-9.2.2/set_env.sh
for cenv in /mnt/sfsturbo/tilexr/workspaces/*/installs/*cann*9.3*/set_env.sh /mnt/sfsturbo/tilexr/shared/*cann*9.3*/set_env.sh /usr/local/Ascend/cann-9.3*/set_env.sh; do
  if [ -f "$cenv" ]; then CANN_ENV="$cenv"; break; fi
done
echo "FOUND_CANN_ENV=$CANN_ENV"

# Copy f8e1494 cleanly to our isolated workspace & apply our 5121114 patch
TMP_REPO="${{DST_REPO}}.staging.$$"
rm -rf "$TMP_REPO"
mkdir -p "$TMP_REPO"
tar -cf - --exclude='.git' --exclude='.build' --exclude='build' -C "$SRC_REPO" . | tar -xf - -C "$TMP_REPO"
python3 -c 'import base64, sys; open(sys.argv[1], "wb").write(base64.b64decode(sys.argv[2]))' "$TMP_REPO/our_5121114.patch" "{patch_b64}"
(cd "$TMP_REPO" && patch -p1 --batch < our_5121114.patch && rm -f our_5121114.patch)

rm -rf "${{DST_REPO}}.old"
if [ -d "$DST_REPO" ]; then mv "$DST_REPO" "${{DST_REPO}}.old"; fi
mv "$TMP_REPO" "$DST_REPO"
rm -rf "${{DST_REPO}}.old"

# Build on worker-0 local /tmp (high IOPS!) and atomically copy artifacts to NFS repo
source "$CANN_ENV"
export TILEXR_PREFIX="$TX"
export LD_LIBRARY_PATH="$TILEXR_PREFIX/lib64:$ASCEND_HOME_PATH/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${{LD_LIBRARY_PATH:-}}"
cd "$DST_REPO"
bash tests/megamoe_pooled/run_full5_distributed.sh build "$LOCAL_BUILD"

# Atomic publish into NFS repo .build/pooled_full5 so all 8 workers see it
mkdir -p "$DST_REPO/.build/pooled_full5"
for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do
  cp "$LOCAL_BUILD/$f" "$DST_REPO/.build/pooled_full5/$f.tmp.$$"
  mv -f "$DST_REPO/.build/pooled_full5/$f.tmp.$$" "$DST_REPO/.build/pooled_full5/$f"
done
ls -lh "$DST_REPO/.build/pooled_full5/"
echo "BUILD_AND_PUBLISH_OK"
"""

# Note: patch_b64 is ~30KB, passing on cmdline might hit Windows 32KB CreateProcess limit!
# Instead, write build_cmd to a local temp script and pass via stdin? modelarts_workers exec uses --cmd.
# Better: check len(build_cmd) — if > 12000, upload patch file via modelarts_workers upload --kind repo!
if len(build_cmd) > 12000:
    # Put patch inside a tiny dir and upload via modelarts_workers upload --kind repo
    import tempfile, shutil
    td = tempfile.mkdtemp(prefix="patch5121114_")
    try:
        shutil.copy2(PATCH, os.path.join(td, "our_5121114.patch"))
        up = run_py(["upload", "--input", JOB, "--src", td, "--kind", "repo", "--dest-name", "patch-5121114", "--user", USER, "--json"], timeout=90)
        res["patch_upload"] = up["out"][-1000:] if up["rc"] == 0 else up
    finally:
        shutil.rmtree(td, ignore_errors=True)
    build_cmd = build_cmd.replace(
        f'python3 -c \'import base64, sys; open(sys.argv[1], "wb").write(base64.b64decode(sys.argv[2]))\' "$TMP_REPO/our_5121114.patch" "{patch_b64}"',
        f'cp "/mnt/sfsturbo/tilexr/workspaces/{USER}/repos/patch-5121114/our_5121114.patch" "$TMP_REPO/our_5121114.patch"'
    )

r_bld = run_py(["exec", "--input", JOB, "--workers", "worker-0", "--json", "--cmd", build_cmd], timeout=240)
try:
    j = json.loads(r_bld["out"])
    w0 = j["workers"][0] if j.get("workers") else {}
    res["build"] = {"rc": w0.get("exit_code"), "stdout": (w0.get("stdout") or "")[-2500:], "stderr": (w0.get("stderr") or "")[-1500:]}
except Exception:
    res["build_raw"] = {"rc": r_bld["rc"], "out": r_bld["out"][-2000:], "err": r_bld["err"][-1000:]}

print(json.dumps(res, ensure_ascii=False))
