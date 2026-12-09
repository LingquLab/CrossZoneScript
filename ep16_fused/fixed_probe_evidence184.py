"""Inspect completed fixed probe, anomalous samples, and NPU occupancy."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/candidate-bs128-m512-rdmaraw-v5')
name=root.name
r={'read_only':True}
p=root/'output'/name/'summary.json'
if p.exists():
 d=json.loads(p.read_text());r['summary']={k:d.get(k) for k in ['status','world_size','case_count','result_count']}
 r['results']=[{'correctness':x.get('correctness'),'clock_acceptance':x.get('clock_alignment',{}).get('acceptance')} for x in d.get('results',[])]
pattern=re.compile(r'EP16_RDMA_RAW rank=(\d+) core=(\d+) peer=(\d+) slot=(\d+) st=(\d+) ss=(\d+) sv=(\d+) dt=(\d+) ds=(\d+) dv=(\d+)')
bad=[]
for f in ['stdout.log','stderr.log']:
 for line in (root/f).read_text(errors='replace').splitlines():
  for m in pattern.finditer(line):
   v=list(map(int,m.groups()));rank,core,peer,slot,st,ss,sv,dt,ds,dv=v
   if (st,ss,sv)!=(dt,ds,dv) or ss!=rank or sv!=1 or st>=128:
    bad.append({'fields':v,'line_chars':len(line),'raw':line[max(0,m.start()-50):m.end()+50]})
r['bad_samples']=bad[:16]
r['devices']=[];pids=set()
for i in range(16):
 q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],text=True,capture_output=True,timeout=15)
 ids=sorted(set(re.findall(r'Process id\s*:\s*(\d+)',q.stdout)));pids.update(ids)
 r['devices'].append({'id':i,'rc':q.returncode,'pids':ids})
r['processes']=[]
for pid in sorted(pids):
 q=subprocess.run(['ps','-p',pid,'-o','pid=,ppid=,stat=,etime=,comm='],text=True,capture_output=True,timeout=5)
 r['processes'].append(q.stdout.strip())
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=180)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
