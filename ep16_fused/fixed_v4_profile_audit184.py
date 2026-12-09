"""Read bounded profiler evidence from the failed clean fixed kernel run."""
import subprocess
from transport import find_ssh
REMOTE = r'''
import collections,csv,json,pathlib,re
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
failed=root/'fixed-compare-v4/candidate-bs128-m512-fixed-v4'
passed=root/'candidate-bs128-m512-rdmaraw-v5'
result={'read_only':True,'profiles':[],'command_differences':{}}
a=json.loads((passed/'command.json').read_text());b=json.loads((failed/'command.json').read_text())
result['command_differences']={'argv':[{'i':i,'passed':x,'failed':y} for i,(x,y) in enumerate(zip(a['argv'],b['argv'])) if x!=y], 'exports':{k:[a['exports'].get(k),b['exports'].get(k)] for k in a['exports'].keys()|b['exports'].keys() if a['exports'].get(k)!=b['exports'].get(k)}}
for label,d in [('failed_clean',failed),('passed_instrumented',passed)]:
 entry={'label':label,'ranks':[],'detail':{}}
 for rank in sorted(d.glob('output/*/case_00000/normal/clock_graph/dispatch/rank_*/replay_00')):
  names=collections.Counter()
  for p in rank.rglob('kernel_details.csv'):
   with p.open(encoding='utf-8-sig',newline='') as f:
    names.update(row.get('Name',row.get('Op Name','')) for row in csv.DictReader(f))
  entry['ranks'].append({'rank':rank.parent.name,'kernel_names':names.most_common(8)})
  if rank.parent.name!='rank_011':continue
  detail=entry['detail']
  for p in list(rank.rglob('task_time.csv'))[:1]:
   with p.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
   detail['task_rows']=len(rows)
   detail['task_types']=collections.Counter(row.get('kernel_type') for row in rows)
  for p in list(rank.rglob('trace_view.json'))[:1]:
   data=json.loads(p.read_text());events=data.get('traceEvents',[]) if isinstance(data,dict) else data
   detail['graph_events']=[{k:e.get(k) for k in ('name','ts','dur','cat')} for e in events if isinstance(e,dict) and any(t in e.get('name','').lower() for t in ('model_execute','model_wait','graph','replay'))][:20]
  logs=[]
  for p in rank.rglob('*.log'):
   if p.stat().st_size>2000000:continue
   hits=[re.sub(r'[\x00-\x08\x0b-\x1f]','',line)[:350] for line in p.read_text(errors='replace').splitlines() if re.search(r'\b(error|fail|failed|drop|lost|overflow|timeout)\b',line,re.I)]
   if hits:logs.append({'file':p.name,'hits':hits[:4]})
  detail['log_findings']=logs[:8]
 result['profiles'].append(entry)
print(json.dumps(result,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=90)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
