#!/usr/bin/env python3
"""Generic read-only 16-worker / 128P ModelArts job topology, storage, and idle-readiness probe."""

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

REMOTE_PROBE = r'''import concurrent.futures, glob, json, os, re, shutil, subprocess, sys
from pathlib import Path

def sh(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").replace("\r", ""), (p.stderr or "").replace("\r", "")
    except Exception as exc:
        return -1, "", str(exc)

out = {
    "w0_host": os.uname().nodename,
    "kernel": os.uname().release,
    "arch": os.uname().machine,
    "id": sh(["id"])[1].strip(),
    "has_ssh_key": os.path.isfile("/root/.ssh/id_rsa"),
    "ssh_cfg_hosts": [],
}

# Capabilities & ulimit
try:
    st = Path("/proc/self/status").read_text(encoding="utf-8", errors="replace").splitlines()
    out["caps"] = [ln for ln in st if ln.startswith(("CapEff:", "CapBnd:", "NoNewPrivs:", "Seccomp:"))]
except Exception:
    pass
out["ulimit_l"] = sh(["bash", "-c", "ulimit -Hl; ulimit -Sl"])[1].strip().splitlines()

# SSH config & env worker hints
sc = Path("/root/.ssh/config")
if sc.is_file():
    out["ssh_cfg_hosts"] = [ln.strip() for ln in sc.read_text(errors="replace").splitlines() if ln.strip().startswith(("Host ", "HostName ", "Port "))][:40]
out["env_worker_keys"] = {
    k: v[:180] for k, v in sorted(os.environ.items())
    if k in ("VC_WORKER_HOSTS", "VC_WORKER_NUM", "MA_NUM_HOSTS", "MA_CURRENT_HOST_IP", "MA_CURRENT_IP", "MA_JOB_DIR", "MA_JOB_START_TIME", "RANK_TABLE_FILE")
}

# NFS / SFS Turbo mounts & existing tilexr paths
_, df_out, _ = sh(["df", "-Th"], timeout=10)
nfs_mounts = []
for ln in df_out.splitlines():
    if any(k in ln for k in ("nfs", "sfsturbo", "efs")):
        nfs_mounts.append(ln.strip()[:180])
out["nfs_mounts"] = nfs_mounts
out["sfsturbo_root"] = sorted(os.listdir("/mnt/sfsturbo"))[:16] if os.path.isdir("/mnt/sfsturbo") else []
out["tilexr_ls"] = sorted(os.listdir("/mnt/sfsturbo/tilexr"))[:12] if os.path.isdir("/mnt/sfsturbo/tilexr") else []
out["tilexr_ws_ls"] = sorted(os.listdir("/mnt/sfsturbo/tilexr/workspaces"))[:12] if os.path.isdir("/mnt/sfsturbo/tilexr/workspaces") else []

# Software stack
out["cann_dirs"] = sorted(os.path.basename(p) for p in glob.glob("/usr/local/Ascend/cann*"))[:8]
dvi = Path("/usr/local/Ascend/driver/version.info")
out["drv_ver"] = dvi.read_text(errors="replace").strip().splitlines()[:2] if dvi.is_file() else []
out["verbs_h"] = os.path.isfile("/usr/include/infiniband/verbs.h")
out["ibv_drivers_files"] = {fp: Path(fp).read_text(errors="replace").strip()[:100] for fp in sorted(glob.glob("/etc/libibverbs.d/*.driver"))[:6]}
out["host_lib64"] = {d: sorted(os.path.basename(p) for p in glob.glob(f"{d}/libhrn5*"))[:4] for d in ("/host-lib64", "/usr/host-lib64", "/usr/local/Ascend/driver/lib64") if os.path.isdir(d)}
out["ib_perms"] = sh(["ls", "-ld", "/dev/infiniband/uverbs0", "/dev/infiniband/rdma_cm"])[1].strip().splitlines()[:4]
sys_ib = sorted(os.path.basename(p) for p in glob.glob("/sys/class/infiniband/*"))
out["sys_ib_count"] = len(sys_ib)
if sys_ib:
    d0 = Path(f"/sys/class/infiniband/{sys_ib[0]}")
    out["ib0"] = {rel: (d0 / rel).read_text().strip() for rel in ("ports/1/state", "ports/1/link_layer", "ports/1/rate", "node_guid") if (d0 / rel).is_file()}
_, brd, _ = sh(["npu-smi", "info", "-t", "board", "-i", "0"], timeout=10)
out["board0"] = [ln.strip() for ln in brd.splitlines() if any(k in ln for k in ("Chip Name", "Chip Version", "Board ID", "Main Board", "Product Name"))][:8]
_, ip_o, _ = sh(["ip", "-4", "-o", "addr", "show"], timeout=8)
out["w0_ifaces"] = [{"if": p[1], "cidr": p[3]} for ln in ip_o.splitlines() for p in [ln.split()] if len(p) >= 4 and p[1] != "lo"][:12]

py_cand = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11"
if not os.path.isfile(py_cand):
    cands = sorted(glob.glob("/home/ma-user/anaconda3/envs/PyTorch*/bin/python3*"))
    py_cand = cands[0] if cands else sys.executable
_, py_o, _ = sh([py_cand, "-B", "-c", "import importlib.metadata as m, json; print(json.dumps({p: (m.version(p) if p in {d.metadata['Name'].lower() for d in m.distributions() if d.metadata['Name']} else None) for p in ('torch','torch-npu','tilexr-straggler')}))"], timeout=15)
out["py_info"] = {"py": py_cand, "pkgs": py_o.strip()[:160], "conda_envs": sorted(os.path.basename(p) for p in glob.glob("/home/ma-user/anaconda3/envs/*"))[:8]}

# Parse /user/config/jobstart_hccl.json (the single source of truth for 128P superpod layers!)
rt_path = Path("/user/config/jobstart_hccl.json")
worker_ips = []
out["rt_exists"] = rt_path.is_file()
if rt_path.is_file():
    rt = json.loads(rt_path.read_bytes())
    rlist = rt.get("rank_list", [])
    layers = sorted({int(lv["net_layer"]) for d in rlist for lv in d.get("level_list", [])})
    layer_summary = {}
    for ly in layers:
        vals = {}
        ntypes = set()
        for d in rlist:
            rid = int(d["rank_id"])
            for lv in d.get("level_list", []):
                if int(lv["net_layer"]) == ly:
                    nid = str(lv.get("net_instance_id"))
                    ntypes.add(str(lv.get("net_type")))
                    vals.setdefault(nid, []).append(rid)
        layer_summary[str(ly)] = {
            "net_types": sorted(ntypes),
            "group_count": len(vals),
            "groups": [
                {"id": k[:24], "n_ranks": len(v), "min_r": min(v), "max_r": max(v)}
                for k, v in sorted(vals.items(), key=lambda kv: min(kv[1]))
            ][:16],
        }
    # Discover unique node IPs (from server_id / host_ip / rank_addr_list on eth0/non-4.30)
    node_map = {}
    for d in rlist:
        rid = int(d["rank_id"])
        nidx = rid // 8
        if nidx not in node_map:
            sip = str(d.get("server_id") or d.get("host_ip") or "")
            l0_id = ""
            l1_id = ""
            for lv in d.get("level_list", []):
                if int(lv.get("net_layer")) == 0:
                    l0_id = str(lv.get("net_instance_id"))
                elif int(lv.get("net_layer")) == 1:
                    l1_id = str(lv.get("net_instance_id"))
            node_map[nidx] = {"idx": nidx, "ip": sip, "l0": l0_id[:20], "l1": l1_id[:20]}
    worker_ips = [node_map[i] for i in sorted(node_map)]
    out["ranktable"] = {
        "version": rt.get("version"),
        "rank_count": rt.get("rank_count"),
        "status": rt.get("status"),
        "layers": layers,
        "layer_summary": layer_summary,
        "nodes_count": len(worker_ips),
        "sample_nodes": worker_ips[:2] + worker_ips[len(worker_ips)//2:len(worker_ips)//2+2] if len(worker_ips) > 4 else worker_ips,
    }

# Fallback worker IP discovery from /root/.ssh/config or VC_WORKER_HOSTS when server_id is missing/non-IP
ip_ok = sum(1 for w in worker_ips if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", w.get("ip", "")))
if ip_ok < len(worker_ips) or not worker_ips:
    alt_ips = []
    if sc.is_file():
        for ln in sc.read_text(errors="replace").splitlines():
            m = re.match(r"\s*HostName\s+(\d+\.\d+\.\d+\.\d+)", ln)
            if m:
                alt_ips.append(m.group(1))
    if not alt_ips and os.environ.get("VC_WORKER_HOSTS"):
        for h in os.environ["VC_WORKER_HOSTS"].split(","):
            h = h.strip()
            if h:
                alt_ips.append(h)
    if alt_ips:
        if not worker_ips:
            worker_ips = [{"idx": i, "ip": ip, "l0": "", "l1": ""} for i, ip in enumerate(alt_ips)]
        else:
            for i, w in enumerate(worker_ips):
                if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", w.get("ip", "")) and i < len(alt_ips):
                    w["ip"] = alt_ips[i]

# Parallel read-only idle/health check across all discovered workers
w_probe_code = (
    "import glob, json, os, re, subprocess\n"
    "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
    "idle = sum(1 for ln in smi.splitlines() if 'No running processes found in NPU' in ln)\n"
    "busy = []\n"
    "for ln in smi.splitlines():\n"
    "  s = ln.strip()\n"
    "  if s.startswith('|') and not any(k in s for k in ('No running','Process id','NPU ','Chip','Health','====','----','Version')):\n"
    "    if re.search(r'\\|\\s*\\d+\\s+\\|\\s*\\d+\\s+\\|', s):\n"
    "      busy.append(s[:100])\n"
    "ib_act = sum(1 for p in glob.glob('/sys/class/infiniband/*/ports/1/state') if 'ACTIVE' in open(p).read())\n"
    "eth0 = ''\n"
    "for ln in subprocess.run(['ip','-4','-o','addr','show','eth0'], capture_output=True, text=True, timeout=5).stdout.splitlines():\n"
    "  ps = ln.split()\n"
    "  if len(ps) >= 4: eth0 = ps[3].split('/')[0]\n"
    "ens0 = ''\n"
    "for ln in subprocess.run(['ip','-4','-o','addr','show'], capture_output=True, text=True, timeout=5).stdout.splitlines():\n"
    "  ps = ln.split()\n"
    "  if len(ps) >= 4 and (ps[1].startswith('ens') or ps[1].startswith('enp')):\n"
    "    ens0 = ps[3].split('/')[0]; break\n"
    "print('BW'); print(json.dumps({'host': os.uname().nodename.split('-')[-1], 'eth0': eth0, 'ens0': ens0, 'idle': idle, 'busy_n': len(busy), 'busy0': busy[0] if busy else '', 'ib_act': ib_act})); print('EW')\n"
)

def chk_w(item):
    idx = item["idx"]
    ip = item["ip"]
    if idx == 0:
        av = ["python3", "-B", "-"]
    else:
        av = [
            "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
            f"root@{ip}", "python3 -B -",
        ]
    try:
        p = subprocess.run(av, input=w_probe_code, capture_output=True, text=True, timeout=20)
        so = (p.stdout or "").replace("\r", "")
        if "BW\n" in so and "EW" in so:
            d = json.loads(so.split("BW\n", 1)[1].split("EW", 1)[0].strip())
            return str(idx), {"ok": True, "l1": item.get("l1", ""), **d}
        return str(idx), {"ok": False, "ip": ip, "rc": p.returncode, "err": (p.stderr or "")[-140:]}
    except Exception as exc:
        return str(idx), {"ok": False, "ip": ip, "err": str(exc)[:140]}

workers = {}
if worker_ips:
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(worker_ips))) as ex:
        for k, v in ex.map(chk_w, worker_ips):
            workers[k] = v

out["workers"] = workers
ok_w = [v for v in workers.values() if v.get("ok")]
out["summary"] = {
    "workers_discovered": len(worker_ips),
    "workers_ssh_ok": len(ok_w),
    "workers_8_idle": sum(1 for v in ok_w if v.get("idle") == 8),
    "total_idle_npus": sum(int(v.get("idle", 0)) for v in ok_w),
    "workers_ib8_active": sum(1 for v in ok_w if v.get("ib_act") == 8),
}

# Cross-L1 ping/tracepath from worker-0 to first node of a different L1 group (if present)
l1_0 = worker_ips[0]["l1"] if worker_ips else ""
peer_other = next((workers[str(w["idx"])] for w in worker_ips if w["l1"] != l1_0 and workers.get(str(w["idx"]), {}).get("ok")), None)
if peer_other:
    xp = {}
    for lbl in ("eth0", "ens0"):
        tip = peer_other.get(lbl)
        if not tip:
            continue
        rc_p, o_p, _ = sh(["ping", "-c", "1", "-W", "2", tip], timeout=5)
        rtt = o_p.split("time=", 1)[1].split()[0] if "time=" in o_p else ""
        xp[lbl] = {"to": tip, "ping_rc": rc_p, "rtt_ms": rtt}
    out["cross_l1_probe"] = {"peer_host": peer_other.get("host"), "peer_l1": peer_other.get("l1"), **xp}

print("B128")
print(json.dumps(out))
print("E128")
'''


def _clean(text: object, limit: int = 600) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        cmd = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"{args.get('entry_user', 'root')}@{args['entry_host']}", "python3 -B -",
        ]
        r = subprocess.run(cmd, input=REMOTE_PROBE.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN)
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "B128\n" in so and "E128" in so:
            sys.stdout.write(so.split("B128\n", 1)[1].split("E128", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 400), "tail": _clean(so[-400:], 400)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
