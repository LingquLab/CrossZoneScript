#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
import tempfile

COMMIT = "3587d99eca85c0e566c77c5c4caafba40264f109"
REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
MA_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
MA_PORT = "32019"
MA_USER = "root"
TARGET_WORKERS = [
    ("worker-0", "12.16.30.254"),
    ("worker-1", "12.16.32.244"),
    ("worker-2", "12.16.47.4"),
    ("worker-3", "12.16.61.210"),
    ("worker-8", "12.16.4.96"),
    ("worker-9", "12.16.55.211"),
    ("worker-10", "12.16.4.216"),
    ("worker-11", "12.16.46.162"),
]

VARIANTS = [
    ("v0_base", ""),
    ("v1_topk_lv", "-DDG_SPLIT32_TOPK_LAST_VICTIM=1"),
    ("v2_x1_tiered", "-DDG_SPLIT32_X1_STORE_MODE=4"),
    ("v2b_x1_l2last", "-DDG_SPLIT32_X1_STORE_MODE=1"),
    ("v4_hide_stage_a", "-DDG_SPLIT32_HIDE_STAGE_A=1"),
    ("v5_no_atomics", "-DDG_SPLIT32_NO_HOT_ATOMICS=1"),
    ("v6_all_opt", "-DDG_SPLIT32_TOPK_LAST_VICTIM=1 -DDG_SPLIT32_X1_STORE_MODE=4 -DDG_SPLIT32_HIDE_STAGE_A=1 -DDG_SPLIT32_NO_HOT_ATOMICS=1"),
]


def find_key():
    for kp in [
        os.path.expanduser("~/.ssh/public_huabei3_fp8.pem"),
        os.path.expanduser("~/AppData/Local/CrossZone/credentials/public_huabei3_fp8.pem"),
    ]:
        if os.path.exists(kp):
            return kp
    raise RuntimeError("SSH key public_huabei3_fp8.pem not found")


def ssh_base(key):
    return [
        "ssh", "-i", key,
        "-o", "IdentitiesOnly=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=12",
        "-p", MA_PORT,
        f"{MA_USER}@{MA_HOST}",
    ]


