#!/usr/bin/env python3
"""Phase 1b: Fix CRLF, pick full TileXR SDK (include + libtile-comm.so), build full5 binaries on worker-0,
inspect train.py startup config, and check exact NPU occupancy across all 16 workers."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

GATEWAY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
GATEWAY_PORT = "31586"
GATEWAY_USER = "root"
KEY_NAME = "public_huabei3_fp8"
JOB_ID = "b9db057a-c06e-4853-860e-08173a9db68c"
WIN_USER = "admin"
REMOTE_REPO = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos/DeepGEMM-Ascend-dc32-fused"
REMOTE_TMP_BUILD = f"/tmp/tilexr/{WIN_USER}/{JOB_ID}/build_dc32"
REMOTE_FINAL_BUILD = f"{REMOTE_REPO}/.build/pooled_full5"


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


def run_remote(key_path: str, script: str, timeout: int = 420) -> str:
    cmd = [
        "ssh", "-i", key_path, "-p", GATEWAY_PORT,
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
        "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=6",
        f"{GATEWAY_USER}@{GATEWAY_HOST}", "bash --noprofile --norc -s",
    ]
    proc = subprocess.run(cmd, input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    out = clean_text(proc.stdout.decode("utf-8", errors="replace"))
    err = clean_text(proc.stderr.decode("utf-8", errors="replace"))
    if proc.returncode != 0:
        raise RuntimeError(f"rc={proc.returncode} out={out[-1800:]} err={err[-1800:]}")
    return out


def extract_marker(text: str, begin: str, end: str) -> str:
    i = text.find(begin)
    j = text.find(end, i + len(begin)) if i >= 0 else -1
    if i < 0 or j < 0:
        raise RuntimeError(f"markers not found: out={text[-1200:]}")
    return text[i + len(begin):j].strip()


REMOTE_SCRIPT = rf'''
set -euo pipefail
python3 - <<'PY'
import concurrent.futures, json, os, subprocess, time

REMOTE_REPO = "{REMOTE_REPO}"
REMOTE_TMP_BUILD = "{REMOTE_TMP_BUILD}"
REMOTE_FINAL_BUILD = "{REMOTE_FINAL_BUILD}"

def sh(cmd, timeout=20):
    try:
        p = subprocess.run(["bash", "--noprofile", "--norc", "-c", cmd],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "TIMEOUT"

res = {{}}

# 1. Inspect candidate TileXR SDK prefixes
candidates = [
    "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p",
    "/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/installs/tilexr-sdk-2018be38c187",
    "/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk",
    "/mnt/sfsturbo/tilexr/workspaces/l00826879/installs/xcab-dual32",
    "/mnt/sfsturbo/tilexr/workspaces/l00826879/installs/pr290",
    "/mnt/sfsturbo/tilexr/workspaces/l00826879/installs/pr289",
]
sdk_info = []
chosen = None
for c in candidates:
    if not os.path.isdir(c):
        continue
    inc = os.path.join(c, "include") if os.path.isfile(os.path.join(c, "include/tilexr/comm/udma/device/api.h")) else ""
    lib = ""
    for lsub in ("lib64", "lib", ""):
        cand = os.path.join(c, lsub, "libtile-comm.so") if lsub else os.path.join(c, "libtile-comm.so")
        if os.path.isfile(cand):
            lib = os.path.dirname(cand)
            break
    has_fm = "0"
    has_ports = "0"
    has_shared_init = "0"
    if lib:
        so = os.path.join(lib, "libtile-comm.so")
        _, has_fm, _ = sh(f"nm -D '{{so}}' 2>/dev/null | grep -c 'TileXRUDMAFullmeshQuery' || true", 5)
        _, has_ports, _ = sh(f"nm -D '{{so}}' 2>/dev/null | grep -c 'TileXRUDMAGetSharedQpPortCounts' || true", 5)
        _, has_shared_init, _ = sh(f"nm -D '{{so}}' 2>/dev/null | grep -c 'TileXRCommInitRankWithSharedQpDomain' || true", 5)
    entry = {{
        "prefix": c, "include": inc, "lib_dir": lib,
        "fm": has_fm.strip(), "ports": has_ports.strip(), "shared_init": has_shared_init.strip(),
    }}
    sdk_info.append(entry)
    if not chosen and inc and lib and has_fm.strip() != "0" and has_ports.strip() != "0" and has_shared_init.strip() != "0":
        chosen = entry
res["sdk_candidates"] = sdk_info
res["chosen_sdk"] = chosen

# 2. Inspect train.py startup config
train_dir = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
for fname in ("startup.json", "configuration.json", "processes.json"):
    fpath = os.path.join(train_dir, fname)
    if os.path.isfile(fpath):
        res[f"train_{{fname}}"] = open(fpath, errors="replace").read()[:1500]
if os.path.isfile(os.path.join(train_dir, "train.py")):
    res["train_py"] = open(os.path.join(train_dir, "train.py"), errors="replace").read()[:1500]

# 3. Check exact NPU process occupancy across all 16 workers
def probe_npu(idx):
    target = f"ma-w{{idx}}"
    cmd = (
        f"ssh -n -o BatchMode=yes -o ConnectTimeout=6 {{target}} "
        f"\"bash --noprofile --norc -c 'echo ===W===; hostname; "
        f"npu-smi info 2>/dev/null | awk \\\"/Process id/{{p=1; next}} p && /^\\\\|/{{print}}\\\"; "
        f"echo ===PS===; ps -eo pid,ppid,user,args | grep -E \\\"train\\\\.py|full5_distributed|torchrun|msrun\\\" | grep -v grep | head -n 10'\""
    )
    rc, out, err = sh(cmd, timeout=15)
    if "===W===" in out:
        out = out.split("===W===", 1)[1].strip()
    return {{"idx": idx, "target": target, "rc": rc, "out": out[:700], "err": err[:150]}}

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    res["workers_npu"] = [f.result() for f in [ex.submit(probe_npu, i) for i in range(16)]]

# 4. Fix CRLF on shell/python scripts and build full5_distributed binaries on worker-0
if chosen:
    build_cmd = f"""
