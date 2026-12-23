#!/usr/bin/env python3
"""Clone DeepGEMM-Ascend commit, upload to SFS Turbo, build on worker-0, and verify visibility across 8 workers."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402

REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
COMMIT_SHA = "0c6e6b5deb359966f5025fb3687e91ba31316567"
REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-split32"
REMOTE_BUILD = "/mnt/sfsturbo/tilexr/workspaces/admin/builds/dispatch-split32-0c6e6b5"
TXR_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"
TARGET_WORKERS = [
    "worker-0", "worker-1", "worker-2", "worker-3",
    "worker-8", "worker-9", "worker-10", "worker-11",
]

JOB_TEXT = r"""
作业ID
4f641ec7-305a-4eee-9f78-2b663351d044
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:32557
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
worker-0: 10.129.108.50
worker-1: 10.129.105.223
worker-2: 10.129.111.243
worker-3: 10.129.104.160
worker-8: 10.129.110.103
worker-9: 10.129.104.218
worker-10: 10.129.105.49
worker-11: 10.129.108.117
"""

BUILD_SH = rf"""
set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
LOCAL_BUILD=/tmp/tilexr/admin/build-split32
mkdir -p "$LOCAL_BUILD" "{REMOTE_BUILD}"

# Locate TileXR UDMA header include root
TXR_INC=""
for cand in \
  "{TXR_PREFIX}/include" \
  /mnt/sfsturbo/tilexr/workspaces/admin/repos/TileXR/include \
  /mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk/include \
  /mnt/sfsturbo/tilexr/workspaces/hapi-dhp/installs/tilexr-sdk-2018be38c187/include; do
  if [ -f "$cand/tilexr/udma/tilexr_udma_device.h" ] || [ -f "$cand/udma/tilexr_udma_device.h" ]; then
    TXR_INC="$cand"
    break
  fi
done
if [ -z "$TXR_INC" ]; then
  FOUND=$(find /mnt/sfsturbo/tilexr/workspaces -maxdepth 6 -name 'tilexr_udma_device.h' 2>/dev/null | head -n 1 || true)
  if [ -n "$FOUND" ]; then
    TXR_INC=$(python3 -c 'import os,sys; p=sys.argv[1]; print(p.split("/tilexr/udma/")[0] if "/tilexr/udma/" in p else os.path.dirname(os.path.dirname(p)))' "$FOUND")
  fi
fi
echo "TXR_INC=$TXR_INC"
if [ -z "$TXR_INC" ]; then
  echo "ERROR: tilexr_udma_device.h not found" >&2
  exit 3
fi

cd "{REMOTE_REPO}"
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts
bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  -Wno-deprecated-declarations -std=c++20 \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -I"$ASCEND_HOME_PATH/aarch64-linux/asc/include/adv_api" \
  -I"$TXR_INC" \
  -c tests/megamoe_pooled/dispatch_snapshot.asc -o "$LOCAL_BUILD/dispatch_snapshot.rel.o"
ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$LOCAL_BUILD/dispatch_snapshot.rel.o" -o "$LOCAL_BUILD/dispatch_snapshot.o"

/usr/bin/g++ -O2 -std=c++20 -pthread \
  -Ideep_gemm/include -I"$ASCEND_HOME_PATH/include" \
  -L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" \
  -Wl,-rpath-link,"$ASCEND_HOME_PATH/lib64" -Wl,--allow-shlib-undefined \
  tests/megamoe_pooled/dispatch_multirank_host.cpp \
  -lascendcl -lhccl -ldl -o "$LOCAL_BUILD/dispatch_multirank_host"

cp "$LOCAL_BUILD/dispatch_snapshot.o" "{REMOTE_BUILD}/dispatch_snapshot.o.tmp.$$"
mv -f "{REMOTE_BUILD}/dispatch_snapshot.o.tmp.$$" "{REMOTE_BUILD}/dispatch_snapshot.o"
cp "$LOCAL_BUILD/dispatch_multirank_host" "{REMOTE_BUILD}/dispatch_multirank_host.tmp.$$"
mv -f "{REMOTE_BUILD}/dispatch_multirank_host.tmp.$$" "{REMOTE_BUILD}/dispatch_multirank_host"
chmod +x "{REMOTE_BUILD}/dispatch_multirank_host"
ls -la "{REMOTE_BUILD}/dispatch_snapshot.o" "{REMOTE_BUILD}/dispatch_multirank_host"
echo "BUILD_OK"
"""

TRAIN_INFO_PY = r"""
import json, pathlib
p = pathlib.Path("/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z")
out = {}
for name in ("configuration.json", "train.py"):
    f = p / name
    if f.is_file():
        out[name] = f.read_text(encoding="utf-8", errors="replace")[:1500]
