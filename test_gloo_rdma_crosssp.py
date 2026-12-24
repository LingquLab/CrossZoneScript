#!/usr/bin/env python3
"""Generic silent-SSH test: 2P cross-host Gloo + TileXR v0.2.6 rdma_ndr (zero low-level env) + Cap/plog check."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import threading
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

GLOO_TXR_PY = """import json, os, sys, time
from pathlib import Path
import torch, torch.distributed as dist, torch_npu
from tilexr_straggler import training_session

rank = int(sys.argv[1])
master = sys.argv[2]
port = sys.argv[3]
cap_dir = sys.argv[4]
rt_file = sys.argv[5]
os.environ["MASTER_ADDR"] = master
os.environ["MASTER_PORT"] = port
os.environ["RANK"] = str(rank)
os.environ["WORLD_SIZE"] = "2"
os.environ["LOCAL_RANK"] = "0"
os.environ["GLOO_SOCKET_IFNAME"] = "eth0"
os.environ["RANK_TABLE_FILE"] = rt_file
torch_npu.npu.set_device(0)
dist.init_process_group(backend="gloo", rank=rank, world_size=2)
with training_session(capture_dir=cap_dir, step_every=1) as gate:
    for s in range(1, 4):
        gate.on_step_begin(s)
        time.sleep(0.02)
dist.destroy_process_group()
cj = Path(cap_dir) / f"rank{rank}" / "clock.json"
info = json.loads(cj.read_text(encoding="utf-8")) if cj.is_file() else {}
print("BTX")
print(json.dumps({"rank": rank, "clock": info}))
print("ETX")
"""

CAP_CHECK_PY = """import json, os
from pathlib import Path
status = Path("/proc/self/status").read_text(encoding="utf-8", errors="replace")
keep = [l for l in status.splitlines() if any(k in l for k in ("Uid:", "Gid:", "Cap", "NoNewPrivs", "Seccomp"))]
# Also read last 2P worker plog ERROR lines if present
pe = []
for base in ("/tmp/tilexr/txr_2p_a_w", "/tmp/tilexr/txr_2p_b_w"):
    bp = Path(base)
    if bp.is_dir():
        for fp in sorted(bp.rglob("*.log")):
            for l in fp.read_text(encoding="utf-8", errors="replace").splitlines():
                if "ERROR" in l or "RsDrv" in l or "RaCq" in l:
                    pe.append(f"{bp.name}/{fp.name}: {l[:180]}")
            if len(pe) >= 10: break
