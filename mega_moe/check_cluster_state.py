#!/usr/bin/env python3
"""Read-only check of current 94pod occupancy (with process cmdlines on node0) and ab-t0-main-01 partial CSVs."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from ssh_util import PodSSH

REMOTE_OCC = r"""
import json, re, subprocess
from concurrent.futures import ThreadPoolExecutor
def check(dev):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)],
                       capture_output=True, text=True, timeout=10)
    if p.returncode != 0: return 'unknown'
    if re.search(r'Process id\s*:\s*(\d+)', p.stdout, re.I): return 'busy'
    return 'idle' if 'No process in device.' in p.stdout else 'unknown'
with ThreadPoolExecutor(max_workers=8) as pool:
    print(json.dumps(list(pool.map(check, range(8)))))
"""

REMOTE_NODE0_DETAIL = r"""
import csv, json, pathlib, re, subprocess

p = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=15)
lines = [ln for ln in p.stdout.splitlines() if any(k in ln for k in ('Process', 'python', 'vllm', 'No running', 'NPU', '| 0', '| 1', '| 2', '| 3', '| 4', '| 5', '| 6', '| 7'))]
# Inspect PIDs on device 0
pm = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', '0'], capture_output=True, text=True, timeout=10)
pids = re.findall(r'Process id\s*:\s*(\d+)', pm.stdout, re.I)
proc_info = []
for pid in pids[:4]:
    ps = subprocess.run(['ps', '-o', 'pid=,etime=,comm=,args=', '-p', pid], capture_output=True, text=True, timeout=5)
    proc_info.append(ps.stdout.strip()[:200])

# Also summarize node0 CSVs from ab-t0-main-01/cand_auto
inner = r'''
import csv, json, pathlib
root = pathlib.Path('/deepep-test/megamoe-ep64-results/codex-8767a12a-mte-ab/ab-t0-main-01/cand_auto')
outs = sorted(root.glob('megamoe_ep64_timer0_*'))
res = {}
if outs:
    n0 = outs[0] / 'node00'
    for cdir in sorted(n0.glob('case*')):
        rank_durs = []
        for f in sorted(cdir.glob('rank*_msprof.csv')):
            with f.open() as fp:
                d = [float(r['duration_us']) for r in csv.DictReader(fp)]
            if d:
                rank_durs.append(d)
        if rank_durs:
            n_iter = min(len(d) for d in rank_durs)
            it_max = [round(max(d[i] for d in rank_durs), 2) for i in range(n_iter)]
            res[cdir.name] = {
                'node0_ranks': len(rank_durs),
                'iters': n_iter,
                'min_us': min(it_max),
                'median_us': sorted(it_max)[n_iter // 2],
                'max_us': max(it_max),
                'first5': it_max[:5],
                'last5': it_max[-5:],
            }
print(json.dumps(res))
'''
c = subprocess.run(['docker', 'exec', 'deepep_test_ep64_94', '/usr/bin/python3', '-c', inner],
                   capture_output=True, text=True, timeout=30)
cand_partial = json.loads(c.stdout) if c.returncode == 0 else {'err': c.stderr[:400]}
print(json.dumps({'dev0_procs': proc_info, 'cand_partial_node0': cand_partial}))
"""

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
    ssh = PodSSH(target_host=args.get("controller", "141.61.94.99"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        cards = list(pool.map(lambda i: json.loads(ssh.run_python(i, REMOTE_OCC, timeout=30)["stdout"]), range(8)))
    counts = Counter(c for row in cards for c in row)
    r0 = ssh.run_python(0, REMOTE_NODE0_DETAIL, timeout=60)
    detail = json.loads(r0["stdout"]) if r0.get("ok") else {"err": r0.get("stderr", "")[:400]}
    print(json.dumps({"occupancy": dict(counts), "detail": detail}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
