#!/usr/bin/env python3
"""Clean up cancelled megamoe-ep64-bench processes across 8 Pod nodes and run a 30s step-by-step EP64 init probe."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import time

from ssh_util import load_pod_credentials, ssh_connect

CONTAINER_NAME = "megamoe_ep64_bench"
SHARE_ROOT = "/mnt/share/megamoe-ep64-bench"
PY_WRAPPER = f"{SHARE_ROOT}/py_in_docker.sh"
SNAP_GLOB = f"{SHARE_ROOT}/DeepGEMM-Ascend-public/.megamoe-runs/code/40b091d165048c8371470d46bd0a39f97a0d5d97-0d5d1388*"

CLEAN_NODE_PY = r"""
import json, re, subprocess, sys, time

cname = sys.argv[1]
# Kill only our megamoe-ep64-bench launcher/worker processes (bracket trick avoids self-match)
subprocess.run(['bash', '-lc', 'pkill -TERM -f "[r]un_megamoe_ep64.py|[m]egamoe-ep64-bench/DeepGEMM" 2>/dev/null || true'], timeout=10)
subprocess.run(['docker', 'exec', cname, 'bash', '-lc', 'pkill -TERM -f "[t]est_mega_moe.py|multiprocessing.[s]pawn" 2>/dev/null || true'], timeout=10)
time.sleep(2)
subprocess.run(['bash', '-lc', 'pkill -KILL -f "[r]un_megamoe_ep64.py|[m]egamoe-ep64-bench/DeepGEMM" 2>/dev/null || true'], timeout=10)
subprocess.run(['docker', 'exec', cname, 'bash', '-lc', 'pkill -KILL -f "[t]est_mega_moe.py|multiprocessing.[s]pawn" 2>/dev/null || true'], timeout=10)
time.sleep(1)

busy = []
for dev in range(8):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], capture_output=True, text=True, timeout=8)
    if p.returncode != 0 or 'No process in device.' not in p.stdout or re.search(r'Process id\s*:', p.stdout, re.I):
        busy.append(dev)
print(json.dumps({'busy': busy}))
"""

STAGE_PROBE_WORKER_PY = r"""
import faulthandler, os, sys, time
faulthandler.enable()
faulthandler.dump_traceback_later(35, repeat=False)
import torch, torch.distributed as dist, torch.multiprocessing as mp
import deep_gemm
from deep_gemm.testing.envs import init_dist

def worker(local_rank):
    t0 = time.monotonic()
    def mark(msg):
        if local_rank == 0:
            print(f'[R{int(os.environ["RANK"])}*8+{local_rank} +{time.monotonic()-t0:.2f}s] {msg}', flush=True)
    mark('S0:start')
    rank, num_ranks, group = init_dist(local_rank, 8)
    mark(f'S1:init_dist_ok world={num_ranks}')
    dist.barrier(group)
    mark('S2:barrier_ok')
    rank_hosts = [r // 8 for r in range(num_ranks)]
    base0 = deep_gemm.SymmBuffer(group, 384, 256, 6, 5120, 2304, num_shared_experts=1, union_sync=None)
    mark('S3:symm_none_ok')
    base0.prepare_combine_urma(rank_hosts)
    mark('S4:urma_none_ok')
    base5 = deep_gemm.SymmBuffer(group, 384, 1024, 6, 5120, 2304, num_shared_experts=1, union_sync='v5', union_port_ids=rank_hosts)
    mark('S5:symm_v5_ok')
    base5.prepare_combine_urma(rank_hosts)
    mark('S6:urma_v5_ok')
    base5.destroy()
    base0.destroy()
    dist.destroy_process_group()
    mark('S7:done')

if __name__ == '__main__':
    mp.spawn(worker, nprocs=8)
"""

RUN_STAGE_PROBE_CTRL_PY = r"""
import glob, json, pathlib, re, shlex, subprocess, sys, time

hosts = json.loads(sys.argv[1])
py_wrapper = sys.argv[2]
snap_glob = sys.argv[3]
worker_py_path = pathlib.Path(sys.argv[4])
worker_src = sys.argv[5]
port = int(sys.argv[6])

snaps = [p for p in sorted(glob.glob(snap_glob)) if pathlib.Path(p).is_dir()]
if not snaps:
    print(json.dumps({'status': 'FAIL', 'err': 'no_snapshot'}))
    sys.exit(0)
snap = snaps[0]
worker_py_path.write_text(worker_src, encoding='utf-8')

ssh_opts = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new']
procs = {}
logs = {}
for node, host in enumerate(hosts):
    cmd = (
        f'set -e; source /mnt/share/megamoe-ep64-bench/host_env.sh; '
        f'cd {shlex.quote(snap)}; export PYTHONPATH="$PWD${{PYTHONPATH:+:$PYTHONPATH}}"; '
        f'timeout -k 10s 50s env MASTER_ADDR={hosts[0]} MASTER_PORT={port} WORLD_SIZE={len(hosts)} RANK={node} '
        f'HCCL_CONNECT_TIMEOUT=120 HCCL_EXEC_TIMEOUT=120 '
        f'{shlex.quote(py_wrapper)} {shlex.quote(str(worker_py_path))}'
    )
    argv = ['bash', '-lc', cmd] if node == 0 else ['ssh', *ssh_opts, host, shlex.join(['bash', '-lc', cmd])]
    lf = pathlib.Path(f'/tmp/ep64_stage_probe_n{node}.log')
    logs[node] = lf
    f = lf.open('wb')
    procs[node] = (subprocess.Popen(argv, stdout=f, stderr=subprocess.STDOUT), f)

t0 = time.monotonic()
rcs = {}
for node, (p, f) in procs.items():
    try:
        rcs[node] = p.wait(timeout=65)
    except subprocess.TimeoutExpired:
        p.kill()
        rcs[node] = 124
    f.close()

def clean(lines, n=12):
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:160] for l in lines if l.strip()][-n:]

