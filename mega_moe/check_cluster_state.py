#!/usr/bin/env python3
"""Read-only check of per-node occupancy and process cmdlines on busy nodes."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from ssh_util import PodSSH

REMOTE_NODE = r"""
import json, re, subprocess
from concurrent.futures import ThreadPoolExecutor

def check(dev):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)],
                       capture_output=True, text=True, timeout=10)
    if p.returncode != 0: return ('unknown', [])
    pids = re.findall(r'Process id\s*:\s*(\d+)', p.stdout, re.I)
    if pids: return ('busy', pids)
    return ('idle' if 'No process in device.' in p.stdout else 'unknown', [])

with ThreadPoolExecutor(max_workers=8) as pool:
    res = list(pool.map(check, range(8)))
states = [r[0] for r in res]
sample_procs = []
for _, pids in res:
    if pids:
        for pid in pids[:2]:
            ps = subprocess.run(['ps', '-o', 'pid=,etime=,comm=,args=', '-p', pid],
                                capture_output=True, text=True, timeout=5)
            sample_procs.append(ps.stdout.strip()[:180])
        break
print(json.dumps({'cards': states, 'sample_procs': sample_procs}))
"""

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
    ssh = PodSSH(target_host=args.get("controller", "141.61.94.99"))

    def probe(i):
        r = ssh.run_python(i, REMOTE_NODE, timeout=30)
        if not r.get("ok"):
            return {"node": i, "host": ssh.hosts[i], "ok": False}
        d = json.loads(r["stdout"])
        return {"node": i, "host": ssh.hosts[i], "idle": d["cards"].count("idle"),
                "busy": d["cards"].count("busy"), "procs": d["sample_procs"]}

    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(probe, range(8)))
    tot = {"idle": sum(n.get("idle", 0) for n in nodes), "busy": sum(n.get("busy", 0) for n in nodes)}
    print(json.dumps({"total": tot, "nodes": nodes}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
