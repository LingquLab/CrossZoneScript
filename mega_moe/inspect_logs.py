#!/usr/bin/env python3
"""Read-only inspection of latest correctness run logs & 64-card occupancy."""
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

REMOTE_INSPECT = r"""
import json, pathlib, subprocess

inner = r'''
import json, pathlib
root = pathlib.Path('/deepep-test/megamoe-ep64-results/codex-8767a12a-mte-ab')
rep = {'exists': root.is_dir(), 'dirs': []}
if root.is_dir():
    dirs = sorted(root.iterdir())
    rep['dirs'] = [d.name for d in dirs]
    if dirs:
        latest = dirs[-1]
        rep['latest'] = latest.name
        summ = latest / 'summary.json'
        if summ.is_file():
            rep['summary'] = json.loads(summ.read_text())
        else:
            rep['cases'] = {}
            for sub in sorted(latest.iterdir()):
                if sub.is_dir():
                    files = {}
                    for f in sorted(sub.glob('node*.log')):
                        txt = f.read_text(errors='replace')
                        if txt.strip():
                            files[f.name] = txt[-1200:]
                    rep['cases'][sub.name] = files
print(json.dumps(rep))
'''
p = subprocess.run(['docker', 'exec', 'deepep_test_ep64_94', '/usr/bin/python3', '-c', inner],
                   capture_output=True, text=True, timeout=60)
print(p.stdout if p.returncode == 0 else json.dumps({'rc': p.returncode, 'err': p.stderr[-1000:]}))
"""

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
    ssh = PodSSH(target_host=args.get("controller", "141.61.94.99"))

    def probe(i):
        r = ssh.run_python(i, REMOTE_OCC, timeout=30)
        return json.loads(r["stdout"]) if r.get("ok") else ["unknown"] * 8

    with ThreadPoolExecutor(max_workers=8) as pool:
        cards = list(pool.map(probe, range(8)))
    counts = Counter(c for row in cards for c in row)
    r0 = ssh.run_python(0, REMOTE_INSPECT, timeout=60)
    data = json.loads(r0["stdout"]) if r0.get("ok") else {"err": r0.get("stderr", "")[:500]}
    print(json.dumps({"occupancy": dict(counts), "logs": data}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