print("BCP")
print(json.dumps({"host": os.uname().nodename, "status": keep, "plog_err": pe[:10]}))
print("ECP")
"""


def _clean(text: object, limit: int = 800) -> str:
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
        opts = [
            "-F", "none", "-T", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        c_ssh = [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}"]
        p_ssh = [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}"]
        w_ip = args["worker_ip"]
        wport = int(args.get("wport", 2222))
        w_hop = f"ssh -F none -T -i /root/.ssh/id_rsa -p {wport} -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o BatchMode=yes -o ConnectTimeout=10 -o LogLevel=ERROR root@{w_ip}"
        res = {}

        # 1. Caps & worker-12 plog_err from previous 2P HCCL test
        rc_cap = subprocess.run(c_ssh + [f"{w_hop} 'python3 -B -'"], input=CAP_CHECK_PY.encode("utf-8"), capture_output=True, timeout=25, creationflags=NO_WIN)
        rp_cap = subprocess.run(p_ssh + ["python3 -B -"], input=CAP_CHECK_PY.encode("utf-8"), capture_output=True, timeout=25, creationflags=NO_WIN)
        for kn, pr in (("cap_worker", rc_cap), ("cap_peer", rp_cap)):
            so = pr.stdout.decode("utf-8", "replace").replace("\r", "")
            res[kn] = json.loads(so.split("BCP\n", 1)[1].split("ECP", 1)[0].strip()) if "BCP\n" in so and "ECP" in so else {"rc": pr.returncode}

        # 2. Check idle + build 2P V1 2-SP ranktable
        p_eth0 = args["peer_eth0"]
        tbl = {
            "version": "1.0", "server_count": "2", "rank_count": "2", "status": "completed",
            "super_pod_list": [
                {"super_pod_id": args["sp1_id"], "server_list": [{"server_id": p_eth0}]},
                {"super_pod_id": args["sp0_id"], "server_list": [{"server_id": w_ip}]},
            ],
            "server_list": [
                {"server_id": p_eth0, "host_ip": p_eth0, "device": [{"device_id": "0", "device_ip": p_eth0, "rank_id": "0"}]},
                {"server_id": w_ip, "host_ip": w_ip, "device": [{"device_id": "0", "device_ip": w_ip, "rank_id": "1"}]},
            ],
        }
        rt_b64 = base64.b64encode(json.dumps(tbl).encode("utf-8")).decode("ascii")
        py_b64 = base64.b64encode(GLOO_TXR_PY.encode("utf-8")).decode("ascii")
        port_s = str(args.get("test_port", 29985))
        unsets = "unset IBV_DRIVERS RDMAV_DRIVERS TILEXR_RDMA_MODE TILEXR_RDMA_FALLBACK_NDR TILEXR_RDMA_DEVICE TILEXR_RDMA_PORT TILEXR_RDMA_GID_INDEX TILEXR_CLOCK_INTER_POD_BACKEND TILEXR_CLOCK_TRANSPORT || true"

        def run_one(rank, ssh_base, is_hop, tag):
            base = f"/tmp/tilexr/txr_gloo_{tag}"
            sh = (
                f"rm -rf {base}; mkdir -p {base}\n"
                "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true\n"
                f"{unsets}\n"
                f"python3 -B -c \"import base64; open('{base}/rt.json','wb').write(base64.b64decode({rt_b64!r})); open('{base}/run.py','wb').write(base64.b64decode({py_b64!r}))\"\n"
                f"export LD_PRELOAD=\"$(tilexr-straggler probe-lib)\"\n"
                f"echo ENV_LD=$LD_PRELOAD\n"
                f"python3 -B {base}/run.py {rank} {p_eth0} {port_s} {base}/cap {base}/rt.json >{base}/out.log 2>&1\n"
                "RC=$?\n"
                f"cat {base}/out.log\n"
                "echo __RC=$RC\n"
            )
            cmd = ssh_base + ([f"{w_hop} 'bash -s'"] if is_hop else ["bash -s"])
            try:
                r = subprocess.run(cmd, input=sh.encode("utf-8"), capture_output=True, timeout=65, creationflags=NO_WIN)
                so = r.stdout.decode("utf-8", "replace").replace("\r", "")
                m = re.search(r"__RC=(\d+)", so)
                tx = json.loads(so.split("BTX\n", 1)[1].split("ETX", 1)[0].strip()) if "BTX\n" in so and "ETX" in so else None
                log_lines = [l.strip()[:200] for l in so.splitlines() if any(k in l for k in ("ENV_LD=", "INFO", "WARN", "ERR", "Error", "Exception", "RDMA", "hrn5", "IBV", "NDR", "NDA", "fallback", "TileXR", "Traceback"))]
                return {"rc": int(m.group(1)) if m else r.returncode, "tx": tx, "logs": log_lines[-20:]}
            except subprocess.TimeoutExpired:
                return {"rc": 124, "timeout": True}

        out_g = {}
        t0 = threading.Thread(target=lambda: out_g.__setitem__("peer_r0", run_one(0, p_ssh, False, "p")))
        t1 = threading.Thread(target=lambda: out_g.__setitem__("worker_r1", run_one(1, c_ssh, True, "w")))
        t0.start(); t1.start(); t0.join(timeout=80); t1.join(timeout=80)
        res["gloo_rdma_2p"] = out_g
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
