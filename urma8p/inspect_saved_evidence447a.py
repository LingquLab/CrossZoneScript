# Copyright (c) 2026 TileXR Project.
# 只读汇总绿区已保存的旧端口样本、首错误和官方带宽公式；不重新运行测试。
import argparse
import json
from pathlib import Path
import re
import statistics

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['job_id']=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5'
base=Path('D:/work/TileXR-results')/args['job_id']/'allgather-20261221T020620Z'
formula=base/'official-allgather/bandwidth-formulas.json'
values=json.loads(formula.read_text(encoding='utf-8'))
print(json.dumps(dict(stage='saved_allgather_bandwidth_formula',entries=values[:7])),flush=True)
old=base/'old-b842-evidence/ports-fullmesh-jb842-ports-fullmesh'
report=json.loads((old/'summary.json').read_text(encoding='utf-8'))
samples=report.get('samples',[]);valid=[r for r in samples if r.get('active_window')]
result=dict(stage='saved_old_fullmesh_sample_analysis',original_status=report['status'],sample_count=len(samples),valid_samples=len(valid),
            unique_endpoints=len({(r['device'],r['udie'],r['port']) for r in valid}),metric=report.get('unit'))
if valid:
 result['sampling_elapsed_seconds']=max(r['end_monotonic'] for r in valid)-min(r['start_monotonic'] for r in valid)
 result['query_duration_seconds_median']=statistics.median(r['end_monotonic']-r['start_monotonic'] for r in valid)
 result['query_duration_seconds_max']=max(r['end_monotonic']-r['start_monotonic'] for r in valid)
 result['TX_MBps']=dict(min=min(r['TX'] for r in valid),median=statistics.median(r['TX'] for r in valid),max=max(r['TX'] for r in valid))
 result['RX_MBps']=dict(min=min(r['RX'] for r in valid),median=statistics.median(r['RX'] for r in valid),max=max(r['RX'] for r in valid))
errors=[]
for path in old.rglob('*'):
 if not path.is_file() or path.stat().st_size>4*1024*1024:continue
 if not ('plog' in path.parts or re.fullmatch(r'rank[0-7]\.log',path.name)):continue
 for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
  if ' FAIL ' in line or re.search(r'\[(ERROR|FATAL)\]',line):
   errors.append(dict(file=path.name,excerpt=line[:650]))
result['first_errors']=errors[:8]
print(json.dumps(result),flush=True)
