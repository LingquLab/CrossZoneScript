"""Describe observed instability using a declared threshold and small sample size."""
from settings import load_request,evidence_dir
import json,statistics
args,config=load_request();e=evidence_dir(config)
for case in args['cases']:
 summary=json.loads((e/'cases'/(case['label']+'-summary.json')).read_text());assert summary['status']=='PASS'
 rows=[]
 for item in summary['timing']:
  fields=item['plan'].split(',');first,gap=int(fields[2]),int(fields[3]);period=first+3*gap
  tolerance=max(50,period*.02);wall=item['max_rank_wall_us']
  rows.append(dict(plan=item['plan'],split_copy=int(fields[5]),period_us=period,tolerance_us=tolerance,slow_batches=sum(w>period+tolerance for w in wall),total_batches=len(wall),median_wall_us=statistics.median(wall),max_wall_us=max(wall)))
 result=dict(label=case['label'],rows=rows,speed=summary['speed'],scope='Observed short-batch instability count only; threshold wall>P+max(50us,2%P), not an estimated population failure probability. OFF output/probe/Check validation succeeded.')
 (e/(case['label']+'-instability.json')).write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
