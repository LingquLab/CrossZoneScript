"""Inspect saved audit round numbering and model coefficients without starting kernels."""
import collections
import json
from pathlib import Path
import re

CASE=Path('/root/ubx-ep16-urma-ccfe74629aad/bs512-full-rdma31.5-2')
assert (CASE/'task-launch-audit-summary.json').is_file()
tasks=[];models=[];workers=[]
for rank in range(16):
    directory=CASE/f'rank{rank}'
    rows=[json.loads(line) for line in (directory/'task-launches.jsonl').read_text().splitlines()]
    tasks.append({'rank':rank,'rows':[[row['round'],row['stage'],row['stream_id'],row['task_id']] for row in rows],
                  'task_ids_unique':len({(row['stream_id'],row['task_id']) for row in rows})==len(rows)})
    model=json.loads((directory/'clock.json').read_text())
    model['offset_us']=model['offset']*1e6/model['frequency'];model['rate_ppm']=model['rate']*1e6
    models.append(model)
    lines=(directory/'worker.log').read_text(errors='replace').splitlines()
    errors=[line[:240] for line in lines if re.search(r'clock|failed|timeout|ERROR',line,re.I)]
    workers.append({'rank':rank,'last_errors':errors[-2:]})
api=[]
for header in (Path('/usr/local/Ascend/cann-9.3.0/include/experiment/runtime/runtime/base.h'),
               Path('/usr/local/Ascend/cann-9.3.0/pkg_inc/runtime/rt_external_base.h')):
    lines=header.read_text(errors='replace').splitlines()
    for index,line in enumerate(lines):
        if 'rtGetTaskIdAndStreamID(' in line:api.append({'path':str(header),'context':lines[max(0,index-7):index+1]})
print(json.dumps({'saved_only':True,'evidence':str(CASE),'task_columns':['round','stage','stream_id','task_id'],
                  'tasks':tasks,'clock_models':models,'workers':workers,'api_context':api},separators=(',',':')))
