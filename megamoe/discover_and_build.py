#!/usr/bin/env python3
"""Phase 1 (fast): Connect to ModelArts 16-worker job, quickly discover topology/CANN/TileXR/NPU/train.py,
sync DeepGEMM-Ascend commit d7e01b9 to shared NFS, and build full5_distributed binaries on worker-0."""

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
JOB_ID = "b9db057a-c06e-4853-860e-08173a9db68c"
WIN_USER = "admin"
REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
TARGET_COMMIT = "d7e01b924903f4448d94d78637517f086db973ba"
TARGET_BRANCH = "codex/megamoe-pooled-dc32-fused"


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
        raise RuntimeError(f"SSH private key matching {KEY_NAME} not found under ~/.ssh")
    candidates.sort(key=lambda x: (not x.endswith(".pem"), len(x)))
    return candidates[0]


def ssh_base_args(key_path: str) -> list:
    return [
        "ssh",
        "-i", key_path,
        "-p", GATEWAY_PORT,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "LogLevel=ERROR",
        "-o", "ConnectTimeout=20",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=4",
        f"{GATEWAY_USER}@{GATEWAY_HOST}",
    ]


def run_remote_script(key_path: str, script: str, timeout: int = 180) -> str:
    cmd = ssh_base_args(key_path) + ["bash -s"]
    proc = subprocess.run(
        cmd,
        input=script.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    out = clean_text(proc.stdout.decode("utf-8", errors="replace"))
    err = clean_text(proc.stderr.decode("utf-8", errors="replace"))
    if proc.returncode != 0:
        raise RuntimeError(f"remote ssh rc={proc.returncode} out={out[-1200:]} err={err[-1200:]}")
    return out


def extract_marker(text: str, begin: str, end: str) -> str:
    i = text.find(begin)
    j = text.find(end, i + len(begin)) if i >= 0 else -1
    if i < 0 or j < 0:
        raise RuntimeError(f"markers {begin}..{end} not found in output tail: {text[-800:]}")
    return text[i + len(begin):j].strip()


PROBE_SCRIPT = r'''
set -euo pipefail
python3 - <<'PY'
import concurrent.futures, glob, json, os, re, subprocess

def sh(cmd, timeout=10):
    try:
        p = subprocess.run(["bash", "-lc", cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "TIMEOUT"

res = {}
res["hostname"] = os.uname().nodename
res["ma_job_name"] = os.environ.get("MA_JOB_NAME", "")
res["ma_job_start_time"] = os.environ.get("MA_JOB_START_TIME", "")
res["vc_worker_num"] = os.environ.get("VC_WORKER_NUM", os.environ.get("MA_NUM_HOSTS", ""))
res["vc_worker_hosts"] = os.environ.get("VC_WORKER_HOSTS", "")

# Writable NFS / shared mounts
_, df_out, _ = sh("df -Th", timeout=8)
nfs_mounts = []
for line in df_out.splitlines()[1:]:
    parts = line.split()
    if len(parts) >= 7 and parts[1] in ("nfs", "nfs4", "lustre", "gpfs", "fuse.sfs", "sfs"):
        mp = parts[6]
        if os.access(mp, os.W_OK):
            nfs_mounts.append({"fs": parts[1], "mount": mp, "avail": parts[4]})
res["nfs_mounts"] = nfs_mounts
res["df_head"] = df_out[:1200]

# Inspect /root/.ssh/config and /etc/hosts
ssh_cfg = open("/root/.ssh/config", errors="replace").read() if os.path.exists("/root/.ssh/config") else ""
hosts_in_cfg = re.findall(r"(?m)^\s*Host\s+(\S+)", ssh_cfg)
res["ssh_config_hosts"] = hosts_in_cfg[:32]
res["ssh_config_head"] = ssh_cfg[:1000]

# Check CANN & toolchain
_, asc_ls, _ = sh("ls -d /usr/local/Ascend/* /mnt/* /mnt/*/tilexr /mnt/*/tilexr/shared/* /mnt/*/tilexr/workspaces/* 2>/dev/null || true", timeout=8)
res["dirs_overview"] = [x for x in asc_ls.splitlines() if x.strip()][:60]
res["ascend_home_env"] = os.environ.get("ASCEND_HOME_PATH", "")
_, tc, _ = sh("source /usr/local/Ascend/cann/set_env.sh 2>/dev/null || source /usr/local/Ascend/ascend-toolkit/set_env.sh 2>/dev/null || true; echo ASCEND=$ASCEND_HOME_PATH; which bisheng g++ 2>/dev/null || true; g++ --version 2>/dev/null | head -n 1", timeout=8)
res["toolchain"] = tc.strip()

# Targeted fast search for libtile-comm.so (no deep find on huge NFS roots!)
cand_libs = set()
glob_pats = [
    "/usr/local/**/libtile-comm.so",
    "/opt/**/libtile-comm.so",
    "/home/ma-user/modelarts/user-job-dir/**/libtile-comm.so",
]
for m in nfs_mounts:
    mp = m["mount"]
    for sub in ["tilexr", "TileXR", "installs", "shared", "libs", "c00996840", "clock"]:
        base = os.path.join(mp, sub)
        if os.path.isdir(base):
            _, fout, _ = sh(f"timeout 6s find '{base}' -maxdepth 5 -name 'libtile-comm.so' 2>/dev/null | head -n 20", timeout=8)
            for ln in fout.splitlines():
                if ln.strip():
                    cand_libs.add(ln.strip())
for root in ["/usr/local", "/opt", "/home/ma-user/modelarts/user-job-dir"]:
    if os.path.isdir(root):
        _, fout, _ = sh(f"timeout 5s find '{root}' -maxdepth 5 -name 'libtile-comm.so' 2>/dev/null | head -n 20", timeout=7)
        for ln in fout.splitlines():
            if ln.strip():
                cand_libs.add(ln.strip())

tilexr_libs = []
for lib in sorted(cand_libs):
    _, sym, _ = sh(f"nm -D '{lib}' 2>/dev/null | grep -c 'TileXRUDMAFullmeshQuery' || true", timeout=5)
    _, sym2, _ = sh(f"nm -D '{lib}' 2>/dev/null | grep -c 'TileXRUDMAGetSharedQpPortCounts' || true", timeout=5)
    tilexr_libs.append({"lib": lib, "has_fullmesh": sym.strip(), "has_ports": sym2.strip()})
res["tilexr_libs"] = tilexr_libs

# Inspect train.py dir and running processes
train_dir = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
_, t_ls, _ = sh(f"ls -la '{train_dir}' 2>/dev/null || true", timeout=5)
res["train_dir_ls"] = t_ls[:1200]
_, t_ps, _ = sh("ps -ef | grep -E 'train\\.py|full5|dispatch|combine|torchrun|msrun' | grep -v grep | head -n 20 || true", timeout=5)
res["worker0_ps"] = t_ps[:1500]
_, w0_npu, _ = sh("npu-smi info 2>/dev/null | tail -n 25 || true", timeout=8)
res["worker0_npu_tail"] = w0_npu[:1200]

# Probe all 16 workers concurrently with strict 10s timeout per worker
worker_targets = []
if any(h.startswith("ma-w") for h in hosts_in_cfg):
    worker_targets = [f"ma-w{i}" for i in range(16)]
elif res["vc_worker_hosts"]:
    worker_targets = [h.strip() for h in res["vc_worker_hosts"].split(",") if h.strip()]

def probe_one(idx, target):
    port_opt = "" if target.startswith("ma-w") else "-p 2222"
    cmd = (
        f"ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
        f"-o LogLevel=ERROR -o ConnectTimeout=5 {port_opt} {target} "
        f"\"hostname; hostname -I | awk '{{print \\$1}}'; ls /dev/davinci[0-9]* 2>/dev/null | wc -l; "
        f"npu-smi info 2>/dev/null | awk '/No running processes/{{print \\\"IDLE\\\"}} /\\| *[0-9]+ *[0-9]+ *\\|/{{print}}' | head -n 10; "
        f"ps -eo pid,cmd | grep -E 'train\\.py|full5_distributed' | grep -v grep | head -n 4\""
    )
    rc, out, err = sh(cmd, timeout=12)
    return {"idx": idx, "target": target, "rc": rc, "out": out.strip()[:400], "err": err.strip()[:150]}

workers_status = []
if worker_targets:
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(probe_one, i, t) for i, t in enumerate(worker_targets)]
        workers_status = [f.result() for f in futs]
res["workers_status"] = workers_status

print("===BEGIN_PROBE_JSON===")
print(json.dumps(res, ensure_ascii=False))
print("===END_PROBE_JSON===")
PY
'''


def main():
    t0 = time.time()
    key_path = find_ssh_key()
    probe_raw = run_remote_script(key_path, PROBE_SCRIPT, timeout=90)
    probe = json.loads(extract_marker(probe_raw, "===BEGIN_PROBE_JSON===", "===END_PROBE_JSON==="))

    nfs_mounts = probe.get("nfs_mounts", [])
    nfs_root = None
    for m in nfs_mounts:
        if "sfs" in m["mount"].lower() or "share" in m["mount"].lower():
            nfs_root = m["mount"]
            break
    if not nfs_root and nfs_mounts:
        nfs_root = nfs_mounts[0]["mount"]

    tilexr_libs = probe.get("tilexr_libs", [])
    chosen_tilexr = None
    for item in tilexr_libs:
        if item.get("has_fullmesh", "0") != "0" and item.get("has_ports", "0") != "0":
            chosen_tilexr = item["lib"]
            break
    if not chosen_tilexr:
        for item in tilexr_libs:
            if item.get("has_fullmesh", "0") != "0":
                chosen_tilexr = item["lib"]
                break
    if not chosen_tilexr and tilexr_libs:
        chosen_tilexr = tilexr_libs[0]["lib"]

    upload_info = {"attempted": False}
    build_info = {"attempted": False}
    head_sha = ""
    remote_repo = ""

    if nfs_root:
        remote_ws = f"{nfs_root}/tilexr/workspaces/{WIN_USER}"
        remote_repo = f"{remote_ws}/repos/DeepGEMM-Ascend-dc32-fused"
        remote_staging = f"{remote_ws}/repos/.stage_dc32_{int(time.time())}"
        remote_tmp_build = f"/tmp/tilexr/{WIN_USER}/{JOB_ID}/build_dc32"
        remote_final_build = f"{remote_repo}/.build/pooled_full5"

        with tempfile.TemporaryDirectory(prefix="dg_dc32_") as tmpdir:
            repo_local = Path(tmpdir) / "repo"
            subprocess.run(
                ["git", "clone", "--quiet", "--depth", "1", "--branch", TARGET_BRANCH, REPO_URL, str(repo_local)],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
            )
            head_sha = subprocess.check_output(
                ["git", "-C", str(repo_local), "rev-parse", "HEAD"], text=True
            ).strip()
            if not head_sha.startswith(TARGET_COMMIT[:7]):
                subprocess.run(
                    ["git", "-C", str(repo_local), "fetch", "--quiet", "origin", TARGET_COMMIT],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
                )
                subprocess.run(
                    ["git", "-C", str(repo_local), "checkout", "--quiet", TARGET_COMMIT],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
                )
                head_sha = subprocess.check_output(
                    ["git", "-C", str(repo_local), "rev-parse", "HEAD"], text=True
                ).strip()

            tar_path = Path(tmpdir) / "repo.tar.gz"
            subprocess.run(
                ["tar", "-czf", str(tar_path), "--exclude=.git", "-C", str(repo_local), "."],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
            )
            tar_bytes = tar_path.read_bytes()

        unpack_cmd = (
            f"mkdir -p '{remote_staging}' '{remote_ws}/runs' && "
            f"tar -xzf - -C '{remote_staging}' && "
            f"rm -rf '{remote_repo}.old' && "
            f"(test -d '{remote_repo}' && mv '{remote_repo}' '{remote_repo}.old' || true) && "
            f"mv '{remote_staging}' '{remote_repo}' && "
            f"rm -rf '{remote_repo}.old' && "
            f"echo '===UPLOAD_OK==='"
        )
        up_proc = subprocess.run(
            ssh_base_args(key_path) + [unpack_cmd],
            input=tar_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=180,
        )
        up_out = clean_text(up_proc.stdout.decode("utf-8", errors="replace"))
        up_err = clean_text(up_proc.stderr.decode("utf-8", errors="replace"))
        if up_proc.returncode != 0 or "===UPLOAD_OK===" not in up_out:
            raise RuntimeError(f"upload failed rc={up_proc.returncode} out={up_out[-800:]} err={up_err[-800:]}")
        upload_info = {"attempted": True, "ok": True, "tar_bytes": len(tar_bytes), "remote_repo": remote_repo}

        if chosen_tilexr:
            tilexr_lib_dir = os.path.dirname(chosen_tilexr)
            tilexr_prefix = os.path.dirname(tilexr_lib_dir)
            build_script = rf'''
set -euo pipefail
if [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
elif [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
export TILEXR_PREFIX="{tilexr_prefix}"
export TILEXR_LIBRARY_DIR="{tilexr_lib_dir}"
if [ -f "{tilexr_prefix}/include/tilexr/comm/udma/device/api.h" ]; then
    export TILEXR_INCLUDE_DIR="{tilexr_prefix}/include"
else
    INC_FILE=$(timeout 8s find "{tilexr_prefix}" "$(dirname "{tilexr_prefix}")" -maxdepth 4 -path '*/tilexr/comm/udma/device/api.h' 2>/dev/null | head -n 1 || true)
    export TILEXR_INCLUDE_DIR="${{INC_FILE%/tilexr/comm/udma/device/api.h}}"
fi
rm -rf "{remote_tmp_build}"
mkdir -p "{remote_tmp_build}" "{remote_final_build}"
cd "{remote_repo}"
bash tests/megamoe_pooled/run_full5_distributed.sh build "{remote_tmp_build}"
for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do
    cp -f "{remote_tmp_build}/$f" "{remote_final_build}/$f.tmp.$$"
    mv -f "{remote_final_build}/$f.tmp.$$" "{remote_final_build}/$f"
done
echo "===BEGIN_BUILD_INFO==="
ls -lh "{remote_final_build}/full5_distributed.o" "{remote_final_build}/full5_distributed_profiled.o" "{remote_final_build}/full5_distributed_host"
echo "ASCEND_HOME_PATH=${{ASCEND_HOME_PATH:-}}"
echo "TILEXR_PREFIX=$TILEXR_PREFIX"
echo "TILEXR_INCLUDE_DIR=$TILEXR_INCLUDE_DIR"
echo "TILEXR_LIBRARY_DIR=$TILEXR_LIBRARY_DIR"
echo "===END_BUILD_INFO==="
'''
            b_raw = run_remote_script(key_path, build_script, timeout=360)
            b_txt = extract_marker(b_raw, "===BEGIN_BUILD_INFO===", "===END_BUILD_INFO===")
            build_info = {
                "attempted": True,
                "ok": True,
                "tilexr_prefix": tilexr_prefix,
                "final_build_dir": remote_final_build,
                "details": b_txt,
            }

    out_summary = {
        "status": "OK",
        "elapsed_s": round(time.time() - t0, 1),
        "commit": head_sha,
        "nfs_root": nfs_root,
        "nfs_mounts": nfs_mounts,
        "df_head": probe.get("df_head", ""),
        "dirs_overview": probe.get("dirs_overview", []),
        "chosen_tilexr": chosen_tilexr,
        "tilexr_libs": tilexr_libs,
        "toolchain": probe.get("toolchain", ""),
        "ssh_config_hosts": probe.get("ssh_config_hosts", []),
        "ssh_config_head": probe.get("ssh_config_head", ""),
        "vc_worker_hosts": probe.get("vc_worker_hosts", ""),
        "train_dir_ls": probe.get("train_dir_ls", ""),
        "worker0_ps": probe.get("worker0_ps", ""),
        "worker0_npu_tail": probe.get("worker0_npu_tail", ""),
        "workers_status": probe.get("workers_status", []),
        "upload": upload_info,
        "build": build_info,
    }
    txt = clean_text(json.dumps(out_summary, ensure_ascii=False))
    if len(txt.encode("utf-8")) > 60000:
        out_summary["workers_status"] = out_summary["workers_status"][:16]
        txt = clean_text(json.dumps(out_summary, ensure_ascii=False))[:60000]
    print(txt)


if __name__ == "__main__":
    main()
