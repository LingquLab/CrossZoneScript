import json,pathlib,logging
from run_pod94_99 import parse_9499_hosts,ssh_exec
logging.disable(logging.CRITICAL)
root=pathlib.Path.cwd()/'runs'/'multibs-precision-then-perf'/'4'/'execution'
report={'completed_phases':[],'execution_errors':[]}
p=root/'stdout.log'
if p.exists():
 for line in p.read_text(errors='replace').splitlines():
  try: report['completed_phases'].append(json.loads(line))
  except ValueError: pass
p=root/'stderr.log'
if p.exists():
 text=p.read_text(errors='replace')[-6000:]
 report['execution_errors']=[l[:400] for l in text.splitlines() if any(k in l.lower() for k in ('assert','error','traceback','failed','busy','indeterminate'))][-10:]
print(json.dumps(report))
u,entries=parse_9499_hosts();h,pw=entries[0]
code=r'''
import pathlib,json
root=pathlib.Path('/mnt/share/megamoe_ep64_integrated_e261/results')
a=sorted(root.glob('compare-bs*'),key=lambda p:p.stat().st_mtime,reverse=True)[:2]
reports=[]
for p in a:
 r={'run_dir':str(p),'base_ranks':len(list(p.glob('base-rank*.json'))),'candidate_ranks':len(list(p.glob('candidate-rank*.json'))),'logs':[]}
 for f in sorted(p.glob('*.log')):
  with f.open('rb') as h:
   h.seek(max(0,f.stat().st_size-6500));t=h.read().decode('utf-8','replace')
  errors=[l[:500] for l in t.splitlines() if any(k in l.lower() for k in ('error','assert','failed','timeout','mismatch','exception'))][-4:]
  if errors:r['logs'].append({'node':f.stem,'errors':errors})
  if f.stem in ('base-node00','candidate-node00','base-default-resume-node00','candidate-default-resume-node00') and errors:r['traceback_'+f.stem]=t[-3200:]
 reports.append(r)
print(json.dumps({'latest_runs':reports}))
'''
rc,out,err=ssh_exec(h,u,pw,['python3','-c',code],timeout=40)
assert rc==0
print(out.strip())
