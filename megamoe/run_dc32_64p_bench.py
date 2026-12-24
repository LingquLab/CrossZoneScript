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
TARGET_COMMIT = "450e6e88b25dd71c7509b6964c913253eb7bc4a8"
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


def sync_and_rebuild_all(key_path: str) -> dict:
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="dg_wrap_") as tmpdir:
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
        hdr_bytes = (repo / "deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/transport.hpp").read_bytes()
        hdr_bytes = hdr_bytes.replace(b"\r\n", b"\n")

    dst_hdr = f"{REMOTE_REPO}/deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/transport.hpp"
    p_up = subprocess.run(
        ssh_cmd(key_path, f"bash --noprofile --norc -c \"cat > '{dst_hdr}.tmp' && mv -f '{dst_hdr}.tmp' '{dst_hdr}' && echo ===HDR_OK===\""),
        input=hdr_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
    )
    if p_up.returncode != 0 or b"===HDR_OK===" not in p_up.stdout:
        raise RuntimeError(f"hdr upload failed rc={p_up.returncode} err={clean_text(p_up.stderr.decode('utf-8','replace'))}")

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
echo "===BUILD_ALL_OK==="
"""
    p_b = subprocess.run(
        ssh_cmd(key_path, "bash --noprofile --norc -s"),
        input=build_sh.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=360,
    )
    if p_b.returncode != 0 or b"===BUILD_ALL_OK===" not in p_b.stdout:
        raise RuntimeError(
            f"rebuild failed rc={p_b.returncode} out={clean_text(p_b.stdout.decode('utf-8','replace'))[-800:]} "
            f"err={clean_text(p_b.stderr.decode('utf-8','replace'))[-800:]}"
        )
    return {"commit": sha, "rebuild_elapsed_s": round(time.time() - t0, 1)}


def download_trace_files(key_path: str, trace_files: list, run_name: str) -> dict:
    import base64
    import hashlib
    dest_dir = Path.home() / "Downloads" / run_name
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for tf in trace_files:
        rpath = tf["path"]
        fn = os.path.basename(rpath)
        script = (
            f"set -euo pipefail\n"
            f"sha=$(sha256sum '{rpath}' | awk '{{print $1}}')\n"
            f"echo \"===SHA===$sha===END_SHA===\"\n"
            f"echo \"===B64===\"\n"
            f"base64 -w0 '{rpath}'\n"
            f"echo\n"
            f"echo \"===END_B64===\"\n"
        )
        p = subprocess.run(
            ssh_cmd(key_path, "bash --noprofile --norc -s"),
            input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
        if p.returncode != 0:
            raise RuntimeError(f"dl failed {fn} rc={p.returncode}")
        out = p.stdout.decode("utf-8", errors="replace")
        rsha = out.split("===SHA===", 1)[1].split("===END_SHA===", 1)[0].strip()
        raw = base64.b64decode(out.split("===B64===", 1)[1].split("===END_B64===", 1)[0].strip())
        lsha = hashlib.sha256(raw).hexdigest()
        if rsha and lsha != rsha:
            raise RuntimeError(f"sha mismatch {fn}")
        json.loads(raw.decode("utf-8"))
        lp = dest_dir / fn
        lp.write_bytes(raw)
        saved.append({"file": fn, "local_path": str(lp), "bytes": len(raw), "sha256": lsha[:16]})
    return {"dest_dir": str(dest_dir), "files": saved}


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
    if data.get("status") == "PASS" and data.get("trace_files"):
        run_name = os.path.basename(data["run_dir"].rstrip("/")) + "_clean"
        data["downloaded_traces"] = download_trace_files(key_path, data["trace_files"], run_name)
    data["driver_elapsed_s"] = round(time.time() - t0, 1)
    txt = clean_text(json.dumps(data, ensure_ascii=False))
    if len(txt.encode("utf-8")) > 60000:
        if "profile_summary_text" in data:
            data["profile_summary_text"] = data["profile_summary_text"][:4000]
        txt = clean_text(json.dumps(data, ensure_ascii=False))[:60000]
    print(txt)


if __name__ == "__main__":
    main()
