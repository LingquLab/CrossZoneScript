#!/usr/bin/env python3
"""Read-only inspector for busy NPU processes on a multi-node job (zero kill, zero touch)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_PY = r'''import concurrent.futures, json, os, re, subprocess, time

NODE_CODE = r"""import json, os, re, subprocess, time

def parse_smi():
    out = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
    devs = []
    procs = {}
    section = 0
    cur_dev = None
    for line in out.splitlines():
        ls = line.strip()
        if "Process id" in ls and "Process name" in ls:
            section = 1
            continue
        if section == 0:
            m = re.match(r"^\|\s*(\d+)\s+(\S+)\s+\|\s*(\S+)\s+\|\s*([0-9.]+)\s+([0-9.]+)\s*\|", ls)
            if m:
                cur_dev = int(m.group(1))
            elif cur_dev is not None:
                m2 = re.match(r"^\|\s*\d+\s+\S+\s+\|\s*\S+\s+\|\s*(\d+)\s+(\d+)\s*/\s*(\d+)\s+(\d+)\s*/\s*(\d+)\s*\|", ls)
                if m2:
                    devs.append({"d": cur_dev, "aic": int(m2.group(1)), "hbm_used": int(m2.group(4)), "hbm_tot": int(m2.group(5))})
                    cur_dev = None
        else:
            m3 = re.match(r"^\|\s*(\d+)\s+\|\s*(\d+)\s+\|\s*(\S+)\s+\|\s*(\d+)\s*\|", ls)
            if m3:
                pid = int(m3.group(2))
                procs.setdefault(pid, {"name": m3.group(3), "mem": int(m3.group(4)), "devs": []})["devs"].append(int(m3.group(1)))
            else:
                m4 = re.match(r"^\|\s*(\d+)\s+\S+\s+\|\s*(\d+)\s+\|\s*(\S+)\s+\|\s*(\d+)\s*\|", ls)
                if m4:
                    pid = int(m4.group(2))
                    procs.setdefault(pid, {"name": m4.group(3), "mem": int(m4.group(4)), "devs": []})["devs"].append(int(m4.group(1)))
    return devs, procs, out

def cpu_ticks(pid):
    try:
        s = open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="ignore").read()
        parts = s.rsplit(")", 1)[1].split()
        return int(parts[11]) + int(parts[12]), parts[0]
    except Exception:
        return None, None

def ps_info(pids):
    if not pids:
        return {}
    res = subprocess.run(["ps", "-o", "pid=,ppid=,user=,etime=,pcpu=,stat=,args=", "-p", ",".join(str(p) for p in pids)], capture_output=True, text=True, timeout=10).stdout
    info = {}
    for line in res.splitlines():
        parts = line.strip().split(None, 6)
        if len(parts) < 7:
            continue
        pid = int(parts[0])
        cwd = ""
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            pass
        info[pid] = {
            "ppid": int(parts[1]),
            "user": parts[2],
            "etime": parts[3],
            "pcpu": parts[4],
            "stat": parts[5],
            "cmd": parts[6][:160],
            "cwd": cwd[:100],
        }
    return info

d1, p1, raw1 = parse_smi()
t1 = {pid: cpu_ticks(pid) for pid in p1}
time.sleep(2.0)
d2, p2, _ = parse_smi()
t2 = {pid: cpu_ticks(pid) for pid in p1}
pi = ps_info(sorted(p1))

# Also extract raw npu-smi top lines (power/aicore/hbm) for clarity
smi_snip = []
for ln in raw1.splitlines():
    if any(k in ln for k in ("Ascend", "950", "910")) or re.search(r"\|\s*\d+\s+\d+\s*/\s*\d+", ln):
        smi_snip.append(ln.strip()[:100])

proc_rows = []
for pid in sorted(p1)[:10]:
    c1, st = t1.get(pid, (None, None))
    c2, _ = t2.get(pid, (None, None))
    dcpu = (c2 - c1) if (c1 is not None and c2 is not None) else None
    meta = pi.get(pid, {})
    proc_rows.append({
        "pid": pid,
        "name": p1[pid]["name"],
        "n_devs": len(p1[pid]["devs"]),
        "mem_mb": p1[pid]["mem"],
        "d_cpu_ticks_2s": dcpu,
        **meta,
    })

print("BI")
print(json.dumps({
    "host": os.uname().nodename.split(".")[0],
    "n_procs": len(p1),
    "sample_devs_t1": d1[:8],
    "sample_devs_t2": d2[:8],
    "smi_snip": smi_snip[:10],
    "procs": proc_rows,
}))
print("EI")
"""

vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
my_ip = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]
def one(item):
    ni, h = item
    if ni == 0:
        av = ["python3", "-B", "-"]
    else:
        av = [
            "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
            f"root@{h}", "python3 -B -",
        ]
    try:
        r = subprocess.run(av, input=NODE_CODE, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BI\n" in so and "\nEI" in so:
            return str(ni), json.loads(so.split("BI\n", 1)[1].split("\nEI", 1)[0].strip())
        return str(ni), {"rc": r.returncode}
    except Exception as exc:
        return str(ni), {"err": type(exc).__name__}

# Detailed check on nodes 0,4,8,12 and quick summary on all
detail_idxs = [i for i in (0, 4, 8, 12) if i < len(vc)]
with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(detail_idxs))) as ex:
    detail = dict(ex.map(one, [(i, vc[i]) for i in detail_idxs]))
# Also check exact unique etime/cmd count on remaining nodes
QUICK = "import json, re, subprocess\ns=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\nps=re.findall(r'\\|\\s*(\\d+)\\s+\\|\\s*(\\S+)\\s+\\|\\s*(\\d+)\\s*\\|', s)\npids=sorted({int(x[0]) for x in ps})\nprint('BQ'); print(json.dumps({'n':len(pids),'names':sorted({x[1] for x in ps}),'mems':sorted({int(x[2]) for x in ps})[:4]})); print('EQ')\n"
def qone(item):
    ni, h = item
    av = ["python3", "-B", "-"] if ni == 0 else [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
        f"root@{h}", "python3 -B -",
    ]
    r = subprocess.run(av, input=QUICK, capture_output=True, text=True, timeout=15)
    so = (r.stdout or "").replace("\r", "")
    if "BQ\n" in so and "\nEQ" in so:
        return str(ni), json.loads(so.split("BQ\n", 1)[1].split("\nEQ", 1)[0].strip())
    return str(ni), {"rc": r.returncode}
with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(vc))) as ex:
    quick = dict(ex.map(qone, list(enumerate(vc))))

print("BI")
print(json.dumps({"detail": detail, "quick_all": quick}))
print("EI")
'''

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", "python3 -B -"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BI\n" in so and "\nEI" in so:
        sys.stdout.write(so.split("BI\n", 1)[1].split("\nEI", 1)[0].strip() + "\n")
    else:
        err = CTRL_RE.sub("?", r.stderr.decode("utf-8", "replace").replace("\r", ""))[:300]
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": err}) + "\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