set -euo pipefail
source /usr/local/Ascend/cann/set_env.sh
cd '{{REMOTE_REPO}}'
sed -i 's/\\r$//' tests/megamoe_pooled/*.sh tests/megamoe_pooled/*.py
export TILEXR_PREFIX='{{chosen["prefix"]}}'
export TILEXR_INCLUDE_DIR='{{chosen["include"]}}'
export TILEXR_LIBRARY_DIR='{{chosen["lib_dir"]}}'
rm -rf '{{REMOTE_TMP_BUILD}}'
mkdir -p '{{REMOTE_TMP_BUILD}}' '{{REMOTE_FINAL_BUILD}}'
bash --noprofile --norc tests/megamoe_pooled/run_full5_distributed.sh build '{{REMOTE_TMP_BUILD}}'
for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do
    cp -f "{{REMOTE_TMP_BUILD}}/$f" "{{REMOTE_FINAL_BUILD}}/$f.tmp.$$"
    mv -f "{{REMOTE_FINAL_BUILD}}/$f.tmp.$$" "{{REMOTE_FINAL_BUILD}}/$f"
done
ls -lh '{{REMOTE_FINAL_BUILD}}/full5_distributed.o' '{{REMOTE_FINAL_BUILD}}/full5_distributed_profiled.o' '{{REMOTE_FINAL_BUILD}}/full5_distributed_host'
"""
    t_b0 = time.time()
    brc, bout, berr = sh(build_cmd, timeout=360)
    res["build"] = {{
        "rc": brc,
        "elapsed_s": round(time.time() - t_b0, 1),
        "out_tail": bout[-1200:],
        "err_tail": berr[-1500:],
        "final_build_dir": REMOTE_FINAL_BUILD,
    }}
else:
    res["build"] = {{"rc": -1, "err": "no complete TileXR SDK with include+lib found"}}

print("===BEGIN_RES===")
print(json.dumps(res, ensure_ascii=False))
print("===END_RES===")
PY
'''


def main():
    t0 = time.time()
    key_path = find_ssh_key()
    raw = run_remote(key_path, REMOTE_SCRIPT, timeout=450)
    data = json.loads(extract_marker(raw, "===BEGIN_RES===", "===END_RES==="))
    data["total_elapsed_s"] = round(time.time() - t0, 1)
    txt = clean_text(json.dumps(data, ensure_ascii=False))
    if len(txt.encode("utf-8")) > 60000:
        txt = txt[:60000]
    print(txt)
    if data.get("build", {}).get("rc", -1) != 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
