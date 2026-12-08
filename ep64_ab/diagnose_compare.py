import pathlib,json,logging
from run_pod94_99 import parse_9499_hosts,ssh_exec
logging.disable(logging.CRITICAL)
root=pathlib.Path.cwd().resolve(); rows=[]
for p in (root/'runs'/'compare-bs256'/'2'/'execution').glob('*.log'):
 text=p.read_text(errors='replace')[-5000:]
 rows.append({'file':p.name,'errors':[l[:300] for l in text.splitlines() if any(k in l.lower() for k in ('assert','error','failed','traceback','busy','indeterminate'))][-8:]})
print(json.dumps({'bridge_execution':rows}))
u,entries=parse_9499_hosts();h,pw=entries[0]
code=r'''
import pathlib,json
root=pathlib.Path('/mnt/share/megamoe_ep64_integrated_e261/results'); a=sorted(root.glob('compare-bs256-*')); rows=[]
if a:
 p=a[-1]
 for f in sorted(p.glob('*.log')):
  with f.open('rb') as h:
   h.seek(max(0,f.stat().st_size-6500)); text=h.read().decode('utf-8','replace')
  rows.append({'traceback_tail':text[-3000:] if f.stem in ('base-node00','candidate-node00') else '', 'node':f.stem,'bytes':f.stat().st_size,'errors':[l[:250] for l in text.splitlines() if any(k in l.lower() for k in ('error','exception','assert','failed','traceback','timeout','mismatch'))][-6:]})
 print(json.dumps({'run_dir':str(p),'base_rank_results':len(list(p.glob('base-rank*.json'))),'candidate_rank_results':len(list(p.glob('candidate-rank*.json'))),'logs':rows}))
else: print(json.dumps({'run_directory_found':False}))
'''
rc,out,err=ssh_exec(h,u,pw,['python3','-c',code],timeout=40)
assert rc==0
print(out.strip())
