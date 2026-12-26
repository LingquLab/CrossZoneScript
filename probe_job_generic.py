#!/usr/bin/env python3
"""Read-only ModelArts job environment probe (all workers idle/L1/layers/mounts/stack/RDMA)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_PROBE = r'''#!/usr/bin/env python3
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

def _run(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return -1, "", str(exc)[:120]

def _ssh(ip, code, timeout=20):
    av = [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
        f"root@{ip}", "python3 -B -",
    ]
    return subprocess.run(av, input=code, capture_output=True, text=True, timeout=timeout)

w0 = {}
w0["host"] = os.uname().nodename.split(".")[0]
w0["kernel"] = os.uname().release
w0["arch"] = os.uname().machine
w0["id"] = _run(["id"])[1]
w0["has_ssh_key"] = Path("/root/.ssh/id_rsa").is_file()
w0["caps"] = [l.strip() for l in Path("/proc/self/status").read_text().splitlines() if l.startswith(("CapEff:", "CapBnd:", "NoNewPrivs:", "Seccomp:"))]
w0["ulimit_l"] = _run(["bash", "-lc", "ulimit -l"])[1].splitlines()[-1:]

# CANN / Driver / NPU / hrn5 / SFS Turbo
cann_dirs = sorted(p.name for p in Path("/usr/local/Ascend").iterdir() if p.is_dir()) if Path("/usr/local/Ascend").is_dir() else []
w0["ascend_dirs"] = cann_dirs
w0["has_libhrn5"] = Path("/usr/host-lib64/libhrn5.so").is_file()
w0["has_rdma_dev"] = sorted(p.name for p in Path("/dev/infiniband").iterdir()) if Path("/dev/infiniband").is_dir() else []
w0["ib_class"] = sorted(p.name for p in Path("/sys/class/infiniband").iterdir()) if Path("/sys/class/infiniband").is_dir() else []
w0["sfsturbo_mount"] = any("/mnt/sfsturbo" in ln for ln in _run(["mount"])[1].splitlines())
df_sfs = _run(["df", "-h", "/mnt/sfsturbo"])[1].splitlines() if Path("/mnt/sfsturbo").exists() else []
w0["sfsturbo_df"] = df_sfs[-1] if df_sfs else ""
w0["tilexr_ws_exists"] = Path("/mnt/sfsturbo/tilexr").is_dir()

_, smi_t, _ = _run(["npu-smi", "info", "-t", "board", "-i", "0"], timeout=10)
_, smi_full, _ = _run(["npu-smi", "info"], timeout=10)
w0["npu_type_lines"] = [l.strip() for l in smi_full.splitlines() if "Ascend" in l or "950" in l or "910" in l][:4]
w0["driver_lines"] = [l.strip() for l in smi_full.splitlines() if "Version" in l][:2]

# Check python env & stack
py_cands = [
    "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11",
    "/home/ma-user/anaconda3/bin/python3",
    shutil.which("python3") or "python3",
]
py_bin = next((p for p in py_cands if p and (Path(p).is_file() or p == "python3")), "python3")
w0["py_bin"] = py_bin
_, st_out, st_err = _run([
    py_bin, "-B", "-c",
    "import json, importlib.metadata as md; out={}; "
    "\nfor m in ('torch','torch_npu','numpy','transformers'):\n"
    "  try: out[m]=__import__(m).__version__\n"
    "  except Exception as e: out[m]='ERR:'+type(e).__name__\n"
    "try: out['tilexr_ver']=md.version('tilexr-straggler')\n"
    "except Exception: out['tilexr_ver']=None\n"
    "print(json.dumps(out))"
], timeout=25)
w0["stack"] = json.loads(st_out.splitlines()[-1]) if st_out and st_out.splitlines()[-1].startswith("{") else {"raw": st_out[-120:], "err": st_err[-120:]}

# Parse jobstart_hccl.json for superpod topology (redacting server IPs!)
rt_path = Path("/user/config/jobstart_hccl.json")
topo = {"exists": rt_path.is_file()}
if rt_path.is_file():
    rt = json.loads(rt_path.read_bytes())
    rl = rt.get("rank_list", [])
    l1_groups = {}
    layers_set = set()
    for d in rl:
        rid = int(str(d.get("rank_id", -1)))
        ll = d.get("level_list") or []
        l1 = None
        for lv in ll:
            layer = lv.get("net_layer") if lv.get("net_layer") is not None else lv.get("layer")
            layers_set.add(layer)
            if layer == 1:
                l1 = lv.get("net_instance_id") or lv.get("super_pod_id") or lv.get("id") or lv.get("group_id") or lv.get("value")
        l1_key = str(l1) if l1 is not None else "unknown"
        l1_groups.setdefault(l1_key, set()).add(rid // 8)
    topo.update({
        "rank_count": len(rl),
        "node_count": len({int(str(d.get("rank_id", -1))) // 8 for d in rl}),
        "layers": sorted(x for x in layers_set if x is not None),
        "l1_groups": {k: sorted(v) for k, v in sorted(l1_groups.items())},
        "l0_count": len({lv.get("net_instance_id") for d in rl for lv in (d.get("level_list") or []) if (lv.get("net_layer") if lv.get("net_layer") is not None else lv.get("layer")) == 0}),
    })
# Check hrn5 port states/rates on worker-0
ib_states = {}
ib_root = Path("/sys/class/infiniband")
if ib_root.is_dir():
    for dev in sorted(ib_root.iterdir()):
        sp = dev / "ports/1/state"
        rp = dev / "ports/1/rate"
        st = sp.read_text().strip() if sp.is_file() else ""
        rt = rp.read_text().strip() if rp.is_file() else ""
        ib_states[dev.name] = f"{st} | {rt}"
w0["ib_states"] = ib_states
w0["topo"] = topo

# Probe ALL workers in VC_WORKER_HOSTS for idle / busy summary / eth0 presence / tilexr_ver
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
w0["vc_worker_count"] = len(vc)
worker_code = (
    "import importlib.metadata as md, json, os, subprocess\n"
    "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
    "idle = sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
    "busy = [l.strip()[:72] for l in smi.splitlines() if '|' in l and any(k in l for k in ('python','pretrain','urma','dispatch','test_','hccl','keepalive'))]\n"
    "try: ver = md.version('tilexr-straggler')\n"
    "except Exception: ver = None\n"
    "print('BW'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'idle':idle,'busy_n':len(busy),'busy0':busy[0] if busy else '','ver':ver})); print('EW')\n"
)

def probe_w(it):
    idx, h = it
    try:
        if idx == 0:
            r = subprocess.run(["python3", "-B", "-"], input=worker_code, capture_output=True, text=True, timeout=20)
        else:
            r = _ssh(h, worker_code, timeout=20)
        so = (r.stdout or "").replace("\r", "")
        if "BW\n" in so and "EW" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BW\n", 1)[1].split("EW", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    except Exception as exc:
        return str(idx), {"ok": False, "err": type(exc).__name__}

workers = {}
if vc:
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(vc), 16)) as ex:
        workers = dict(ex.map(probe_w, list(enumerate(vc))))
else:
    workers = {"0": probe_w((0, "localhost"))[1]}

out = {
    "w0": w0,
    "workers_total": len(workers),
    "workers_idle8": sum(1 for v in workers.values() if v.get("ok") and v.get("idle") == 8),
    "workers": workers,
}
print("BPR")
print(json.dumps(out))
print("EPR")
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
        entry_host = args["entry_host"]
        entry_port = int(args["entry_port"])
        opts = [
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(entry_port),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        other_status = {}
        for p in args.get("check_ports", []):
            try:
                with socket.create_connection((entry_host, int(p)), timeout=2.5):
                    other_status[str(p)] = "tcp_open"
            except Exception as exc:
                other_status[str(p)] = type(exc).__name__

        r = subprocess.run(
            [ssh_bin, *opts, f"root@{entry_host}", "python3 -B -"],
            input=REMOTE_PROBE.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BPR\n" in so and "EPR" in so:
            data = json.loads(so.split("BPR\n", 1)[1].split("EPR", 1)[0].strip())
            data["other_ports"] = other_status
            sys.stdout.write(json.dumps(data, ensure_ascii=True) + "\n")
        else:
            sys.stdout.write(json.dumps({
                "rc": r.returncode,
                "other_ports": other_status,
                "err": _clean(r.stderr.decode("utf-8", "replace"), 300),
                "tail": _clean(so[-300:], 300),
            }) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 240)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
