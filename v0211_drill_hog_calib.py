#!/usr/bin/env python3
"""Reusable calibration for bounded user-space w0<->w1 HCCL bandwidth hog (v0.2.11+ fault-injection drill).

Zero TileXR/PanGu edits; strictly touches worker-0 and worker-1 only; enforces hard timeout,
HCCL_BUFFSIZE=64 (<1.5 GiB/card), and try/finally process-group cleanup.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_CALIB = r'''#!/usr/bin/env python3
import concurrent.futures
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

HOG_PY = r"""
import json, os, socket, sys, time
import torch
import torch.distributed as dist
import torch_npu

role = int(sys.argv[1])  # 0=worker-0, 1=worker-1
local_rank = int(sys.argv[2])
master_ip = sys.argv[3]
master_port = int(sys.argv[4])
buf_mb = int(sys.argv[5])
sleep_ms = float(sys.argv[6])
dur_s = float(sys.argv[7])
ctl_port = int(sys.argv[8])  # 0 = run immediately for dur_s

torch.npu.set_device(local_rank)
world_size = 16
rank = role * 8 + local_rank
peer = (1 - role) * 8 + local_rank
dist.init_process_group(
    backend="hccl",
    init_method=f"tcp://{master_ip}:{master_port}",
    rank=rank,
    world_size=world_size,
)
n_elems = (buf_mb * 1024 * 1024) // 2  # fp16
tx = torch.ones(n_elems, dtype=torch.float16, device=f"npu:{local_rank}")
# Warmup 2 rounds
for _ in range(2):
    dist.all_reduce(tx)
torch.npu.synchronize()
free_b, total_b = torch.npu.mem_get_info()
used_mib = round((total_b - free_b) / (1024 * 1024), 1)
alloc_mib = round(torch.npu.memory_allocated() / (1024 * 1024), 1)

def poll_mode(cur_mode):
    if ctl_port == 0:
        return "RUN"
    if rank == 0:
        try:
            with socket.create_connection(("localhost", ctl_port), timeout=0.5) as s:
                data = s.recv(16).decode("ascii", "ignore").strip()
                if data in ("IDLE", "RUN", "STOP"):
                    cur_mode = data
        except Exception:
            pass
    t = torch.tensor([{"IDLE": 0, "RUN": 1, "STOP": 2}[cur_mode]], dtype=torch.int32, device=f"npu:{local_rank}")
    dist.broadcast(t, src=0)
    return {0: "IDLE", 1: "RUN", 2: "STOP"}[int(t.item())]

if ctl_port == 0:
    t0 = time.monotonic()
    bytes_sent = 0
    iters = 0
    while time.monotonic() - t0 < dur_s:
        dist.all_reduce(tx)
        torch.npu.synchronize()
        bytes_sent += buf_mb * 1024 * 1024
        iters += 1
        if sleep_ms > 0:
            time.sleep(sleep_ms / 1000.0)
    el = time.monotonic() - t0
    if rank == 0:
        # Bus bandwidth factor for ring all_reduce = 2*(world-1)/world
        bus_gbps = round((2.0 * (world_size - 1) / world_size) * (bytes_sent / 1e9) / el, 2)
        print("HOGSTAT=" + json.dumps({
            "buf_mb": buf_mb, "sleep_ms": sleep_ms, "iters": iters,
            "elapsed_s": round(el, 3),
            "per_card_gbps_bidir_oneway": bus_gbps,
            "per_host_gbps_oneway": round(8 * bus_gbps, 2),
            "used_mib": used_mib, "alloc_mib": alloc_mib,
        }), flush=True)
