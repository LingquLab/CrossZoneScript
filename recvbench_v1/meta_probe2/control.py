"""Pinned compile, fresh single-card idle gate, one probe and saved observations."""
import argparse,hashlib,json,os,shlex,shutil,subprocess,time
from pathlib import Path
COMMIT='2029ecf87a64b62839e3ba2303d782c2dfdb8ebc'
BRANCH='codex/pr3-recv-block-vector-pipeline-20261217'

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'));assert args=={'host':'ep64-63','device':7}
 saved=Path.cwd()/'rb-meta-probe2';saved.mkdir(exist_ok=True)
 git=shutil.which('git');assert git
 repo=saved/'project'
 if not repo.exists():
  subprocess.run([git,'-c','core.longpaths=true','init',str(repo)],capture_output=True,check=True)
  subprocess.run([git,'-C',str(repo),'remote','add','origin','https://github.com/LingquLab/DeepGEMM-Ascend.git'],capture_output=True,check=True)
 fetch=subprocess.run([git,'-c','core.longpaths=true','-C',str(repo),'fetch','--depth=1','origin','refs/heads/'+BRANCH],capture_output=True,timeout=120)
 (saved/'fetch.stderr').write_bytes(fetch.stderr);assert fetch.returncode==0
 head=subprocess.run([git,'-C',str(repo),'rev-parse','FETCH_HEAD'],capture_output=True,check=True).stdout.decode().strip();assert head==COMMIT
 files=['tests/recv_block_bench/'+name for name in ('metadata_visibility_probe.asc','metadata_visibility_probe.cpp','metadata_visibility_probe.hpp','readiness_probe.hpp')]
 archive=subprocess.run([git,'-c','core.longpaths=true','-C',str(repo),'archive',COMMIT,*files],capture_output=True,timeout=30);assert archive.returncode==0
 (saved/'sources.tar').write_bytes(archive.stdout)
 native=Path(os.environ.get('WINDIR',r'C:\Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(native) if native.is_file() else shutil.which('ssh');assert ssh
 guest=(Path(__file__).parent/'guest.py').read_text(encoding='utf-8');compile(guest,'probe-guest','exec')
 def call(command,label,timeout,payload=None):
  p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10','ep64-63',command],input=payload,capture_output=True,timeout=timeout)
  (saved/(label+'.stdout')).write_bytes(p.stdout);(saved/(label+'.stderr')).write_bytes(p.stderr)
  (saved/(label+'-execution.json')).write_text(json.dumps(dict(exit=p.returncode)))
  assert p.returncode==0,dict(phase=label,exit=p.returncode,errors=p.stderr.decode(errors='replace').splitlines()[-5:])
  records=[]
  for line in p.stdout.decode(errors='replace').splitlines():
   try:records.append(json.loads(line))
   except ValueError:pass
  assert records;return records[-1]
 def command(action):return shlex.join(['runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3','bash','-c','source "$1"; shift; exec "$@"','metadata-probe','/opt/pr3/runtime.env.sh','/opt/pr3/venv/bin/python3','-c',guest,*(['7'] if action=='run' else []),action])
 build=call(command('build'),'build',800,archive.stdout);assert build['status']=='PASS' and not build['npu_workload_started']
 idle="""import json,re,subprocess
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','7'],capture_output=True,text=True,timeout=12)
s='unknown'
if p.returncode==0:
 if re.search(r'Process id\\s*:',p.stdout):s='busy'
 elif re.search(r'NPU ID\\s*:\\s*7(?:\\s|$)',p.stdout):s='idle'
h=subprocess.run(['npu-smi','info','-t','health','-i','7'],capture_output=True,text=True,timeout=12)
print(json.dumps(dict(state=s,health_record_only=[x.strip() for x in h.stdout.splitlines() if 'Health Status' in x or 'Error Code' in x][:3])))
"""
 observations=[]
 for index in range(4):
  begin=time.monotonic();observation=call('python3 -c '+shlex.quote(idle),'idle-'+str(index),35);observations.append(observation)
  (saved/'occupancy.json').write_text(json.dumps(observations,indent=2))
  if observation['state']=='idle':break
  if index==3:print(json.dumps(dict(status='WAITING_FOR_IDLE',launched=False,build=build)));return
  time.sleep(max(0,60-(time.monotonic()-begin)))
 result=call(command('run'),'run',240)
 result.update(host='ep64-63',device=7,idle_at_launch=True,kernel_sha256=build['kernel_sha256'])
 destination=Path.home()/'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/metadata-visibility-probe-v2'
 destination.mkdir(parents=True,exist_ok=True)
 (destination/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 (saved/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');result['destination']=str(destination)
 print(json.dumps(result,ensure_ascii=True))
if __name__=='__main__':main()
