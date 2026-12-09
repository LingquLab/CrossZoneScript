import subprocess
from transport import find_ssh
REMOTE=r'''
import collections,csv,json,pathlib
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
old=root/'baseline-bs128-m512-v1';new=root/'fixed-compare-v2/baseline-bs128-m512-fixed-v2'
a=json.loads((old/'command.json').read_text());b=json.loads((new/'command.json').read_text())
r={'read_only':True,'argv_diff':[{'index':i,'old':x,'new':y} for i,(x,y) in enumerate(zip(a['argv'],b['argv'])) if x!=y], 'exports_diff':{k:[a['exports'].get(k),b['exports'].get(k)] for k in a['exports'].keys()|b['exports'].keys() if a['exports'].get(k)!=b['exports'].get(k)},'traces':[]}
for label,d in [('failed',new),('passed',old)]:
 rank=next(d.glob('output/*/case_00000/normal/clock_graph/dispatch/rank_005/replay_00'))
 p=next(rank.rglob('trace_view.json'));data=json.loads(p.read_text());events=data.get('traceEvents',[]) if isinstance(data,dict) else data
 names=collections.Counter(e.get('name','') for e in events if isinstance(e,dict) and any(s in e.get('name','').lower() for s in ['replay','model','synchron','graph']))
 r['traces'].append({'label':label,'graph_api_names':names.most_common(25)})
 for p in list(rank.rglob('task_time.csv'))[:1]:
  with p.open(encoding='utf-8-sig',newline='') as f:
   reader=csv.DictReader(f);rows=list(reader)
  r['traces'][-1]['task_fields']=reader.fieldnames;r['traces'][-1]['task_rows']=len(rows);r['traces'][-1]['task_examples']=rows[:2]
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=60)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
