"""Check ma-0 occupancy under advisory locks, then deploy and CPU-build there."""
from pathlib import Path
import json,subprocess,runpy

remote=r'''import os,fcntl,subprocess,json
fds=[];result=[]
try:
 for path in ['/tmp/tilexr-ccu-host.lock']+['/tmp/shmem-benchmark-npu-locks/npu-%d.lock'%i for i in range(8)]:
  fd=os.open(path,os.O_RDWR);fds.append(fd)
  fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
 for device in range(8):
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=20)
  result.append({'device':device,'queryExitCode':p.returncode,'idle':p.returncode==0 and 'No process in device.' in p.stdout})
 print(json.dumps({'host':'ma-0','devices':result,'allIdle':all(x['idle'] for x in result),'deviceTestsRun':False}))
 if not all(x['idle'] for x in result):raise SystemExit(2)
finally:
 for fd in reversed(fds):os.close(fd)
'''
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','ma-0','python3','-'],input=remote,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=190)
stage=Path('D:/cross_zone/pr252-b12d6fac');stage.mkdir(parents=True,exist_ok=True)
(stage/'ma0-before-build-occupancy.json').write_text(p.stdout,encoding='utf-8')
if p.returncode:
 print(json.dumps({'host':'ma-0','precheckExitCode':p.returncode,'summary':p.stdout[-2500:],'deploymentStarted':False}));raise SystemExit(p.returncode)
print(p.stdout.strip(),flush=True)
runpy.run_path(str(Path(__file__).with_name('deploy_build.py')),run_name='__main__')
