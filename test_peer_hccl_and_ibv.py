#!/usr/bin/env python3
"""Generic silent-SSH probe for peer uverbs perms, ulimit -Hl, and minimal 2P cross-host HCCL + TileXR check."""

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
import time
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PEER_SYS_PY = """import json, os, subprocess
from pathlib import Path
def run(cmd, t=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as ex:
        return -1, "", str(ex)

_, uverbs, _ = run(["bash", "-c", "ls -la /dev/infiniband/uverbs* /dev/infiniband/rdma_cm 2>&1"])
_, ulh, _ = run(["bash", "-c", "ulimit -Sl; ulimit -Hl; cat /proc/self/limits | grep -i locked"])
_, ld_p, _ = run(["bash", "-c", "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; echo LD=$LD_LIBRARY_PATH; echo RT=$ASCEND_HOME_PATH"])
# Check default cann version symlink & libhccp/libhccl
_, sym, _ = run(["bash", "-c", "readlink -f /usr/local/Ascend/ascend-toolkit/latest; ls -la /etc/security/limits.d/ 2>&1"])
# Check if Hccl works 2P locally on peer under cann-9.2.2 (sanity: is CQ -259 local or cross-host?)
_, loc_hccl, loc_err = run(["bash", "-c", "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; unset RANK_TABLE_FILE; env | grep -E 'HCCL|IBV|RDMAV'; true"], t=5)
# Check existing /mnt/ or host-lib64 & plog lines for rank1..7 on peer too
pdir = Path(os.environ.get("P_PLOG", "/tmp"))
other_hccp = []
if pdir.is_dir():
    for fp in sorted(pdir.rglob("*.log")):
        for l in fp.read_text(encoding="utf-8", errors="replace").splitlines():
            if "RsDrvCreateCqWithChannel" in l or "RaCqCreate" in l or "errno" in l.lower() or "ret(" in l:
                other_hccp.append(f"{fp.name}: {l[:160]}")
        if len(other_hccp) >= 10:
            break
# Check libtilexr-clock direct ibv/verbs sanity on peer via ctypes? Better: check /dev/shm & memlock
_, mem, _ = run(["bash", "-c", "grep -E 'MemFree|MemAvailable|Mlocked' /proc/meminfo; cat /proc/sys/kernel/shmmax 2>/dev/null || true"])
print("BPS")
print(json.dumps({"uverbs": uverbs[:400], "ulimit_l": ulh[:300], "env": ld_p[:400], "sym": sym[:200], "hccl_env": loc_hccl[:300], "other_hccp": other_hccp[:10], "mem": mem[:250]}))
print("EPS")
"""

