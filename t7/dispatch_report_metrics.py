"""Read retained per-condition P50 metrics for the mixed-revision Dispatch report."""
import json
from concurrent.futures import ThreadPoolExecutor

from connection import connect, execute, inputs
from dispatch_run import ROOT


NODE = r"""
import hashlib
import json
import math
import statistics
import sys
from dataclasses import asdict
from pathlib import Path

root = Path(sys.argv[1])
idx = int(sys.argv[2])
sys.path.insert(0, str(root/'src/tools/urma_coalesce_bench'))
from run_dispatch_nightly import build_matrix

phases = (('ratio_bs32_128','results-complete',378),('pure_bs256_1024','results-complete',54),
          ('mem_split','candidate-df20b3b2223e/results',96))
ledgers = []
report = {}
for phase, source, expected in phases:
    cases = build_matrix(phase)
    assert len({c.name for c in cases}) == len(cases) == expected
    metrics = []
    for c in cases:
        directory = root/source/phase/c.name
        receipt = json.loads((directory/f'node{idx}.json').read_text())
        if receipt.get('passed') is not True or receipt['name'] != c.name:
            raise RuntimeError('Missing node pass: '+phase+' '+str(idx))
        if idx:
            continue
        r = json.loads((directory/'result.json').read_text())
        assert r['case']==asdict(c) and (r['world'],r['warmup'],r['samples'],r['bandwidth_divisor'])==(64,5,5,64)
        assert r['alignment']=='sleep_at_same_stream' and len(r['rounds'])==5
        times = []
        for sample in r['rounds']:
            us = sample['rank_us']
            assert len(us)==64 and all(math.isfinite(x) and x>0 for x in us)
            times.append(max(us))
        t = statistics.median(times)
        bw = r['bandwidth_gb_s_per_rank']['total']['p50']
        assert math.isclose(t,r['slowest_rank_us']['p50'],rel_tol=1e-8)
        payload = r['payload_bytes']
        mem = r['clos_transport_bytes']['mem'] + r['mesh_transport_bytes']['mem']
        ledger = [payload['total'],payload['fullmesh'],mem]
        assert payload['total'] == payload['clos']+payload['fullmesh'] and 0 <= mem <= payload['total']
        assert math.isclose(bw,payload['total']/(64*1000*t),rel_tol=1e-7)
        if ledger not in ledgers:
            ledgers.append(ledger)
        metrics.append([t,round(bw,6),ledgers.index(ledger)])
    names = '\n'.join(c.name for c in cases).encode()
    record = {'verified':expected,'names_sha256':hashlib.sha256(names).hexdigest()}
    if idx==0:
        record['metrics']=metrics
    report[phase] = record
print('T7 '+json.dumps({'phases':report,'payload_ledgers':ledgers},separators=(',',':')))
"""


def main():
    args,nodes=inputs()
    with connect(args) as client:
        client.get_transport().set_keepalive(20)
        def read(item):
            idx,node=item
            result=execute(client,node,["python3","-B","-",ROOT,str(idx)],data=NODE.encode(),timeout=180)
            return json.loads(result[-1])
        with ThreadPoolExecutor(max_workers=4) as pool:
            records=list(pool.map(read,enumerate(nodes)))
    report=records[0]
    for phase,metrics in report["phases"].items():
        for node in records:
            p=node["phases"][phase]
            assert (p["names_sha256"],p["verified"])==(metrics["names_sha256"],len(metrics["metrics"]))
    report["nodes_verified"]=len(nodes)
    report["metric_columns"]=["slowest_rank_us_p50","total_GB_s_per_rank_p50","payload_ledger_index"]
    report["ledger_columns"]=["total_bytes","fullmesh_bytes","mem_bytes"]
    print(json.dumps(report,separators=(',',':')))


if __name__=="__main__":
    main()
