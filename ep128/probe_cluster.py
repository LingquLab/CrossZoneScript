#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "31837"
ENTRY_USER = "root"
JOB_ID = "438bc214-cfc9-4924-9c12-4203719058b2"
WIN_USER = "d00943142"
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean(text: str) -> str:
    return CTRL_RE.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def find_key() -> str:
    ssh_dir = Path.home() / ".ssh"
    if not ssh_dir.is_dir():
        raise RuntimeError("missing ~/.ssh directory")
    for p in sorted(ssh_dir.iterdir()):
        if not p.is_file() or p.name.endswith(".pub"):
            continue
        if "public_huabei3_fp8" in p.name.lower():
            return str(p)
    raise RuntimeError("private key matching public_huabei3_fp8 not found in ~/.ssh")


def run_ssh(argv, timeout=60):
    p = subprocess.run(argv, capture_output=True, timeout=timeout)
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    err = clean(p.stderr.decode("utf-8", errors="replace"))
    return p.returncode, out, err


def ssh_entry(key: str, cmd: str, timeout: int = 60):
    argv = [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-i", key, "-p", ENTRY_PORT, f"{ENTRY_USER}@{ENTRY_HOST}",
        f"bash -lc {json.dumps(cmd)}",
    ]
    return run_ssh(argv, timeout=timeout)


def ssh_worker(key: str, target_host: str, port: str, cmd: str, timeout: int = 45):
    proxy = (
        f'ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-i "{key}" -p {ENTRY_PORT} -W %h:%p {ENTRY_USER}@{ENTRY_HOST}'
    )
    argv = [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", f"ProxyCommand={proxy}", "-i", key, "-p", str(port),
        f"{ENTRY_USER}@{target_host}", f"bash -lc {json.dumps(cmd)}",
    ]
    return run_ssh(argv, timeout=timeout)


def probe_entry(key: str):
    script = r"""
echo "___PROBE_BEGIN___"
python3 - <<'PY'
import glob, json, os, shutil, subprocess

def cmd_out(c):
    p = subprocess.run(c, shell=True, capture_output=True, text=True)
    return p.stdout.strip()

ssh_cfg = []
cfg_path = "/root/.ssh/config"
if os.path.isfile(cfg_path):
    cur = {}
    for raw in open(cfg_path, errors="replace"):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        k, v = parts[0].lower(), parts[1].strip()
        if k == "host":
            if cur:
                ssh_cfg.append(cur)
            cur = {"host": v}
        elif k in ("hostname", "port", "user"):
            cur[k] = v
    if cur:
        ssh_cfg.append(cur)

ws_repos_dir = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos"
repos = sorted(os.listdir(ws_repos_dir)) if os.path.isdir(ws_repos_dir) else []
cann_dirs = sorted(glob.glob("/usr/local/Ascend/ascend-toolkit/*"))
mpi_bins = [shutil.which(x) for x in ("mpirun", "cmake", "ninja", "git", "python3")]
mpirun_extra = sorted(glob.glob("/usr/**/mpirun", recursive=False) + glob.glob("/opt/**/mpirun", recursive=True)[:5])

data = {
    "hostname": cmd_out("hostname"),
    "ips": cmd_out("hostname -I").split(),
    "ma_job_name": os.environ.get("MA_JOB_NAME", ""),
    "ma_job_start_time": os.environ.get("MA_JOB_START_TIME", ""),
    "ma_num_hosts": os.environ.get("MA_NUM_HOSTS", ""),
    "vc_worker_num": os.environ.get("VC_WORKER_NUM", ""),
    "vc_worker_hosts": os.environ.get("VC_WORKER_HOSTS", ""),
    "ascend_home_path": os.environ.get("ASCEND_HOME_PATH", ""),
    "cann_dirs": cann_dirs[:10],
    "tools": dict(zip(("mpirun", "cmake", "ninja", "git", "python3"), mpi_bins)),
    "mpirun_extra": mpirun_extra[:5],
    "sfs_df": cmd_out("df -Th /mnt/sfsturbo 2>&1 | tail -n 1"),
    "sfs_writable": os.access("/mnt/sfsturbo", os.W_OK),
    "existing_repos": repos[:20],
    "ssh_config_entries": ssh_cfg[:20],
    "gh_reachable": subprocess.run("git ls-remote https://github.com/LingquLab/TileXR.git HEAD", shell=True, capture_output=True, timeout=10).returncode == 0 if shutil.which("git") else False,
}
print(json.dumps(data))
PY
echo "___PROBE_END___"
"""
    rc, out, err = ssh_entry(key, script, timeout=60)
    if rc != 0:
        raise RuntimeError(f"entry ssh failed rc={rc} err={err[:300]}")
    m = re.search(r"___PROBE_BEGIN___\s*(\{.*?\})\s*___PROBE_END___", out, re.S)
    if not m:
        raise RuntimeError(f"failed to parse entry probe output: {out[-300:]}")
    return json.loads(m.group(1))