TWO_P_PY = """import os, sys, torch, torch.distributed as dist, torch_npu
rank = int(sys.argv[1])
master = sys.argv[2]
port = sys.argv[3]
os.environ["MASTER_ADDR"] = master
os.environ["MASTER_PORT"] = port
os.environ["RANK"] = str(rank)
os.environ["WORLD_SIZE"] = "2"
os.environ["LOCAL_RANK"] = "0"
os.environ["GLOO_SOCKET_IFNAME"] = "eth0"
os.environ["HCCL_SOCKET_IFNAME"] = "eth0"
os.environ["HCCL_WHITELIST_DISABLE"] = "1"
torch_npu.npu.set_device(0)
print(f"R{rank}_INIT_BEGIN", flush=True)
dist.init_process_group(backend="hccl", rank=rank, world_size=2)
t = torch.ones(4, device="npu:0") * (rank + 1)
dist.all_reduce(t)
torch_npu.npu.synchronize()
print(f"R{rank}_HCCL_OK", t.cpu().tolist(), flush=True)
dist.destroy_process_group()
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
        rp = subprocess.run(p_ssh + [f"P_PLOG={shlex.quote(args['p_plog'])} python3 -B -"], input=PEER_SYS_PY.encode("utf-8"), capture_output=True, timeout=30, creationflags=NO_WIN)
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        res["peer_sys"] = json.loads(pso.split("BPS\n", 1)[1].split("EPS", 1)[0].strip()) if "BPS\n" in pso and "EPS" in pso else {"rc": rp.returncode, "err": _clean(rp.stderr, 200)}
        # Check idle on both before 2P HCCL test
        tp_b64 = base64.b64encode(TWO_P_PY.encode("utf-8")).decode("ascii")
        m_ip = args["peer_eth0"]
        m_port = str(args.get("test_port", 29977))
        def run_2p(rank, ssh_base, is_hop, tag, ibv_drv="", port_s=""):
            plog = f"/tmp/tilexr/txr_2p_{tag}"
            ibv_line = f"export IBV_DRIVERS={ibv_drv}\nexport RDMAV_DRIVERS={ibv_drv}\n" if ibv_drv else "unset IBV_DRIVERS RDMAV_DRIVERS || true\n"
            sh = (
                f"rm -rf {plog}; mkdir -p {plog}\n"
                "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true\n"
                "unset LD_PRELOAD RANK_TABLE_FILE HCCL_LOGIC_SUPERPOD_ID || true\n"
                f"{ibv_line}"
                f"export ASCEND_PROCESS_LOG_PATH={plog}\n"
                "export HCCL_CONNECT_TIMEOUT=120\n"
                f"python3 -B -c \"import base64; exec(base64.b64decode({tp_b64!r}).decode())\" {rank} {m_ip} {port_s}\n"
            )
            cmd = ssh_base + ([f"{w_hop} 'bash -s'"] if is_hop else ["bash -s"])
            try:
                r = subprocess.run(cmd, input=sh.encode("utf-8"), capture_output=True, timeout=65, creationflags=NO_WIN)
                so = _clean(r.stdout.decode("utf-8", "replace"), 300)
                se = _clean(r.stderr.decode("utf-8", "replace"), 300)
                pe = ""
                if r.returncode != 0:
                    pr2 = subprocess.run(ssh_base + ([f"{w_hop} {shlex.quote(f'grep -h ERROR {plog}/*.log {plog}/*/*.log 2>/dev/null | head -n 10')}"] if is_hop else [f"grep -h -r ERROR {plog}/ 2>/dev/null | head -n 10"]), capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
                    pe = _clean(pr2.stdout, 700)
                return {"rc": r.returncode, "out": so, "err": se, "plog_err": pe}
            except subprocess.TimeoutExpired:
                return {"rc": 124, "timeout": True}
        def do_pair(label, p_ibv, w_ibv, port_val):
            holder = {}
            def _t0(): holder["peer_r0"] = run_2p(0, p_ssh, False, f"{label}_p", p_ibv, str(port_val))
            def _t1(): holder["worker_r1"] = run_2p(1, c_ssh, True, f"{label}_w", w_ibv, str(port_val))
            t0 = threading.Thread(target=_t0); t1 = threading.Thread(target=_t1)
            t0.start(); t1.start(); t0.join(timeout=80); t1.join(timeout=80)
            return holder
        # Quick idle check first
        idle_py = "import subprocess; s=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout; print('I='+str(sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)))"
        ip_p = subprocess.run(p_ssh + [f"python3 -B -c {shlex.quote(idle_py)}"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
        ip_w = subprocess.run(c_ssh + [f"{w_hop} {shlex.quote('python3 -B -c ' + shlex.quote(idle_py))}"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
        res["pre_idle"] = {"peer": (ip_p.stdout or "").strip()[-10:], "worker": (ip_w.stdout or "").strip()[-10:]}
        if "I=8" in (ip_p.stdout or "") and "I=8" in (ip_w.stdout or ""):
            res["case_a_plain"] = do_pair("a", "", "", int(m_port))
            if res["case_a_plain"].get("peer_r0", {}).get("rc") != 0:
                res["case_b_ibv"] = do_pair("b", "/host-lib64/libhrn5-rdmav34.so", "/usr/host-lib64/libhrn5-rdmav34.so", int(m_port) + 2)
        else:
            res["hccl_2p"] = {"skipped": "not_idle"}
        # Test C: check peer local cann-9.2.2 2P hccl sanity? Only if A & B both failed
        if res.get("case_a_plain", {}).get("peer_r0", {}).get("rc") not in (0, None) and res.get("case_b_ibv", {}).get("peer_r0", {}).get("rc") != 0:
            loc_sh = (
                "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true\n"
                "unset LD_PRELOAD RANK_TABLE_FILE HCCL_LOGIC_SUPERPOD_ID || true\n"
                "mkdir -p /tmp/tilexr\n"
                "cat <<'EOF_L2' > /tmp/tilexr/loc2p.py\n"
                "import os, torch, torch.distributed as d, torch_npu\n"
                "lr = int(os.environ['LOCAL_RANK'])\n"
                "torch_npu.npu.set_device(lr)\n"
                "d.init_process_group('hccl')\n"
                "t = torch.ones(2, device=f'npu:{lr}')\n"
                "d.all_reduce(t)\n"
                "torch_npu.npu.synchronize()\n"
                "print('LOC_OK', lr, t.cpu().tolist())\n"
                "d.destroy_process_group()\n"
                "EOF_L2\n"
                "torchrun --standalone --nproc_per_node=2 /tmp/tilexr/loc2p.py 2>&1 | tail -n 10\n"
            )
            rl = subprocess.run(p_ssh + ["bash -s"], input=loc_sh.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
            res["case_c_peer_local"] = {"rc": rl.returncode, "out": _clean(rl.stdout.decode("utf-8", "replace"), 400)}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
