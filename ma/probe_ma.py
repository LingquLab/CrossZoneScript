#!/usr/bin/env python3
"""Read-only probe of ModelArts 16-node job focusing on worker-0..3 and worker-8..11 (64P)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402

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
worker-4: 10.129.107.70
worker-5: 10.129.106.187
worker-6: 10.129.111.251
worker-7: 10.129.104.188
worker-8: 10.129.110.103
worker-9: 10.129.104.218
worker-10: 10.129.105.49
worker-11: 10.129.108.117
worker-12: 10.129.104.52
worker-13: 10.129.107.191
worker-14: 10.129.110.113
worker-15: 10.129.110.244
"""

TARGET_WORKERS = [
    "worker-0", "worker-1", "worker-2", "worker-3",
    "worker-8", "worker-9", "worker-10", "worker-11",
]

PROBE_CMD = r"""python3 - <<'PY'
import glob, json, os, re, shutil, subprocess

def run_cmd(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return -1, "", str(e)

hostname = os.uname().nodename
davincis = sorted(glob.glob("/dev/davinci[0-9]*"))
rc_smi, out_smi, _ = run_cmd("npu-smi info", timeout=15)
busy_procs = []
in_proc = False
for line in out_smi.splitlines():
    if "Process id" in line:
        in_proc = True
        continue
    if in_proc:
        s = line.strip()
        if not s or s.startswith("+") or s.startswith("="):
            continue
        if "No running processes" in s:
            continue
        busy_procs.append(s[:120])

info = {
    "hostname": hostname,
    "npu_devs": len(davincis),
    "npu_smi_rc": rc_smi,
    "busy_procs": busy_procs[:16],
    "train_ps": run_cmd("ps -eo pid,ppid,cmd | grep -E 'train\\.py' | grep -v grep || true")[1].splitlines()[:8],
    "eth0_ip": run_cmd("hostname -I")[1].split()[:3],
}

# Extra inventory on worker-0 only
is_w0 = hostname.endswith("-0") or os.environ.get("VC_TASK_INDEX") == "0" or os.environ.get("MA_TASK_INDEX") == "0"
if is_w0:
    _, train_ls, _ = run_cmd("ls -la /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/ 2>/dev/null || true")
    info["train_dir"] = train_ls.splitlines()[:15]
    _, df_out, _ = run_cmd("df -Th | grep -E 'nfs|efs|sfs|fuse|lustre' || true")
    info["shared_mounts"] = df_out.splitlines()[:12]
    _, cann_ls, _ = run_cmd("ls -la /usr/local/Ascend /usr/local/Ascend/ascend-toolkit 2>/dev/null || true")
    info["ascend_dir"] = cann_ls.splitlines()[:20]
    _, bisheng_v, _ = run_cmd("bash -lc 'source /usr/local/Ascend/ascend-toolkit/set_env.sh 2>/dev/null || true; which bisheng; bisheng --version 2>&1 | head -n 2; which g++; g++ --version | head -n 1; find /usr/local/Ascend -maxdepth 3 -name set_env.sh 2>/dev/null'")
    info["toolchain"] = bisheng_v.splitlines()[:15]
    # Search for existing TileXR / CANN 9.3 / DeepGEMM on shared mounts or /opt /home /root
    _, search_out, _ = run_cmd(
        "for d in /mnt /home/ma-user /opt /root /share /efs /sfs /data; do "
        "  [ -d \"$d\" ] && echo \"DIR:$d:\" && ls -la \"$d\" 2>/dev/null | head -n 20; "
        "done"
    )
    info["top_dirs"] = search_out.splitlines()[:60]
    _, find_txr, _ = run_cmd(
        "find /mnt /opt /usr/local /home/ma-user /root -maxdepth 5 "
        "\\( -name 'libtile-comm.so' -o -name 'tilexr*' -o -name 'TileXR*' -o -name 'cann*' \\) 2>/dev/null | head -n 40"
    )
    info["tilexr_cann_hits"] = find_txr.splitlines()[:40]
    # Check HCA / RoCE / hccn_tool or supernode info
    _, topo_out, _ = run_cmd("npu-smi info -l 2>/dev/null | head -n 10; ls /dev/urma* /dev/ub* 2>/dev/null || true")
    info["npu_topo"] = topo_out.splitlines()[:15]
    # Check env keys (names only or safe non-secret values)
    safe_env = {}
    for k in ("ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "MA_JOB_NAME", "MA_JOB_START_TIME", "MA_NUM_HOSTS", "VC_WORKER_NUM"):
        if k in os.environ:
            safe_env[k] = os.environ[k]
    info["safe_env"] = safe_env

print("__PROBE__" + json.dumps(info, ensure_ascii=False))
PY
"""


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def main() -> int:
    parsed = ma.parse_job_text(JOB_TEXT)
    extra_dirs = [Path.home() / ".ssh", Path.home(), Path.cwd()]
    key_file = ma.find_private_key(parsed["key_pair"], extra_dirs)
    if key_file is None:
        sys.stderr.write(f"Private key matching {parsed['key_pair']!r} not found in {[str(d) for d in extra_dirs]}\n")
        return 2

    res = ma.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=(30000, 30200),
        fallback_end=31000,
        exec_cmd=PROBE_CMD,
        selected_workers=TARGET_WORKERS,
        timeout=90,
    )

    # Check green host git access to DeepGEMM-Ascend
    git_ok = False
    git_head = ""
    try:
        gp = subprocess.run(
            ["git", "ls-remote", "https://github.com/LingquLab/DeepGEMM-Ascend.git", "HEAD"],
            capture_output=True, text=True, timeout=15,
        )
        git_ok = gp.returncode == 0
        git_head = gp.stdout.strip()[:80] if git_ok else gp.stderr.strip()[:120]
    except Exception as exc:
        git_head = str(exc)[:120]

    workers_out = []
    for w in res.get("workers", []):
        entry = {
            "name": w.get("name"),
            "ip": w.get("ip"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "discovery": w.get("discovery"),
            "ok": w.get("ok"),
            "exit_code": w.get("exit_code"),
        }
        stdout = w.get("stdout") or ""
        marker = "__PROBE__"
        idx = stdout.find(marker)
        if idx >= 0:
            line = stdout[idx + len(marker):].splitlines()[0]
            try:
                entry["probe"] = json.loads(line)
            except Exception:
                entry["raw_tail"] = stdout[-400:]
        else:
            entry["raw_tail"] = stdout[-400:]
        if not w.get("ok"):
            entry["error"] = (w.get("error") or w.get("stderr") or "")[-300:]
        workers_out.append(entry)

    out = {
        "job_id": res.get("job_id"),
        "worker_count": res.get("worker_count"),
        "all_ok": res.get("all_ok"),
        "elapsed_s": res.get("elapsed_s"),
        "key_found": key_file.name,
        "shared_nfs_mounts": res.get("shared_nfs_mounts"),
        "green_git_deepgemm_ok": git_ok,
        "green_git_deepgemm_info": git_head,
        "workers": workers_out,
    }
    print(clean_text(json.dumps(out, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BaseException as exc:
        if isinstance(exc, SystemExit):
            raise
        print(clean_text(json.dumps({"fatal_error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)))
        raise SystemExit(0)
