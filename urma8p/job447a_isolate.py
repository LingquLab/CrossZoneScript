# 复核失败阶段，按设备和启动参数校验占卡进程，再独立检查三条路径。
from job447a_port_measure import call, local, ssh, job, subprocess, json, Path
import re

old=local.parent/'ports-20261221T021250Z/hybrid/ports-hybrid-j447-ports-hybrid'
for f in sorted(old.glob('rank*.log')):
    lines=f.read_text(errors='replace')
    print(json.dumps(dict(rank_log=f.name,correctness_pass=bool(re.search(r'"correctness"\s*:\s*"PASS"',lines)),
        timed_begin='timed_begin' in lines,timed_end='timed_end' in lines,
        errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+',lines)[:1])),flush=True)
remote=r'''import os,json,socket,signal,time,subprocess
from pathlib import Path
assert socket.gethostname()=='hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()=='bc07163e-8f78-4e9f-98cc-e064de5c2183'
root=Path('/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z')
def owned_start(pid,rank):
 p=Path('/proc')/str(pid)
 start=(p/'stat').read_text().rsplit(')',1)[1].split()[19]
 args=(p/'cmdline').read_bytes().decode().strip('\0').split('\0')
 if args[1:]==['-u',str(root/'train.py'),str(rank),'3600'] and (p/'cwd').resolve()==root:
  return start
targets=[]
for rank in range(8):
 pid=141071+rank
 try:
  start=owned_start(pid,rank)
  if start and owned_start(pid,rank)==start:
   os.kill(pid,signal.SIGTERM)
   targets.append(pid)
 except (FileNotFoundError,ProcessLookupError):pass
for _ in range(10):
 q=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10)
 if q.returncode==0 and q.stdout.count('No running processes found in NPU')==8:break
 time.sleep(2)
else:raise RuntimeError('8 idle devices not confirmed')
print(json.dumps(dict(idle=8,training_term_sent=len(targets))))'''
r=subprocess.run(ssh+['python3 -'],input=remote,capture_output=True,text=True,timeout=135)
if r.returncode:raise RuntimeError(r.stderr[-400:])
print(json.dumps(json.loads(r.stdout.splitlines()[-1])),flush=True)
for name,weights in [('mesh',[1,0,0]),('clos6',[0,1,0]),('clos2',[0,0,1]),('mixed',[7,6,2])]:
    v,rc=call('j447-isolate-'+name,dict(action='run_smoke',operator_mode='hybrid',weights=weights,
        peer_bytes=134217728,checks=8,warmup=2,iterations=30,batches=1,run_seconds=120,
        chunk_kib=2048,payload_batch=4,require_device_status=True,timeout=180))
    assert v and v.get('weights')==weights and len(v['ranks'])==8
    print(json.dumps(dict(case=name,exit_code=rc,status=v['status'],validated=sum(x['validated'] for x in v['ranks']),
        correctness=sum(any(y.get('correctness')=='PASS' for y in x['records']) for x in v['ranks']),
        timed_begin=sum(any(y.get('phase')=='timed_begin' for y in x['records']) for x in v['ranks']),
        errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+',json.dumps(v['errors']))[:4])),flush=True)
    state,code=call('j447-after-isolate-'+name,dict(action='inspect_device_availability',timeout=45))
    assert not code and state['idle_device_count']==8 and not state['processes']