def probe_one_worker(key: str, idx: int, host: str, port: str):
    cmd = r"""
echo "___W_BEGIN___"
python3 - <<'PY'
import glob, json, os, re, subprocess

hn = subprocess.run(["hostname"], capture_output=True, text=True).stdout.strip()
ips = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.strip().split()
davinci = sorted(p for p in glob.glob("/dev/davinci*") if re.fullmatch(r"/dev/davinci\d+", p))
sfs = os.path.ismount("/mnt/sfsturbo") or os.path.isdir("/mnt/sfsturbo/tilexr")
idle, busy, procs = [], [], set()
indeterminate = []
for d in range(8):
    p = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(d)], capture_output=True, text=True, timeout=10)
    if p.returncode != 0 or not re.search(rf"NPU ID\s*:\s*{d}\b", p.stdout):
        indeterminate.append(d)
        continue
    found = re.findall(r"Process id\s*:\s*(\d+)\s+Process name\s*:\s*(\S+)", p.stdout)
    if found:
        busy.append(d)
        for _, name in found:
            procs.add(name)
    elif re.search(r"Process id\s*:", p.stdout):
        busy.append(d)
        procs.add("unknown")
    else:
        idle.append(d)
print(json.dumps({
    "hostname": hn,
    "ip": ips[0] if ips else "",
    "davinci": len(davinci),
    "sfs": sfs,
    "idle": len(idle),
    "busy": busy,
    "indeterminate": indeterminate,
    "procs": sorted(procs),
}))
PY
echo "___W_END___"
"""
    rc, out, err = ssh_worker(key, host, port, cmd, timeout=45)
    if rc != 0:
        return {"idx": idx, "host": host, "port": port, "ok": False, "rc": rc, "err": err[:160]}
    m = re.search(r"___W_BEGIN___\s*(\{.*?\})\s*___W_END___", out, re.S)
    if not m:
        return {"idx": idx, "host": host, "port": port, "ok": False, "rc": rc, "err": "parse_error"}
    info = json.loads(m.group(1))
    info.update(idx=idx, host=host, port=port, ok=True)
    return info


def main():
    key = find_key()
    entry = probe_entry(key)
    vc_hosts = [h.strip() for h in entry.get("vc_worker_hosts", "").split(",") if h.strip()]
    targets = []
    # Prefer /root/.ssh/config ma-w* if present, else VC_WORKER_HOSTS on port 2222
    cfg_map = {}
    for item in entry.get("ssh_config_entries", []):
        h = item.get("host", "")
        m = re.fullmatch(r"ma-w(\d+)", h)
        if m and item.get("hostname"):
            cfg_map[int(m.group(1))] = (item["hostname"], item.get("port", "2222"))
    if len(cfg_map) >= 16:
        for i in range(16):
            targets.append((i, cfg_map[i][0], cfg_map[i][1]))
    elif vc_hosts:
        for i, h in enumerate(vc_hosts):
            targets.append((i, h, "2222"))
    else:
        svc = f"ma-job-{JOB_ID}"
        for i in range(16):
            targets.append((i, f"{svc}-worker-{i}.{svc}", "2222"))

    with ThreadPoolExecutor(max_workers=16) as pool:
        workers = list(pool.map(lambda t: probe_one_worker(key, *t), targets))

    total_idle = sum(w.get("idle", 0) for w in workers if w.get("ok"))
    total_busy = sum(len(w.get("busy", [])) for w in workers if w.get("ok"))
    all_procs = sorted({p for w in workers if w.get("ok") for p in w.get("procs", [])})
    ok_count = sum(1 for w in workers if w.get("ok"))

    summary = {
        "entry": {
            "hostname": entry["hostname"],
            "ips": entry["ips"][:2],
            "ma_job_name": entry["ma_job_name"],
            "ma_job_start_time": entry["ma_job_start_time"],
            "vc_worker_num": entry["vc_worker_num"],
            "ascend_home_path": entry["ascend_home_path"],
            "cann_dirs": entry["cann_dirs"],
            "tools": entry["tools"],
            "mpirun_extra": entry["mpirun_extra"],
            "sfs_df": entry["sfs_df"],
            "sfs_writable": entry["sfs_writable"],
            "existing_repos": entry["existing_repos"],
            "gh_reachable": entry["gh_reachable"],
            "ssh_config_count": len(entry["ssh_config_entries"]),
        },
        "cluster": {
            "workers_probed": len(workers),
            "workers_ok": ok_count,
            "total_idle_npus": total_idle,
            "total_busy_npus": total_busy,
            "busy_procs": all_procs,
            "safe_to_run": (ok_count == 16 and total_idle == 128 and total_busy == 0),
        },
        "workers": [
            {
                "idx": w["idx"],
                "host": w["host"],
                "port": w["port"],
                "ip": w.get("ip", ""),
                "ok": w.get("ok", False),
                "davinci": w.get("davinci", 0),
                "sfs": w.get("sfs", False),
                "idle": w.get("idle", 0),
                "busy": w.get("busy", []),
                "err": w.get("err", ""),
            }
            for w in workers
        ],
    }
    print(json.dumps(summary, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=True))
        sys.exit(1)
