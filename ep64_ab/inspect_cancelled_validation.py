import json,pathlib,logging,shlex
from concurrent.futures import ThreadPoolExecutor
from run_pod94_99 import parse_9499_hosts,ssh_connect_host,PYTHON_BIN,CONTAINER_NAME
logging.disable(logging.CRITICAL)
root=pathlib.Path.cwd()/'runs'/'multibs-precision-then-perf'/'3'/'execution'
rows=[]
p=root/'stdout.log'
if p.exists():
 for l in p.read_text(errors='replace').splitlines():
  try:rows.append(json.loads(l))
  except ValueError:pass
print(json.dumps({'saved_completed_phases':rows}))
u,entries=parse_9499_hosts()
code=r'''
import pathlib,json,os
root=pathlib.Path('/mnt/share/megamoe_ep64_integrated_e261/results')
a=sorted(root.glob('compare-bs*'),key=lambda p:p.stat().st_mtime,reverse=True)[:3]
report={'runs':[{'run_dir':str(p),'base_ranks':len(list(p.glob('base-rank*.json'))),'candidate_ranks':len(list(p.glob('candidate-rank*.json'))),'summary':json.loads((p/'summary.json').read_text()) if (p/'summary.json').exists() else None} for p in a],'workers':[]}
for p in pathlib.Path('/proc').glob('[0-9]*'):
 try:
  args=(p/'cmdline').read_bytes().split(b'\0')
  matched=[x.decode('utf-8','replace') for x in args if x.startswith(b'/mnt/share/megamoe_ep64_integrated_e261/results/compare-bs') and x.endswith(b'/compare_worker.py')]
  if matched:report['workers'].append({'pid':int(p.name),'entry':matched[0]})
 except (FileNotFoundError,PermissionError,ProcessLookupError):pass
print(json.dumps(report))
'''
def one(item):
 h,pw=item
 try:
  with ssh_connect_host(h,u,pw,attempts=1) as client:
   stdin,out,err=client.exec_command(shlex.join(['docker','exec',CONTAINER_NAME,PYTHON_BIN,'-c',code]),timeout=30)
   stdin.close();text=out.read(20000).decode('utf-8','replace');rc=out.channel.recv_exit_status()
   return {'host':h,'rc':rc,'state':json.loads(text) if rc==0 else {}}
 except Exception as e:return {'host':h,'query':'UNKNOWN','error_type':type(e).__name__}
with ThreadPoolExecutor(max_workers=8) as pool:report=list(pool.map(one,entries))
print(json.dumps({'nodes':report}))
