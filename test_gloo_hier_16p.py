#!/usr/bin/env python3
"""Generic silent-SSH 16P hierarchical Gloo + TileXR v0.2.6 test (intra-SP MTE + inter-SP rdma_ndr, zero low-level env)."""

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

RUN_16P_PY = """import json, os, sys, time
from pathlib import Path
import torch, torch.distributed as dist, torch_npu
from tilexr_straggler import training_session

cap_dir = sys.argv[1]
lr = int(os.environ["LOCAL_RANK"])
rk = int(os.environ["RANK"])
ws = int(os.environ["WORLD_SIZE"])
torch_npu.npu.set_device(lr)
dist.init_process_group(backend="gloo")
with training_session(capture_dir=cap_dir, step_every=1) as gate:
    for s in range(1, 4):
        gate.on_step_begin(s)
        time.sleep(0.02)
dist.destroy_process_group()
if rk in (0, 1, 7, 8, 9, 15):
    cj = Path(cap_dir) / f"rank{rk}" / "clock.json"
    info = json.loads(cj.read_text(encoding="utf-8")) if cj.is_file() else {}
    print(f"BTX_{rk}=" + json.dumps({
        "rank": rk, "reference": info.get("reference"), "error_ns": info.get("error_ns"),
        "timings_ns": info.get("timings_ns", {}),
        "domains": [{k: d.get(k) for k in ("level", "leader", "transport", "backend", "error_cycles", "create_ns", "measure_ns", "destroy_ns")} for d in info.get("domains", [])],
    }))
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
        p_eth0 = args["peer_eth0"]

        # Quick live idle check
        idle_py = "import subprocess; s=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout; print('I='+str(sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)))"
        ip_p = subprocess.run(p_ssh + [f"python3 -B -c {shlex.quote(idle_py)}"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
        ip_w = subprocess.run(c_ssh + [f"{w_hop} {shlex.quote('python3 -B -c ' + shlex.quote(idle_py))}"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
        if "I=8" not in (ip_p.stdout or "") or "I=8" not in (ip_w.stdout or ""):
            sys.stdout.write(json.dumps({"aborted": "not_idle", "peer": (ip_p.stdout or "")[-12:], "worker": (ip_w.stdout or "")[-12:]}) + "\n")
            return 0

        def devs(ip, base_r):
            return [{"device_id": str(i), "device_ip": ip, "rank_id": str(base_r + i)} for i in range(8)]
        tbl = {
            "version": "1.0", "server_count": "2", "rank_count": "16", "status": "completed",
            "super_pod_list": [
                {"super_pod_id": args["sp1_id"], "server_list": [{"server_id": p_eth0}]},
                {"super_pod_id": args["sp0_id"], "server_list": [{"server_id": w_ip}]},
            ],
            "server_list": [
                {"server_id": p_eth0, "host_ip": p_eth0, "device": devs(p_eth0, 0)},
                {"server_id": w_ip, "host_ip": w_ip, "device": devs(w_ip, 8)},
            ],
        }
        rt_b64 = base64.b64encode(json.dumps(tbl).encode("utf-8")).decode("ascii")
        py_b64 = base64.b64encode(RUN_16P_PY.encode("utf-8")).decode("ascii")
        port_s = str(args.get("test_port", 29991))
        unsets = "unset IBV_DRIVERS RDMAV_DRIVERS TILEXR_RDMA_MODE TILEXR_RDMA_FALLBACK_NDR TILEXR_RDMA_DEVICE TILEXR_RDMA_PORT TILEXR_RDMA_GID_INDEX TILEXR_CLOCK_INTER_POD_BACKEND TILEXR_CLOCK_TRANSPORT || true"

        def run_node(nr, ssh_base, is_hop, tag):
            base = f"/tmp/tilexr/txr_h16_{tag}"
            sh = (
                f"rm -rf {base}; mkdir -p {base}\n"
                "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true\n"
                f"{unsets}\n"
                f"python3 -B -c \"import base64; open('{base}/rt.json','wb').write(base64.b64decode({rt_b64!r})); open('{base}/run.py','wb').write(base64.b64decode({py_b64!r}))\"\n"
                f"export RANK_TABLE_FILE={base}/rt.json\n"
                "export GLOO_SOCKET_IFNAME=eth0\n"
                f"export LD_PRELOAD=\"$(tilexr-straggler probe-lib)\"\n"
                f"torchrun --nnodes=2 --nproc_per_node=8 --node_rank={nr} --master_addr={p_eth0} --master_port={port_s} {base}/run.py {base}/cap >{base}/out.log 2>&1\n"
                "RC=$?\n"
                f"cat {base}/out.log\n"
                "echo __RC=$RC\n"
            )
            cmd = ssh_base + ([f"{w_hop} 'bash -s'"] if is_hop else ["bash -s"])
            try:
                r = subprocess.run(cmd, input=sh.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN)
                so = r.stdout.decode("utf-8", "replace").replace("\r", "")
                m = re.search(r"__RC=(\d+)", so)
                clocks = {}
                for ln in so.splitlines():
                    mc = re.match(r"^BTX_(\d+)=(.+)$", ln.strip())
                    if mc:
                        clocks[mc.group(1)] = json.loads(mc.group(2))
                logs = [l.strip()[:200] for l in so.splitlines() if any(k in l for k in ("auto-configured IBV_DRIVERS", "falling back to Host NDR", "selected hrn5", "Auto-discovered RDMA", "Error", "Exception", "Traceback"))]
                # Deduplicate preserving order
                seen, ulogs = set(), []
                for l in logs:
                    if l not in seen:
                        seen.add(l); ulogs.append(l)
                return {"rc": int(m.group(1)) if m else r.returncode, "clocks": clocks, "logs": ulogs[:12]}
            except subprocess.TimeoutExpired:
                return {"rc": 124, "timeout": True}

        out_h = {}
        t0 = threading.Thread(target=lambda: out_h.__setitem__("peer_n0", run_node(0, p_ssh, False, "p")))
        t1 = threading.Thread(target=lambda: out_h.__setitem__("worker_n1", run_node(1, c_ssh, True, "w")))
        t0.start(); t1.start(); t0.join(timeout=110); t1.join(timeout=110)

        post_p = subprocess.run(p_ssh + [f"python3 -B -c {shlex.quote(idle_py)}"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
        post_w = subprocess.run(c_ssh + [f"{w_hop} {shlex.quote('python3 -B -c ' + shlex.quote(idle_py))}"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
        sys.stdout.write(json.dumps({
            "hier_16p": out_h,
            "post_idle": {"peer": (post_p.stdout or "").strip()[-10:], "worker": (post_w.stdout or "").strip()[-10:]},
        }, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
