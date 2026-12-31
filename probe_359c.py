#!/usr/bin/env python3
"""Probe ModelArts job 359c3b01 (port 32364): discover 8 workers, check NPU occupancy, verify binary & mpirun."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

JOB_TEXT = """
作业ID
359c3b01-2e43-43d9-ad9a-e6bc022c6bb6
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:32364
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
8
worker-0: 12.16.35.142
worker-1: 12.16.12.170
worker-2: 12.16.49.73
worker-3: 12.16.39.232
worker-4: 12.16.13.232
worker-5: 12.16.51.50
worker-6: 12.16.52.67
worker-7: 12.16.41.113
"""

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 32364}
KEY_PAIR = "public_huabei3_fp8"


def run_entry(key_path, remote_cmd, timeout=90):
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        remote_cmd,
    ]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def main():
    job_file = SCRIPT_DIR / "_job_359c.txt"
    job_file.write_text(JOB_TEXT, encoding="utf-8")
    key_path = mw.find_private_key(KEY_PAIR)

    cproc = subprocess.run(
        [sys.executable, str(SCRIPT_DIR / "modelarts_workers.py"), "connect", "--input", str(job_file), "--json"],
        capture_output=True, text=True, timeout=120,
    )
    if cproc.returncode != 0:
        print(json.dumps({"ok": False, "stage": "connect", "rc": cproc.returncode, "out": cproc.stdout[-2000:], "err": cproc.stderr[-1000:]}))
        return 1
    conn = json.loads(cproc.stdout)
    workers = [
        {"name": w.get("name"), "ip": w.get("ip"), "ssh_target": w.get("ssh_target"), "ssh_port": w.get("ssh_port"), "npu_count": w.get("npu_count"), "ok": w.get("ok")}
        for w in conn.get("workers", [])
    ]

    # Check NPU occupancy across all 8 workers + check reusable binary + quick mpirun hostname test
    targets_json = json.dumps([
        {"name": w["name"], "target": w["ssh_target"] or w["ip"], "port": w["ssh_port"] or 2222}
        for w in workers
    ])
    check_py = f"""
import json, subprocess, re
from concurrent.futures import ThreadPoolExecutor
targets = {targets_json}
inner = r'''
import json, re, subprocess
pids = set()
for d in range(8):
    r = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(d)], capture_output=True, text=True)
    for p in re.findall(r"Process id\\s*:\\s*(\\d+)", r.stdout): pids.add(p)
info = {{}}
if pids:
    ps = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True).stdout
    for ln in ps.splitlines()[1:]:
        sp = ln.strip().split(None, 1)
        if len(sp) == 2 and sp[0] in pids: info[sp[0]] = sp[1][:120]
print(json.dumps(info))
'''
def check(t):
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
           "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR", "-p", str(t["port"]), t["target"], "python3 -c " + repr(inner)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
    lines = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("{{")]
    return t["name"], (json.loads(lines[-1]) if lines else {{"_err": f"rc={{r.returncode}}"}})
with ThreadPoolExecutor(max_workers=8) as ex:
    npu = dict(ex.map(check, targets))

# Test mpirun across all 8 workers (1 slot each -> hostname)
hf = "/tmp/_hf_359c_test"
with open(hf, "w") as f:
    for t in targets:
        f.write(f"{{t['target']}} slots=8\\n")
mpi = subprocess.run([
    "mpirun", "--allow-run-as-root", "--hostfile", hf, "-np", "8",
    "--map-by", "ppr:1:node", "--rank-by", "slot", "--bind-to", "none",
    "-mca", "plm_rsh_args", "-p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null",
    "-mca", "oob_tcp_if_include", "eth0", "-mca", "btl_tcp_if_include", "eth0",
    "hostname"
], capture_output=True, text=True, timeout=30)

import os
bin_ok = os.access("/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix/bin/tilexr_combine_ht_test", os.X_OK)
b70a_res = 0
rp = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261230_t1_fuseso_t3_b70a/results.jsonl"
if os.path.isfile(rp):
    b70a_res = sum(1 for ln in open(rp) if ln.strip())
print("PROBE_JSON:" + json.dumps({{
    "bin_ok": bin_ok,
    "b70a_results_count": b70a_res,
    "mpi_rc": mpi.returncode,
    "mpi_hosts": sorted([ln.strip() for ln in mpi.stdout.splitlines() if ln.strip()]),
    "mpi_err": mpi.stderr[-400:],
    "npu": npu
}}))
"""
    r2 = run_entry(key_path, f"python3 -c {shlex.quote(check_py)}", timeout=90)
    probe = None
    for ln in r2.stdout.splitlines():
        if ln.startswith("PROBE_JSON:"):
            probe = json.loads(ln[len("PROBE_JSON:"):])
    print(json.dumps({"ok": True, "workers": workers, "probe": probe, "raw_err": r2.stderr[-400:] if probe is None else ""}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
