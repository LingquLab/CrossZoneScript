#!/usr/bin/env python3
"""Runs directly on worker-0 via `python3 -`: inspects TileXR SDKs, train.py config,
16-worker NPU occupancy, fixes CRLF, and builds full5_distributed binaries."""

import concurrent.futures
import json
import os
import subprocess
import time

REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dc32-fused"
REMOTE_TMP_BUILD = "/tmp/tilexr/admin/b9db057a-c06e-4853-860e-08173a9db68c/build_dc32"
REMOTE_FINAL_BUILD = REMOTE_REPO + "/.build/pooled_full5"


def sh(cmd, timeout=20):
    try:
        p = subprocess.run(
            ["bash", "--noprofile", "--norc", "-c", cmd],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout,
        )
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "TIMEOUT"


def main():
    res = {}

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
        has_fm = has_ports = has_shared_init = "0"
        if lib:
            so = os.path.join(lib, "libtile-comm.so")
            _, has_fm, _ = sh(f"nm -D '{so}' 2>/dev/null | grep -c 'TileXRUDMAFullmeshQuery' || true", 5)
            _, has_ports, _ = sh(f"nm -D '{so}' 2>/dev/null | grep -c 'TileXRUDMAGetSharedQpPortCounts' || true", 5)
            _, has_shared_init, _ = sh(f"nm -D '{so}' 2>/dev/null | grep -c 'TileXRCommInitRankWithSharedQpDomain' || true", 5)
        entry = {
            "prefix": c,
            "include": inc,
            "lib_dir": lib,
            "fm": has_fm.strip(),
            "ports": has_ports.strip(),
            "shared_init": has_shared_init.strip(),
        }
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
            res["train_" + fname] = open(fpath, errors="replace").read()[:1500]
    tpy = os.path.join(train_dir, "train.py")
    if os.path.isfile(tpy):
        res["train_py"] = open(tpy, errors="replace").read()[:1500]

    # 3. Check exact NPU process occupancy across all 16 workers
    def probe_npu(idx):
        target = f"ma-w{idx}"
        remote_cmd = (
            "echo ===W===; hostname; "
            "npu-smi info 2>/dev/null | awk '/Process id/{p=1; next} p && /^\\|/{print}'; "
            "echo ===PS===; ps -eo pid,ppid,user,args | grep -E 'train\\.py|full5_distributed|torchrun|msrun' | grep -v grep | head -n 10"
        )
        proc = subprocess.run(
            ["ssh", "-n", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", target,
             "bash", "--noprofile", "--norc", "-c", remote_cmd],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15,
        )
        out = proc.stdout
        if "===W===" in out:
            out = out.split("===W===", 1)[1].strip()
        return {"idx": idx, "target": target, "rc": proc.returncode, "out": out[:700], "err": proc.stderr[:150]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(probe_npu, i) for i in range(16)]
        workers_npu = []
        for idx, f in enumerate(futs):
            try:
                workers_npu.append(f.result())
            except Exception as e:
                workers_npu.append({"idx": idx, "rc": -1, "err": str(e)[:150]})
        res["workers_npu"] = workers_npu

    # 4. Fix CRLF on shell/python scripts and build full5_distributed binaries on worker-0
    if chosen:
        build_cmd = "\n".join([
            "set -euo pipefail",
            "source /usr/local/Ascend/cann/set_env.sh",
            f"cd '{REMOTE_REPO}'",
            r"sed -i 's/\r$//' tests/megamoe_pooled/*.sh tests/megamoe_pooled/*.py",
            f"export TILEXR_PREFIX='{chosen['prefix']}'",
            f"export TILEXR_INCLUDE_DIR='{chosen['include']}'",
            f"export TILEXR_LIBRARY_DIR='{chosen['lib_dir']}'",
            f"rm -rf '{REMOTE_TMP_BUILD}'",
            f"mkdir -p '{REMOTE_TMP_BUILD}' '{REMOTE_FINAL_BUILD}'",
            f"bash --noprofile --norc tests/megamoe_pooled/run_full5_distributed.sh build '{REMOTE_TMP_BUILD}'",
            "for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do",
            f"    cp -f '{REMOTE_TMP_BUILD}/'\"$f\" '{REMOTE_FINAL_BUILD}/'\"$f.tmp.$$\"",
            f"    mv -f '{REMOTE_FINAL_BUILD}/'\"$f.tmp.$$\" '{REMOTE_FINAL_BUILD}/'\"$f\"",
            "done",
            f"ls -lh '{REMOTE_FINAL_BUILD}/full5_distributed.o' '{REMOTE_FINAL_BUILD}/full5_distributed_profiled.o' '{REMOTE_FINAL_BUILD}/full5_distributed_host'",
        ])
        t_b0 = time.time()
        brc, bout, berr = sh(build_cmd, timeout=360)
        res["build"] = {
            "rc": brc,
            "elapsed_s": round(time.time() - t_b0, 1),
            "out_tail": bout[-1200:],
            "err_tail": berr[-1500:],
            "final_build_dir": REMOTE_FINAL_BUILD,
        }
    else:
        res["build"] = {"rc": -1, "err": "no complete TileXR SDK with include+lib found"}

    print("===BEGIN_RES===")
    print(json.dumps(res, ensure_ascii=False))
    print("===END_RES===")


if __name__ == "__main__":
    main()