def clean_text(s):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def main():
    key = find_key()
    cache_repo = os.path.join(tempfile.gettempdir(), "DeepGEMM-Ascend-dispatch-opt-cache")
    if not os.path.isdir(os.path.join(cache_repo, ".git")):
        p = subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", "codex/megamoe-dispatch-opt", REPO_URL, cache_repo],
            capture_output=True, text=True, timeout=120
        )
        if p.returncode != 0:
            raise RuntimeError(f"git clone failed: {p.stderr[-500:]}")
    else:
        p = subprocess.run(
            ["git", "-C", cache_repo, "fetch", "--depth", "1", "origin", COMMIT],
            capture_output=True, text=True, timeout=120
        )
        if p.returncode != 0:
            raise RuntimeError(f"git fetch failed: {p.stderr[-500:]}")
        p = subprocess.run(
            ["git", "-C", cache_repo, "checkout", "-f", COMMIT],
            capture_output=True, text=True, timeout=60
        )
        if p.returncode != 0:
            raise RuntimeError(f"git checkout failed: {p.stderr[-500:]}")

    # Stream git archive tar.gz directly to worker-0 /mnt/sfsturbo/tilexr/workspaces/admin/repos/
    remote_unpack = (
        "set -euo pipefail\n"
        "DST=/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dispatch-opt\n"
        "TMP=${DST}.staging.$$\n"
        "mkdir -p \"$(dirname \"$DST\")\" \"$TMP\"\n"
        "tar -xzf - -C \"$TMP\"\n"
        "rm -rf \"${DST}.old\"\n"
        "if [ -d \"$DST\" ]; then mv \"$DST\" \"${DST}.old\"; fi\n"
        "mv \"$TMP\" \"$DST\"\n"
        "rm -rf \"${DST}.old\"\n"
        "echo UNPACK_OK\n"
    )
    arch = subprocess.run(
        ["git", "-C", cache_repo, "archive", "--format=tar.gz", COMMIT],
        capture_output=True, timeout=120
    )
    if arch.returncode != 0:
        raise RuntimeError(f"git archive failed: {arch.stderr.decode('utf-8', 'replace')[-500:]}")

    p_up = subprocess.run(
        ssh_base(key) + [f"bash -c {json.dumps(remote_unpack)}"],
        input=arch.stdout, capture_output=True, timeout=180
    )
    if p_up.returncode != 0 or b"UNPACK_OK" not in p_up.stdout:
        raise RuntimeError(
            f"upload failed rc={p_up.returncode}: out={p_up.stdout.decode('utf-8','replace')[-500:]} "
            f"err={p_up.stderr.decode('utf-8','replace')[-500:]}"
        )

    # Build all 7 variants in parallel on worker-0 + discover worker SSH ports & NPU status
    build_lines = [
        "set -euo pipefail",
        "source /usr/local/Ascend/cann-9.2.2/set_env.sh",
        "export TILEXR_PREFIX=/mnt/sfsturbo/tilexr/workspaces/f00813936/exp_pr297_sj64_v1/install_noprof",
        "REPO=/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dispatch-opt",
        "INST_ROOT=/mnt/sfsturbo/tilexr/workspaces/admin/installs",
        "mkdir -p \"$INST_ROOT\" /tmp/tilexr/admin/dispatch_opt_builds",
        "PIDS=()",
        "NAMES=()",
    ]
    for name, flags in VARIANTS:
        build_lines.append(
            f"( BDIR=/tmp/tilexr/admin/dispatch_opt_builds/{name}; "
            f"IDIR=$INST_ROOT/dispatch_opt_{name}; "
            f"rm -rf \"$BDIR\" && mkdir -p \"$BDIR\" \"$IDIR\"; "
            f"DISPATCH_EXTRA_FLAGS={json.dumps(flags)} bash \"$REPO/tests/megamoe_pooled/run_full5_distributed.sh\" build \"$BDIR\" "
            f"> \"$BDIR/build.log\" 2>&1 && "
            f"cp -f \"$BDIR/full5_distributed.o\" \"$IDIR/full5_distributed.o.tmp\" && mv -f \"$IDIR/full5_distributed.o.tmp\" \"$IDIR/full5_distributed.o\" && "
            f"cp -f \"$BDIR/full5_distributed_profiled.o\" \"$IDIR/full5_distributed_profiled.o.tmp\" && mv -f \"$IDIR/full5_distributed_profiled.o.tmp\" \"$IDIR/full5_distributed_profiled.o\" && "
            f"cp -f \"$BDIR/full5_distributed_host\" \"$IDIR/full5_distributed_host.tmp\" && mv -f \"$IDIR/full5_distributed_host.tmp\" \"$IDIR/full5_distributed_host\" && "
            f"echo \"BUILD_OK:{name}\" ) &"
        )
        build_lines.append(f"PIDS+=($!); NAMES+=({name})")

    build_lines += [
        "FAIL=0",
        "for i in \"${!PIDS[@]}\"; do",
        "  if ! wait \"${PIDS[$i]}\"; then",
        "    echo \"BUILD_FAIL:${NAMES[$i]}\"",
        "    tail -n 30 \"/tmp/tilexr/admin/dispatch_opt_builds/${NAMES[$i]}/build.log\" || true",
        "    FAIL=1",
        "  fi",
        "done",
        "echo \"=== TRAIN_PY_META ===\"",
        "cat /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/startup.json 2>/dev/null || true",
        "echo \"\"",
        "cat /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py 2>/dev/null | head -n 45 || true",
        "echo \"=== WORKER_SSH_AND_NPU ===\"",
        "python3 - <<'PYEOF'",
        "import socket, subprocess, concurrent.futures, json",
        f"workers = {json.dumps(TARGET_WORKERS)}",
        "def find_port(ip):",
        "    for port in (2222, 22):",
        "        try:",
        "            with socket.create_connection((ip, port), timeout=0.4) as s:",
        "                b = s.recv(32)",
        "                if b.startswith(b'SSH-'): return port",
        "        except Exception: pass",
        "    def chk(p):",
        "        try:",
        "            with socket.create_connection((ip, p), timeout=0.15) as s:",
        "                s.settimeout(0.25)",
        "                b = s.recv(32)",
        "                if b.startswith(b'SSH-'): return p",
        "        except Exception: pass",
        "        return None",
        "    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:",
        "        for r in ex.map(chk, range(30000, 31001)):",
        "            if r: return r",
        "    return None",
        "res = []",
        "for name, ip in workers:",
        "    port = 2222 if name == 'worker-0' else find_port(ip)",
        "    if name == 'worker-0':",
        "        cmd = ['bash', '-lc', 'npu-smi info 2>/dev/null | grep -E \"^[|] [0-9]+ .*[|].*[0-9]+ \" | tail -n 12; echo \"---PS---\"; ps -ef | grep -E \"full5|dispatch|train\\.py|bisheng\" | grep -v grep | head -n 10']",
        "    elif port:",
        "        cmd = ['ssh', '-o', 'StrictHostKeyChecking=no', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-p', str(port), f'root@{ip}', 'npu-smi info 2>/dev/null | grep -E \"^[|] [0-9]+ .*[|].*[0-9]+ \" | tail -n 12; echo \"---PS---\"; ps -ef | grep -E \"full5|dispatch|train\\.py|bisheng\" | grep -v grep | head -n 10']",
        "    else:",
        "        res.append({'name': name, 'ip': ip, 'port': None})",
        "        continue",
        "    p = subprocess.run(cmd, capture_output=True, text=True, timeout=15)",
        "    res.append({'name': name, 'ip': ip, 'port': port, 'rc': p.returncode, 'out': p.stdout.strip()[:600]})",
        "print(json.dumps(res, ensure_ascii=False))",
        "PYEOF",
        "exit $FAIL",
    ]
    remote_sh = "\n".join(build_lines) + "\n"
    p_bld = subprocess.run(
        ssh_base(key) + ["bash -s"],
        input=remote_sh.encode("utf-8"), capture_output=True, timeout=480
    )
    out = clean_text(p_bld.stdout.decode("utf-8", "replace"))
    err = clean_text(p_bld.stderr.decode("utf-8", "replace"))
    # Strip ModelArts banner lines before our markers
    summary = {"rc": p_bld.returncode, "out": out[-24000:], "err": err[-2000:]}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sys.exit(0 if p_bld.returncode == 0 else 1)


if __name__ == "__main__":
    main()
