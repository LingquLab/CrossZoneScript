#!/usr/bin/env python3
"""Probe ModelArts job workers, NFS mounts, reusable TileXR builds, and NPU occupancy."""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

JOB_TEXT = """
作业ID
e43a18c5-1d37-44e8-a81d-53526a1c0a39
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31215
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
worker-0: 12.16.18.238
worker-1: 12.16.47.43
worker-2: 12.16.40.178
worker-3: 12.16.35.142
worker-4: 12.16.58.10
worker-5: 12.16.49.73
worker-6: 12.16.12.170
worker-7: 12.16.39.232
worker-8: 12.16.37.33
worker-9: 12.16.61.118
worker-10: 12.16.52.184
worker-11: 12.16.6.188
worker-12: 12.16.53.112
worker-13: 12.16.41.205
worker-14: 12.16.38.48
worker-15: 12.16.57.183
"""

TARGET_WORKERS = [f"worker-{i}" for i in (4, 5, 6, 7, 12, 13, 14, 15)]


def run_on_entry(entry, key_path, remote_cmd, timeout=90):
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    ssh_cmd = [
        ssh_bin,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
        "-i", str(key_path),
        "-p", str(entry["port"]),
        f"{entry['user']}@{entry['host']}",
        remote_cmd,
    ]
    res = subprocess.run(ssh_cmd, capture_output=True, text=True, timeout=timeout)
    return res.returncode, res.stdout, res.stderr


def main():
    job_file = SCRIPT_DIR / "_job_page.txt"
    job_file.write_text(JOB_TEXT, encoding="utf-8")
    parsed = mw.parse_job_text(JOB_TEXT)
    key_path = mw.find_private_key(parsed["key_pair"])
    if not key_path:
        print(json.dumps({"error": f"key not found: {parsed['key_pair']}"}))
        return 1

    # Use modelarts_workers connect CLI
    cproc = subprocess.run(
        [sys.executable, str(SCRIPT_DIR / "modelarts_workers.py"), "connect", "--input", str(job_file), "--json"],
        capture_output=True, text=True, timeout=120,
    )
    if cproc.returncode != 0:
        print(json.dumps({"error": "connect failed", "rc": cproc.returncode, "out": cproc.stdout[-2000:], "err": cproc.stderr[-1000:]}))
        return 1
    conn = json.loads(cproc.stdout)
    workers_summary = []
    for w in conn.get("workers", []):
        workers_summary.append({
            "name": w.get("name"),
            "ip": w.get("ip"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "hostname": w.get("hostname"),
            "npu_count": w.get("npu_count"),
            "ok": w.get("ok"),
            "error": w.get("error"),
        })

    # Inspect NFS, existing builds, tools, CANN, driver, and target workers' NPU occupancy from worker-0
    inspect_script = r"""
set -u
echo "===NFS==="
df -Th 2>/dev/null | awk '$2 ~ /nfs|fuse|lustre|sfs/ || $7 ~ /sfs|efs|mnt|cache/ {print $2, $7, $4}'
echo "===CANN_DRIVER==="
ls -d /usr/local/Ascend/ascend-toolkit/latest /usr/local/Ascend/cann* 2>/dev/null || true
cat /usr/local/Ascend/ascend-toolkit/latest/version.cfg 2>/dev/null | head -n 5 || true
cat /usr/local/Ascend/driver/version.info 2>/dev/null | head -n 5 || true
which msprof mpirun cmake ninja git python3 g++ 2>/dev/null || true
mpirun --version 2>/dev/null | head -n 2 || true
echo "===EXISTING_TILEXR==="
for root in /mnt/sfsturbo /mnt/sfs /mnt/efs /efs /cache /home/ma-user; do
  if [ -d "$root" ]; then
    echo "ROOT:$root"
    ls -la "$root" 2>/dev/null | head -n 25
    if [ -d "$root/tilexr" ]; then
      find "$root/tilexr" -maxdepth 4 \( -name "tilexr_combine_ht_test" -o -name "TileXR*" -o -name "build*" \) 2>/dev/null | head -n 40
    fi
  fi
done
echo "===SSH_CONFIG==="
grep -E "^Host |HostName |Port " /root/.ssh/config 2>/dev/null | head -n 60 || true
echo "===ENV_MA==="
env | grep -E "^(MA_|VC_|ASCEND_|PATH=)" | head -n 30
"""
    rc, out, err = run_on_entry(parsed["entry"], key_path, f"bash -lc {shlex.quote(inspect_script)}", timeout=90)

    # Probe NPU occupancy on target 8 workers
    target_map = {w["name"]: w for w in conn.get("workers", []) if w.get("name") in TARGET_WORKERS}
    npu_probe_cmd = r"""
python3 - <<'PY'
import json, subprocess, re
procs = {}
for dev in range(8):
    r = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(dev)], capture_output=True, text=True)
    pids = re.findall(r"Process id\s*:\s*(\d+)", r.stdout)
    procs[str(dev)] = pids
ps = subprocess.run(["ps", "-eo", "pid,ppid,user,args"], capture_output=True, text=True).stdout
pid_cmd = {}
for line in ps.splitlines()[1:]:
    parts = line.strip().split(None, 3)
    if len(parts) >= 4:
        pid_cmd[parts[0]] = parts[3][:120]
unique_pids = sorted({p for lst in procs.values() for p in lst})
print(json.dumps({"busy_devs": sum(1 for v in procs.values() if v), "pids": {p: pid_cmd.get(p, "?") for p in unique_pids}}))
PY
"""
    # Run via worker-0 ssh to each target worker in parallel
    batch_probe = "python3 - <<'PY'\nimport json, subprocess\n"
    targets_json = json.dumps([
        {"name": n, "target": target_map[n].get("ssh_target") or target_map[n].get("ip"), "port": target_map[n].get("ssh_port") or 2222}
        for n in TARGET_WORKERS if n in target_map
    ])
    batch_probe += f"targets = {targets_json}\n"
    batch_probe += f"inner = {npu_probe_cmd!r}\n"
    batch_probe += r"""
from concurrent.futures import ThreadPoolExecutor
def check(t):
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
           "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR", "-p", str(t["port"]), t["target"], inner]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    try:
        data = json.loads(out)
    except Exception:
        data = {"raw": out[:200], "rc": r.returncode, "err": r.stderr[:200]}
    return t["name"], data
with ThreadPoolExecutor(max_workers=8) as ex:
    res = dict(ex.map(check, targets))
print("NPU_JSON:" + json.dumps(res))
PY
"""
    rc2, out2, err2 = run_on_entry(parsed["entry"], key_path, batch_probe, timeout=60)
    npu_status = {}
    for line in out2.splitlines():
        if line.startswith("NPU_JSON:"):
            try:
                npu_status = json.loads(line[len("NPU_JSON:"):])
            except Exception:
                npu_status = {"parse_error": line[:300]}

    result = {
        "ok": True,
        "key_found": key_path.name,
        "worker_count": len(workers_summary),
        "workers": workers_summary,
        "shared_nfs_mounts": conn.get("shared_nfs_mounts", []),
        "inspect_rc": rc,
        "inspect_out": out[-8000:],
        "npu_status": npu_status,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
