import json, logging, shlex
from run_pod94_99 import parse_9499_hosts, ctr_exec, AGGREGATE_PY, PYTHON_BIN
logging.disable(logging.CRITICAL)
remote = r'''
import pathlib, json, subprocess, sys
root=pathlib.Path('/mnt/share/megamoe_ep64_v10/results')
tags=['v10-t0-all6-36e6c7c','v10-t0-small-urma-36e6c7c','base-t0-all6-c69b0da']
reports=[]
for tagdir in sorted(root.iterdir()):
 if tagdir.name not in tags and not tagdir.name.startswith('v10-t1-'): continue
 for d in sorted(tagdir.glob('megamoe_ep64_*'))[-2:]:
  timer=1 if 'timer1_' in d.name else 0
  bs=[32,64,128] if 'small' in tagdir.name else [32,64,128,256,512,1024]
  p=subprocess.run([sys.executable,'-c',sys.argv[1],str(d),str(timer),json.dumps(bs),'8'],capture_output=True,text=True,timeout=35)
  item={'run':str(d),'aggregation_rc':p.returncode}
  if p.returncode==0: item['metrics']=json.loads(p.stdout)
  logs=[]
  for f in sorted(d.glob('node*.log'))[:8]:
   with f.open('rb') as h:
    h.seek(max(0,f.stat().st_size-5000)); tail=h.read().decode('utf-8','replace')
   errors=[s[:220] for s in tail.splitlines() if any(k in s.lower() for k in ['error','exception','traceback','failed','timeout'])][-4:]
   logs.append({'node':f.stem,'bytes':f.stat().st_size,'errors':errors})
  item['logs']=logs
  reports.append(item)
print(json.dumps({'saved_results':reports}))
'''
u,entries=parse_9499_hosts()
h,pw=entries[0]
rc,out,err=ctr_exec(h,u,pw,shlex.join([PYTHON_BIN,'-c',remote,AGGREGATE_PY]),timeout=180)
assert rc==0, 'read_saved_results failed'
assert len(out.encode())<60000, 'summary too large'
print(out.strip())