print("__TRAIN_INFO__" + json.dumps(out, ensure_ascii=False))
"""


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def b64_bash(script: str) -> str:
    b = base64.b64encode(script.encode("utf-8")).decode("ascii")
    return f"python3 -c 'import base64,subprocess,sys; s=base64.b64decode(\"{b}\").decode(); r=subprocess.run([\"bash\",\"-c\",s]); sys.exit(r.returncode)'"


def b64_py(script: str) -> str:
    b = base64.b64encode(script.encode("utf-8")).decode("ascii")
    return f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'"


def main() -> int:
    parsed = ma.parse_job_text(JOB_TEXT)
    key_file = ma.find_private_key(parsed["key_pair"], [Path.home() / ".ssh", Path.home(), Path.cwd()])
    if key_file is None:
        sys.stderr.write("Private key not found\n")
        return 2

    # 1. Clone exact commit on green host into temp dir and upload to SFS Turbo
    tmp_dir = Path(tempfile.mkdtemp(prefix="dg_split32_"))
    try:
        repo_dir = tmp_dir / "DeepGEMM-Ascend-split32"
        subprocess.run(
            ["git", "clone", "--quiet", "--depth", "1", "--branch", "codex/megamoe-pooled-dispatch-32core", REPO_URL, str(repo_dir)],
            check=True, capture_output=True, text=True, timeout=120,
        )
        head = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
        if head != COMMIT_SHA:
            subprocess.run(["git", "-C", str(repo_dir), "fetch", "--quiet", "origin", COMMIT_SHA], check=True, timeout=60)
            subprocess.run(["git", "-C", str(repo_dir), "checkout", "--quiet", COMMIT_SHA], check=True, timeout=30)
            head = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()

        up_res = ma.upload_to_cluster(
            parsed=parsed,
            key_file=key_file,
            port_range=(30000, 30200),
            fallback_end=31000,
            src_path=repo_dir,
            dest_path=REMOTE_REPO,
            kind="repo",
            workspace_user="admin",
            namespace="tilexr",
            explicit_nfs_mount="/mnt/sfsturbo",
            timeout=180,
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # 2. Build on worker-0
    b_res = ma.run_remote(
        parsed, key_file, (30000, 30200), 31000,
        exec_cmd=b64_bash(BUILD_SH), selected_workers=["worker-0"], timeout=240,
    )
    w0 = b_res["workers"][0]
    build_ok = bool(w0.get("ok"))

    # 3. Refresh NFS cache on all 8 workers & inspect train.py config on worker-0
    sync_res = None
    train_info = {}
    if build_ok:
        sync_cmd = f"ls -la {REMOTE_BUILD}/dispatch_snapshot.o {REMOTE_BUILD}/dispatch_multirank_host >/dev/null && echo SYNC_OK"
        sync_res = ma.run_remote(
            parsed, key_file, (30000, 30200), 31000,
            exec_cmd=sync_cmd, selected_workers=TARGET_WORKERS, timeout=60,
        )
        ti_res = ma.run_remote(
            parsed, key_file, (30000, 30200), 31000,
            exec_cmd=b64_py(TRAIN_INFO_PY), selected_workers=["worker-0"], timeout=30,
        )
        s = ti_res["workers"][0].get("stdout") or ""
        idx = s.find("__TRAIN_INFO__")
        if idx >= 0:
            try:
                train_info = json.loads(s[idx + 14:].splitlines()[0])
            except Exception:
                pass

    out = {
        "commit": head,
        "upload_ok": up_res.get("ok"),
        "upload_elapsed_s": up_res.get("elapsed_s"),
        "build_ok": build_ok,
        "build_rc": w0.get("exit_code"),
        "build_stdout_tail": (w0.get("stdout") or "")[-1200:],
        "build_stderr_tail": (w0.get("stderr") or "")[-800:],
        "sync_all_ok": sync_res.get("all_ok") if sync_res else False,
        "sync_workers": [
            {"name": w["name"], "ok": w.get("ok"), "ip": w.get("ip"), "port": w.get("ssh_port")}
            for w in (sync_res.get("workers", []) if sync_res else [])
        ],
        "train_info_keys": list(train_info.keys()),
        "train_config": train_info.get("configuration.json", ""),
        "train_py_head": train_info.get("train.py", "")[:800],
    }
    print(clean_text(json.dumps(out, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
