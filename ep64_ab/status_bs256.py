import json,logging
from run_pod94_99 import parse_9499_hosts,ssh_exec
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts(); h,pw=entries[0]
code=r'''
import pathlib,json
root=pathlib.Path('/mnt/share/megamoe_ep64_integrated_e261/results')
a=sorted(root.glob('precision-bs256-*'))
if not a:
 print(json.dumps({'result_directory_found':False,'note':'No launched-run directory found; dependency preflight or queued execution may still be pending.'}))
else:
 p=a[-1]; summary=p/'summary.json'
 report={'run_dir':str(p),'rank_results':len(list(p.glob('rank*.json'))),'summary':json.loads(summary.read_text()) if summary.exists() else None,'logs':[]}
 for f in sorted(p.glob('node*.log')):
  with f.open('rb') as h:
   h.seek(max(0,f.stat().st_size-3500)); t=h.read().decode('utf-8','replace')
  errors=[l[:200] for l in t.splitlines() if any(k in l.lower() for k in ['error','failed','traceback','assert','diff='])][-4:]
  report['logs'].append({'node':f.stem,'bytes':f.stat().st_size,'errors':errors})
 print(json.dumps(report))
'''
rc,out,err=ssh_exec(h,u,pw,['python3','-c',code],timeout=30)
assert rc==0 and not err
print(out.strip())
