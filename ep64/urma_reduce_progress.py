"""Read completed performance samples from the current candidate run."""
import json
import shlex

import resume as r

state = json.loads((r.job / "state.json").read_text(encoding="utf-8"))
assert state["candidate"] == r.candidate
r.cfg["worker_paths"] = state["worker_paths"]
PROBE = """import csv, json, sys, re
from pathlib import Path
folder, node, *batches = sys.argv[1:]
folder = Path(folder)
node = int(node)
out = {}
for bs in batches:
    cases = list(folder.glob('case*_bs'+bs+'_shared1'))
    if len(cases) != 1:
        continue
    reports = {}
    for rank in range(8*node, 8*node+8):
        prefix = cases[0] / f'rank{rank:04d}'
        try:
            with Path(str(prefix)+'_msprof.csv').open(newline='') as stream:
                rows = list(csv.DictReader(stream))
            if [int(row['iteration']) for row in rows] != list(range(1,31)):
                continue
            clocks = json.loads(Path(str(prefix)+'_clock_samples.json').read_text())
            if not clocks['clock_align'] or clocks['timer'] != 0 or len(clocks['samples']) != 30:
                continue
            import hashlib, math
            durations = [float(row['duration_us']) for row in rows]
            if not all(math.isfinite(t) and t>0 for t in durations):
                continue
            ref = hashlib.sha256(json.dumps([v['reference_cycle'] for v in clocks['samples']]).encode()).hexdigest()
            reports[rank] = [durations, ref]
        except (OSError, ValueError, KeyError):
            continue
    out[bs] = reports
log=folder/'worker.log'
notes=[]
cases=[]
if log.is_file():
    for line in log.read_text(errors='replace').splitlines():
        m=re.search(r'\\btokens=\\s*(\\d+)',line)
        if m and m[1] not in cases:
            cases.append(m[1])
        if re.search(r'507015|fault kernel|errorStr|aicore execution abnormally|aicore exception|trap instruction|out of bounds|clock calibration failed|timeout',line,re.I) and not re.search(r'password|credential|secret|Authorization:|://[^ ]+@',line,re.I):
            notes.append(line.strip()[:360])
print(json.dumps(dict(samples=out,cases=cases,errors=list(dict.fromkeys(notes))[-8:])))
"""
def read_node(i):
    directory = r.node_output(i) + "/latency-urma-reduce"
    command = shlex.join([r.cfg["python"], "-B", "-c", PROBE, directory, str(i), *map(str, r.tokens)])
    rc, stdout = r.run_node(i, r.docker(command), 30)
    return json.loads(stdout.strip().splitlines()[-1]) if rc == 0 else {}

r.client = r.connect()
try:
    reports = r.many(read_node)
finally:
    r.client.close()
counts = {}
results = {}
for bs in r.tokens:
    records = [report.get("samples", {}).get(str(bs), {}) for report in reports]
    counts[bs] = sum(map(len, records))
    if counts[bs] == 64:
        try:
            results.update(r.summarize("latency", [bs], [json.dumps(report["samples"]) for report in reports]))
        except (AssertionError, ValueError):
            pass
now = json.loads((r.job / "state.json").read_text(encoding="utf-8"))
print(json.dumps(dict(stage=now["stage"], complete_rank_samples=counts, latency_us=results, workers=[{key: report.get(key) for key in ("cases","errors")} for report in reports])))

