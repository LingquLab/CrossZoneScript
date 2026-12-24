#!/usr/bin/env python3
"""Phase 2 (v4) driver on green Windows:
1. Fetches updated dispatch.hpp at commit 9946f49 and updates it on worker-0 NFS.
2. Rebuilds full5_distributed.o / full5_distributed_profiled.o / full5_distributed_host on worker-0.
3. Streams remote_run_dc32_64p.py to worker-0 (monitor idle/train.py -> Run 1 bench -> Run 2 trace -> relaunch train.py).
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GATEWAY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
GATEWAY_PORT = "31586"
GATEWAY_USER = "root"
KEY_NAME = "public_huabei3_fp8"
REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
TARGET_COMMIT = "9946f49c2ee4b5c1763ed37622bf86f3ee6c7a1b"
TARGET_BRANCH = "codex/megamoe-pooled-dc32-fused"
REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dc32-fused"
REMOTE_TMP_BUILD = "/tmp/tilexr/admin/b9db057a-c06e-4853-860e-08173a9db68c/build_dc32"
REMOTE_FINAL_BUILD = REMOTE_REPO + "/.build/pooled_full5"
TILEXR_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def find_ssh_key() -> str:
    home = Path.home()
    candidates = []
    for base in [home / ".ssh", Path("C:/Users") / os.environ.get("USERNAME", "") / ".ssh"]:
        if not base.exists():
            continue
        for pat in [f"{KEY_NAME}", f"{KEY_NAME}.pem", f"{KEY_NAME}*.pem", f"*{KEY_NAME}*"]:
            for p in base.glob(pat):
                if p.is_file() and p.suffix != ".pub":
                    candidates.append(str(p))
    if not candidates:
        raise RuntimeError(f"SSH private key matching {KEY_NAME} not found")
    candidates.sort(key=lambda x: (not x.endswith(".pem"), len(x)))
    return candidates[0]


def ssh_cmd(key_path: str, remote_cmd: str) -> list:
    return [
        "ssh", "-i", key_path, "-p", GATEWAY_PORT,
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
        "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=12",
        f"{GATEWAY_USER}@{GATEWAY_HOST}", remote_cmd,
    ]


def extract_marker(text: str, begin: str, end: str) -> str:
    i = text.find(begin)
    j = text.find(end, i + len(begin)) if i >= 0 else -1
    if i < 0 or j < 0:
        raise RuntimeError(f"markers not found: out={text[-1500:]}")
    return text[i + len(begin):j].strip()


def sync_and_rebuild(key_path: str) -> dict:
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="dg_fix_") as tmpdir:
        repo = Path(tmpdir) / "repo"
        subprocess.run(
            ["git", "clone", "--quiet", "--depth", "1", "--branch", TARGET_BRANCH, REPO_URL, str(repo)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
        sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        if not sha.startswith(TARGET_COMMIT[:7]):
            subprocess.run(["git", "-C", str(repo), "fetch", "--quiet", "origin", TARGET_COMMIT],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
            subprocess.run(["git", "-C", str(repo), "checkout", "--quiet", TARGET_COMMIT],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        disp_bytes = (repo / "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp").read_bytes()
        disp_bytes = disp_bytes.replace(b"\r\n", b"\n")

    # Upload updated dispatch.hpp cleanly via stdin
    dst_hdr = f"{REMOTE_REPO}/deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp"
    p_up = subprocess.run(
        ssh_cmd(key_path, f"bash --noprofile --norc -c \"cat > '{dst_hdr}.tmp' && mv -f '{dst_hdr}.tmp' '{dst_hdr}' && echo ===HDR_OK===\""),
        input=disp_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
    )
    if p_up.returncode != 0 or b"===HDR_OK===" not in p_up.stdout:
        raise RuntimeError(f"hdr upload failed rc={p_up.returncode} err={clean_text(p_up.stderr.decode('utf-8','replace'))}")

    # Rebuild on worker-0
    build_sh = f"""set -euo pipefail
source /usr/local/Ascend/cann/set_env.sh
cd '{REMOTE_REPO}'
export TILEXR_PREFIX='{TILEXR_PREFIX}'
export TILEXR_INCLUDE_DIR='{TILEXR_PREFIX}/include'
export TILEXR_LIBRARY_DIR='{TILEXR_PREFIX}/lib64'
rm -rf '{REMOTE_TMP_BUILD}'
mkdir -p '{REMOTE_TMP_BUILD}' '{REMOTE_FINAL_BUILD}'
bash --noprofile --norc tests/megamoe_pooled/run_full5_distributed.sh build '{REMOTE_TMP_BUILD}'
for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do
    cp -f "{REMOTE_TMP_BUILD}/$f" "{REMOTE_FINAL_BUILD}/$f.tmp.$$"
    mv -f "{REMOTE_FINAL_BUILD}/$f.tmp.$$" "{REMOTE_FINAL_BUILD}/$f"
done
echo "===BUILD_OK==="
"""
    p_b = subprocess.run(
        ssh_cmd(key_path, "bash --noprofile --norc -s"),
        input=build_sh.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=360,
    )
    if p_b.returncode != 0 or b"===BUILD_OK===" not in p_b.stdout:
        raise RuntimeError(
            f"rebuild failed rc={p_b.returncode} out={clean_text(p_b.stdout.decode('utf-8','replace'))[-800:]} "
            f"err={clean_text(p_b.stderr.decode('utf-8','replace'))[-800:]}"
        )
    return {"commit": sha, "rebuild_elapsed_s": round(time.time() - t0, 1)}


def main():
    t0 = time.time()
    key_path = find_ssh_key()
    rebuild_info = {"skipped": True, "commit": TARGET_COMMIT}

    remote_py = Path(__file__).with_name("remote_run_dc32_64p.py").read_bytes()
    proc = subprocess.run(
        ssh_cmd(key_path, "python3 -"),
        input=remote_py, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2400,
    )
    out = clean_text(proc.stdout.decode("utf-8", errors="replace"))
    err = clean_text(proc.stderr.decode("utf-8", errors="replace"))
    if proc.returncode != 0:
        raise RuntimeError(f"rc={proc.returncode} out={out[-1500:]} err={err[-1500:]}")
    data = json.loads(extract_marker(out, "===BEGIN_RUN_RES===", "===END_RUN_RES==="))
    data["rebuild"] = rebuild_info
    data["driver_elapsed_s"] = round(time.time() - t0, 1)
    txt = clean_text(json.dumps(data, ensure_ascii=False))
    if len(txt.encode("utf-8")) > 60000:
        if "profile_summary_text" in data:
            data["profile_summary_text"] = data["profile_summary_text"][:4000]
        txt = clean_text(json.dumps(data, ensure_ascii=False))[:60000]
    print(txt)
    if data.get("status") not in ("PASS", "POLL_TIMEOUT"):
        sys.stderr.write(txt[:2800] + "\n")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
