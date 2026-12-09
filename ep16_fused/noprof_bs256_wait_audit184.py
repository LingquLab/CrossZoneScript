"""Bounded read-only evidence for the long baseline BS256 graph wait."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import collections,json,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/fixed-graph-noprof-v2')
r=json.loads((root/'receipt.json').read_text());case=next(c for c in r['cases'] if c['variant']=='baseline' and c['batch']==256)
d=root/'baseline-bs256-m512-graph-noprof-v2'
result={'read_only':True,'status':r['status'],'case_status':case['status'],'exit_code':case.get('exit_code'),'logs':{},'workers':[],'device_errors':[]}
for name in ('stdout.log','stderr.log'):
 p=d/name
 if p.exists():
  with p.open('rb') as f:
   f.seek(max(0,p.stat().st_size-120000));text=f.read().decode(errors='replace')
  lines=text.splitlines()
  selected=[l[:500] for l in lines if '[LL ST TRACE]' in l or re.search(r'RuntimeError:|ValueError:|AssertionError:|error code|fault kernel_name|timed out',l)]
  result['logs'][name]={'bytes':p.stat().st_size,'last_trace_or_errors':selected[-10:]}
q=subprocess.run(['ps','-eo','pid=,ppid=,stat=,wchan:32=,comm='],capture_output=True,text=True,timeout=10)
rows={}
for line in q.stdout.splitlines():
 parts=line.split(None,4)
 if len(parts)==5:rows[int(parts[0])]={'pid':int(parts[0]),'ppid':int(parts[1]),'state':parts[2],'wait':parts[3],'comm':parts[4]}
pending=[case.get('pid')];seen=set()
while pending:
 parent=pending.pop()
 for pid,row in rows.items():
  if row['ppid']==parent and pid not in seen:
   seen.add(pid);pending.append(pid)
result['workers']=[rows[p] for p in sorted(seen)][:20]
for pid in sorted(seen):
 for p in list(pathlib.Path('/root/ascend/log/debug/plog').glob(f'plog-{pid}_*.log'))[-1:]:
  with p.open('rb') as f:
   f.seek(max(0,p.stat().st_size-500000));lines=f.read().decode(errors='replace').splitlines()
  hits=[l[:400] for l in lines if '[ERROR]' in l]
  if hits and len(result['device_errors'])<4:result['device_errors'].append({'pid':pid,'file':p.name,'errors':hits[:3]})
result['graph_artifacts']=[{'file':str(p.relative_to(d)),'bytes':p.stat().st_size} for p in d.glob('output/*/case_00000/normal/clock_graph/dispatch/rank_000/**/*.json')][:12]
print(json.dumps(result,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=90)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