else:
    if rank == 0:
        print("HOGREADY=" + json.dumps({"used_mib": used_mib, "alloc_mib": alloc_mib}), flush=True)
    deadline = time.monotonic() + dur_s
    mode = "IDLE"
    last_poll = 0.0
    run_iters = 0
    run_s = 0.0
    while time.monotonic() < deadline:
        now = time.monotonic()
        if mode != "RUN" or now - last_poll >= 0.05:
            mode = poll_mode(mode)
            last_poll = now
        if mode == "STOP":
            break
        if mode == "IDLE":
            time.sleep(0.02)
            continue
        ts = time.monotonic()
        dist.all_reduce(tx)
        torch.npu.synchronize()
        if sleep_ms > 0:
            time.sleep(sleep_ms / 1000.0)
        run_iters += 1
        run_s += time.monotonic() - ts
    if rank == 0:
        bus_gbps = round((2.0 * (world_size - 1) / world_size) * (run_iters * buf_mb * 1024 * 1024 / 1e9) / run_s, 2) if run_s > 0 else 0.0
        print("HOGDONE=" + json.dumps({
            "run_iters": run_iters, "run_s": round(run_s, 3),
            "per_card_gbps_oneway": bus_gbps,
            "per_host_gbps_oneway": round(8 * bus_gbps, 2),
            "used_mib": used_mib, "alloc_mib": alloc_mib,
        }), flush=True)

