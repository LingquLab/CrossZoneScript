#!/usr/bin/env python3
"""Find matching SSH key path by filename (never reads content) and run read-only ModelArts job probe."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_PROBE = r'''import concurrent.futures, glob, json, os, re, shutil, subprocess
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
}
try:
    st = Path("/proc/self/status").read_text(encoding="utf-8", errors="replace").splitlines()
    out["caps"] = [ln for ln in st if ln.startswith(("CapEff:", "CapBnd:", "NoNewPrivs:", "Seccomp:"))]
except Exception:
    pass
out["ulimit_l"] = sh(["bash", "-c", "ulimit -Hl; ulimit -Sl"])[1].strip().splitlines()[-2:]
out["env_worker_keys"] = {
    k: v[:180] for k, v in sorted(os.environ.items())
    if k in ("VC_WORKER_HOSTS", "VC_WORKER_NUM", "MA_NUM_HOSTS", "MA_CURRENT_HOST_IP", "MA_CURRENT_IP", "MA_JOB_DIR", "MA_JOB_START_TIME", "RANK_TABLE_FILE")
}
_, df_out, _ = sh(["df", "-Th"], timeout=10)
out["nfs_mounts"] = [ln.strip()[:180] for ln in df_out.splitlines() if any(k in ln for k in ("nfs", "sfsturbo", "efs"))]
out["tilexr_ls"] = sorted(os.listdir("/mnt/sfsturbo/tilexr"))[:12] if os.path.isdir("/mnt/sfsturbo/tilexr") else []
out["cann_dirs"] = sorted(os.path.basename(p) for p in glob.glob("/usr/local/Ascend/cann*"))[:8]
dvi = Path("/usr/local/Ascend/driver/version.info")
out["drv_ver"] = dvi.read_text(errors="replace").strip().splitlines()[:2] if dvi.is_file() else []
out["verbs_h"] = os.path.isfile("/usr/include/infiniband/verbs.h")
out["host_lib64"] = {d: sorted(os.path.basename(p) for p in glob.glob(f"{d}/libhrn5*"))[:4] for d in ("/usr/host-lib64", "/host-lib64", "/usr/local/Ascend/driver/lib64") if os.path.isdir(d)}
out["ib_perms"] = sh(["ls", "-ld", "/dev/infiniband/uverbs0", "/dev/infiniband/rdma_cm"])[1].strip().splitlines()[:4]
sys_ib = sorted(os.path.basename(p) for p in glob.glob("/sys/class/infiniband/*"))
out["sys_ib_count"] = len(sys_ib)
if sys_ib:
    d0 = Path(f"/sys/class/infiniband/{sys_ib[0]}")
    out["ib0"] = {rel: (d0 / rel).read_text().strip() for rel in ("ports/1/state", "ports/1/link_layer", "ports/1/rate") if (d0 / rel).is_file()}
_, brd, _ = sh(["npu-smi", "info", "-t", "board", "-i", "0"], timeout=10)
out["board0"] = [ln.strip() for ln in brd.splitlines() if any(k in ln for k in ("Product Name", "Chip Name", "Chip Version", "Board ID", "Main Board"))][:8]

# Python / conda stack
envs = sorted(os.path.basename(p) for p in glob.glob("/home/ma-user/anaconda3/envs/*"))[:10]
py_hits = {}
for cand in ("/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11", "python3"):
    if cand != "python3" and not os.path.isfile(cand):
        continue
    rc, o, _ = sh([cand, "-B", "-c", "import importlib.metadata as m, json\nd={}\nfor p in ('torch','torch-npu','tilexr-straggler','transformers','numpy'):\n  try: d[p]=m.version(p)\n  except Exception: d[p]=None\nprint(json.dumps(d))"], timeout=15)
    if rc == 0 and o.strip():
        py_hits[cand] = o.strip().splitlines()[-1]
out["conda_envs"] = envs
out["py_pkgs"] = py_hits

# Ranktable summary
rt_p = Path("/user/config/jobstart_hccl.json")
out["rt_exists"] = rt_p.is_file()
worker_ips = []
if rt_p.is_file():
    rt = json.loads(rt_p.read_bytes())
    rl = rt.get("rank_list", [])
    by_rank = {int(str(d["rank_id"])): d for d in rl}
    layers = sorted({int(lv.get("net_layer")) for d in rl for lv in d.get("level_list", [])})
    l1_groups = {}
    for d in rl:
        rid = int(str(d["rank_id"]))
        l1 = next((str(lv.get("net_instance_id"))[:12] for lv in d.get("level_list", []) if int(lv.get("net_layer")) == 1), "")
        l1_groups.setdefault(l1, []).append(rid)
    out["ranktable"] = {
        "version": rt.get("version"), "rank_count": len(rl), "status": rt.get("status"),
        "layers": layers,
        "l1_groups": {k: {"n_ranks": len(v), "min_r": min(v), "max_r": max(v)} for k, v in sorted(l1_groups.items())},
    }
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    for ni, h in enumerate(vc):
        d0 = by_rank.get(ni * 8, {})
        l1 = next((str(lv.get("net_instance_id"))[:12] for lv in d0.get("level_list", []) if int(lv.get("net_layer")) == 1), "")
        worker_ips.append({"idx": ni, "ip": h, "l1": l1})
else:
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    for ni, h in enumerate(vc):
        worker_ips.append({"idx": ni, "ip": h, "l1": ""})

w_code = (
    "import glob, json, os, re, subprocess\n"
    "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
    "idle = sum(1 for ln in smi.splitlines() if 'No running processes found in NPU' in ln)\n"
    "busy = [ln.strip()[:80] for ln in smi.splitlines() if ln.strip().startswith('|') and re.search(r'\\|\\s*\\d+\\s+\\|\\s*\\d+\\s+\\|', ln) and 'No running' not in ln and 'Process id' not in ln]\n"
    "ib_act = sum(1 for p in glob.glob('/sys/class/infiniband/*/ports/1/state') if 'ACTIVE' in open(p).read())\n"
    "print('BW'); print(json.dumps({'idle': idle, 'busy_n': len(busy), 'busy0': busy[0] if busy else '', 'ib_act': ib_act})); print('EW')\n"
)

def chk_w(item):
    idx, ip = item["idx"], item["ip"]
    av = ["python3", "-B", "-"] if idx == 0 else [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
        f"root@{ip}", "python3 -B -",
    ]
    try:
        p = subprocess.run(av, input=w_code, capture_output=True, text=True, timeout=20)
        so = (p.stdout or "").replace("\r", "")
        if "BW\n" in so and "EW" in so:
            return str(idx), {"ok": True, "l1": item["l1"], **json.loads(so.split("BW\n", 1)[1].split("EW", 1)[0].strip())}
        return str(idx), {"ok": False, "l1": item["l1"], "rc": p.returncode}
    except Exception as exc:
        return str(idx), {"ok": False, "l1": item["l1"], "err": str(exc)[:80]}

if not worker_ips:
    rc, so, _ = sh(["python3", "-B", "-c", w_code.replace("print('BW');", "")], timeout=15)
    worker_ips = []
    out["workers"] = {"0": {"ok": True, "l1": "", "single": True, "raw": so.strip()[-200:]}}
else:
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(worker_ips))) as ex:
        out["workers"] = dict(ex.map(chk_w, worker_ips))
ok_w = [v for v in out["workers"].values() if v.get("ok") and "idle" in v]
out["summary"] = {
    "workers_discovered": len(worker_ips),
    "workers_ssh_ok": len(ok_w),
    "workers_8_idle": sum(1 for v in ok_w if v.get("idle") == 8),
    "total_idle_npus": sum(int(v.get("idle", 0)) for v in ok_w),
    "workers_ib8_active": sum(1 for v in ok_w if v.get("ib_act") == 8),
}
print("BPJ")
print(json.dumps(out))
print("EPJ")
'''


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        key_pat = args["key_pattern"].lower()
        found_keys = []
        for d in args.get("search_dirs", []):
            dp = Path(d)
            if not dp.is_dir():
                continue
            for p in dp.iterdir():
                if p.is_file() and not p.name.lower().endswith(".pub"):
                    if key_pat in p.name.lower():
                        found_keys.append(str(p))
            ssh_sub = dp / ".ssh"
            if ssh_sub.is_dir():
                for p in ssh_sub.iterdir():
                    if p.is_file() and not p.name.lower().endswith(".pub"):
                        if key_pat in p.name.lower():
                            found_keys.append(str(p))
        if not found_keys:
            ext = "." + "pem"
            pems = []
            for d in args.get("search_dirs", []):
                dp = Path(d)
                for sub in (dp, dp / ".ssh"):
                    if sub.is_dir():
                        pems.extend(p.name for p in sub.iterdir() if p.is_file() and p.suffix.lower() == ext)
            sys.stdout.write(json.dumps({"aborted": "key_not_found", "pattern": args["key_pattern"], "available_key_names": sorted(set(pems))[:20]}, ensure_ascii=True) + "\n")
            return 0

        key_path = found_keys[0]
        host = args["entry_host"]
        port = int(args["entry_port"])
        user = args.get("entry_user", "root")
        try:
            with socket.create_connection((host, port), timeout=5.0):
                pass
        except Exception as exc:
            sys.stdout.write(json.dumps({"aborted": "tcp_unreachable", "key_found": Path(key_path).name, "err": type(exc).__name__}, ensure_ascii=True) + "\n")
            return 0

        cmd = [
            ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(port),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=12",
            "-o", "LogLevel=ERROR", f"{user}@{host}", "python3 -B -",
        ]
        r = subprocess.run(cmd, input=REMOTE_PROBE.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN)
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BPJ\n" in so and "EPJ" in so:
            data = json.loads(so.split("BPJ\n", 1)[1].split("EPJ", 1)[0].strip())
            data["key_matched_path"] = key_path
            sys.stdout.write(json.dumps(data, ensure_ascii=True) + "\n")
        else:
            sys.stdout.write(json.dumps({"key_matched_path": key_path, "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 240)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