out_logs = {}
for node in (0, 1, 7):
    txt = logs[node].read_text(errors='replace').splitlines()
    out_logs[f'n{node}'] = clean(txt, 14)

# Also check if any other node failed differently
for node in range(len(hosts)):
    if rcs[node] != 0 and f'n{node}' not in out_logs:
        txt = logs[node].read_text(errors='replace').splitlines()
        out_logs[f'n{node}'] = clean(txt, 8)

print(json.dumps({
    'status': 'PASS' if all(v == 0 for v in rcs.values()) else 'FAIL',
    'elapsed_s': round(time.monotonic() - t0, 2),
    'rcs': rcs,
    'logs': out_logs,
}, ensure_ascii=False))
"""


def clean_node(idx, hosts, user, password):
    time.sleep(0.1 * (idx % 4))
    with ssh_connect(idx, hosts, user, password, attempts=3) as c:
        stdin, out, err = c.exec_command(shlex.join(["python3", "-c", CLEAN_NODE_PY, CONTAINER_NAME]), timeout=30)
        stdin.close()
        raw = out.read(1024).decode("utf-8", "replace").strip()
        rc = out.channel.recv_exit_status()
        return hosts[idx], (json.loads(raw) if rc == 0 and raw else {"busy": [-1]})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_idx = hosts.index(options.get("controller", hosts[0]))
    port = int(options.get("port", 28371))

    with ThreadPoolExecutor(max_workers=4) as pool:
        cleaned = dict(pool.map(lambda i: clean_node(i, hosts, user, password), range(len(hosts))))
    busy_after = {h: v["busy"] for h, v in cleaned.items() if v.get("busy")}
    if busy_after:
        print(json.dumps({"status": "BUSY_AFTER_CLEAN", "busy": busy_after}, ensure_ascii=False))
        return 0

    if options.get("clean_only"):
        print(json.dumps({"status": "PASS", "cleaned_all_idle": True}, ensure_ascii=False))
        return 0

    with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
        cmd = shlex.join([
            "python3", "-c", RUN_STAGE_PROBE_CTRL_PY,
            json.dumps(hosts), PY_WRAPPER, SNAP_GLOB,
            f"{SHARE_ROOT}/stage_probe_worker.py", STAGE_PROBE_WORKER_PY, str(port),
        ])
        stdin, out, err = client.exec_command(cmd, timeout=90)
        stdin.close()
        raw = out.read(16000).decode("utf-8", "replace").strip()
        print(re.sub(r"[<>|&$`]", " ", raw)[:10000])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "err": type(exc).__name__, "msg": re.sub(r"[<>|&$`'\"]", " ", str(exc))[:200]}))
        raise SystemExit(0)