dist.destroy_process_group()
"""


def _ssh(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]


def _idle(ips):
    my_ip = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]
    code = (
        "import json, os, subprocess\n"
        "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
        "me=os.getpid(); left=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if any(k in c for k in ('pretrain_omni','torchrun','txr_hog_')): left.append(int(pid))\n"
        "print('BI'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'idle':idle,'leftover':left})); print('EI')\n"
    )
    def one(it):
        idx, ip = it
        av = ["python3", "-B", "-"] if ip == my_ip else _ssh(ip, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BI\n" in so and "\nEI" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BI\n", 1)[1].split("\nEI", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ips)) as ex:
        return dict(ex.map(one, list(enumerate(ips))))


def _free_port(start):
    for p in range(start, start + 60):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free port")


def _kill_own_hogs(ips):
    my_ip = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]
    code = (
        "import os, signal, time\n"
        "me = os.getpid(); hit = []\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c = open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if 'txr_hog_calib.py' in c: hit.append(int(pid))\n"
        "for p in hit:\n"
        "  try: os.kill(p, signal.SIGTERM)\n"
        "  except OSError: pass\n"
        "if hit:\n"
        "  time.sleep(1.5)\n"
        "  for p in hit:\n"
        "    try: os.kill(p, signal.SIGKILL)\n"
        "    except OSError: pass\n"
        "print('HK=' + str(len(hit)))\n"
    )
    def one(ip):
        av = ["python3", "-B", "-"] if ip == my_ip else _ssh(ip, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=20)
        return ip, (r.stdout or "").strip()[-16:]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ips)) as ex:
        return dict(ex.map(one, ips))


def _run_pair(py_bin, ips, buf_mb, sleep_ms, dur_s, tmp_root: str):
    w0_ip, w1_ip = ips[0], ips[1]
    port = _free_port(31620)
    script = f"{tmp_root}/txr_hog_calib.py"
    log0 = f"{tmp_root}/hog_b{buf_mb}_s{int(sleep_ms)}_n0.log"
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    aexp = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]

    def launch(role):
        ip = w0_ip if role == 0 else w1_ip
        my_ip = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]
        procs_sh = []
        for lr in range(8):
            lf = f"{tmp_root}/hog_r{role}_d{lr}.log"
            procs_sh.append(f"{shlex.quote(py_bin)} -B {shlex.quote(script)} {role} {lr} {w0_ip} {port} {buf_mb} {sleep_ms} {dur_s} 0 >{shlex.quote(lf)} 2>&1 &")
        lines = [
            "set -uo pipefail",
            "trap 'kill -TERM $(jobs -p) 2>/dev/null || true; sleep 0.5; kill -KILL $(jobs -p) 2>/dev/null || true' EXIT TERM INT",
            f"mkdir -p {shlex.quote(tmp_root)}",
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *aexp,
            "export HCCL_WHITELIST_DISABLE=1",
            "export HCCL_SOCKET_IFNAME=eth0",
            "export HCCL_BUFFSIZE=64",
            f"export ASCEND_PROCESS_LOG_PATH={shlex.quote(tmp_root + '/plog_hog')}",
            f"export PYTHONPYCACHEPREFIX={shlex.quote(tmp_root + '/pyc_hog')}",
            f"cat <<'EOF_TXR_H' > {shlex.quote(script)}",
            HOG_PY,
            "EOF_TXR_H",
            *procs_sh,
            "rc=0",
            "for p in $(jobs -p); do wait $p || rc=$?; done",
            f"cat {shlex.quote(tmp_root + '/hog_r0_d0.log')} 2>/dev/null | tail -n 6 || true" if role == 0 else "true",
            "exit $rc",
        ]
        av = ["bash", "-s"] if ip == my_ip else _ssh(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            so, se = p.communicate(input="\n".join(lines) + "\n", timeout=max(60, int(dur_s) + 45))
            return role, p.returncode, (so or ""), (se or "")[-220:]
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                pass
            time.sleep(1.0)
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            return role, 124, "", "timeout"

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            res = list(ex.map(launch, [0, 1]))
    finally:
        _kill_own_hogs([w0_ip, w1_ip])
    stat = None
    for role, rc, so, se in res:
        if role == 0:
            for ln in so.splitlines():
                if "HOGSTAT=" in ln:
                    stat = json.loads(ln.split("HOGSTAT=", 1)[1].strip())
    return {"buf_mb": buf_mb, "sleep_ms": sleep_ms, "rcs": {str(r): rc for r, rc, _, _ in res}, "stat": stat, "errs": {str(r): (so[-180:] + " | " + se[-120:]) for r, rc, so, se in res if rc != 0 or (r == 0 and stat is None)}}


def main():
    rcfg = json.loads(sys.argv[1])
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    my_ip = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]
    idxs = list(rcfg.get("worker_indices", [0, 1, 2, 3]))
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    topo_info = {}
    for d in rt.get("rank_list", []):
        rid = int(str(d["rank_id"]))
        ni = rid // 8
        if rid % 8 == 0:
            l1 = next((str(lv.get("net_instance_id", ""))[:8] for lv in d.get("level_list", []) if lv.get("net_layer") == 1), "")
            l2 = next((str(lv.get("net_instance_id", ""))[:8] for lv in d.get("level_list", []) if lv.get("net_layer") == 2), "")
            topo_info[str(ni)] = {"l1": l1, "l2": l2}
    ips = [my_ip if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0] for i in idxs]
    # Clean strictly our own lingering txr_hog_calib.py PIDs from prior timed-out calib before checking idle
    cleaned = _kill_own_hogs([ips[0], ips[1]])
    time.sleep(1.0)
    pre = _idle(ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BCAL"); print(json.dumps({"aborted": "not_idle", "cleaned": cleaned, "idxs": idxs, "pre": pre})); print("ECAL"); return

    tmp_root = rcfg["local_tmp_root"]
    py_bin = rcfg["python_bin"]
    runs = []
    for buf_mb, sleep_ms in [(128, 0.0), (128, 8.0), (128, 16.0), (128, 25.0)]:
        r1 = _run_pair(py_bin, ips, buf_mb, sleep_ms, 4.0, tmp_root)
        runs.append(r1)
        if not r1.get("stat"):
            break

    # Compute fraction vs peak
    peak = max(((x.get("stat") or {}).get("per_card_gbps_bidir_oneway") or 0.0) for x in runs)
    for x in runs:
        g = (x.get("stat") or {}).get("per_card_gbps_bidir_oneway")
        x["pct_of_peak"] = round(100.0 * g / peak, 1) if (g is not None and peak > 0) else None

    post = _idle(ips)
    print("BCAL"); print(json.dumps({"idxs": idxs, "topo_selected": {str(i): topo_info.get(str(i)) for i in idxs}, "pre": pre, "peak_per_card_gbps": peak, "runs": runs, "post": post})); print("ECAL")


if __name__ == "__main__":
    main()
'''


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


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
    py_bin = args["python_bin"]
    py_dir = str(Path(py_bin).parent).replace("\\", "/")
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_CALIB.encode("utf-8"), capture_output=True, timeout=300, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BCAL\n" in so and "\nECAL" in so:
        sys.stdout.write(so.split("BCAL\n", 1)[1].split("\nECAL", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace")[-480:], 480), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
