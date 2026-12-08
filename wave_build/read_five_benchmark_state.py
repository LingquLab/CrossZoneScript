"""Read only: saved benchmark status and owned PID existence; never replay."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
from pathlib import Path
import json
root=Path(ROOT);p=root/'benchmark-receipt.json'
if not p.is_file():
 print(json.dumps(dict(root=str(root),status='NO_BENCHMARK_RECEIPT',read_only=True,device_launch=False)));raise SystemExit(0)
d=json.loads(p.read_text());active=d.get('active')
if active and isinstance(active.get('pid'),int):
 proc=Path('/proc')/str(active['pid']);active['process_exists']=proc.exists()
 try:active['references_root']=str(root).encode() in (proc/'cmdline').read_bytes()
 except OSError:active['references_root']=False
for value in d.get('correctness',{}).values():
 errors=[v for v in value.pop('model_errors',[]) if v]
 if errors:
  value['max_abs']=max(v['max_abs'] for v in errors)
  value['max_relative']=max(v['max_relative_nonzero'] for v in errors)
d['read_only']=True;d['test_reexecuted']=False
print(json.dumps(d,separators=(',',':')))
'''
def read(pair):
 host,bs=pair;root='/root/deepep-build-validation/ep16-five-bench-f2d2240-host'+host.rsplit('.',1)[1]+'-bs'+str(bs)+'-v1'
 q=subprocess.run([*find_ssh(host),'python3 -'],input='ROOT='+repr(root)+'\n'+CODE,capture_output=True,text=True,timeout=60)
 assert q.returncode==0,'Saved benchmark query failed'
 d=json.loads(q.stdout);d.setdefault('host',host);d.setdefault('bs',bs);return d
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(read,[('90.90.93.81',128),('90.90.93.79',256),('90.90.93.188',512)]))
text=json.dumps(dict(read_only=True,test_reexecuted=False,environments=rows),separators=(',',':'));assert len(text.encode())<24000
print(text)
