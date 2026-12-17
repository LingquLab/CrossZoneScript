"""Reuse the completed CPU build and wait for a free card on its qualified host."""
import argparse,json,os,shlex,shutil,subprocess,time
from pathlib import Path
COMMIT='2029ecf87a64b62839e3ba2303d782c2dfdb8ebc'
KERNEL='2268aa132a7c861d8c91aecd06dea0b9b24ce4fa4c8f1f11a94dedc49392282e'

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'));assert args=={'host':'ep64-63','checks':30}
 saved=Path.cwd()/'rb-meta-probe2';assert saved.is_dir()
 prior=json.loads((saved/'build.stdout').read_text().splitlines()[-1]);assert prior['status']=='PASS' and prior['commit']==COMMIT and prior['kernel_sha256']==KERNEL
 ssh=str(Path(os.environ.get('WINDIR',r'C:\Windows'))/'System32/OpenSSH/ssh.exe')
 def call(command,label,timeout):
  p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','ep64-63',command],capture_output=True,timeout=timeout)
  (saved/(label+'.stdout')).write_bytes(p.stdout);(saved/(label+'.stderr')).write_bytes(p.stderr)
  assert p.returncode==0,dict(phase=label,exit=p.returncode,errors=p.stderr.decode(errors='replace').splitlines()[-5:])
  rows=[]
  for line in p.stdout.decode(errors='replace').splitlines():
   try:rows.append(json.loads(line))
   except ValueError:pass
  assert rows;return rows[-1]
 preflight=r'''
import hashlib,json
from pathlib import Path
r=Path('/tmp/pr3-metadata-probe-20261217-v2')
b=json.loads((r/'build-result.json').read_text());assert b['commit']=='2029ecf87a64b62839e3ba2303d782c2dfdb8ebc'
assert hashlib.sha256((r/'kernel.o').read_bytes()).hexdigest()=='2268aa132a7c861d8c91aecd06dea0b9b24ce4fa4c8f1f11a94dedc49392282e'
assert not (r/'run-started.json').exists() and not (r/'run-result.json').exists(),'Previous run effects unknown; do not replay'
print(json.dumps(dict(status='PASS',cpu_build_reused=True,npu_workload_started=False)))
'''
 prefix='runc --root /run/pr3-portable-state exec deepep-tilexr-pr3 /opt/pr3/venv/bin/python3 -c '
 assert call(prefix+shlex.quote(preflight),'resume-preflight',60)['status']=='PASS'
 idle=r'''
import json,re,subprocess,time
from concurrent.futures import ThreadPoolExecutor
def one(d):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)],capture_output=True,text=True,timeout=12)
  state='unknown'
  if p.returncode==0:
   if re.search(r'Process id\s*:',p.stdout):state='busy'
   elif re.search(r'NPU ID\s*:\s*'+str(d)+r'(?:\s|$)',p.stdout):state='idle'
  h=subprocess.run(['npu-smi','info','-t','health','-i',str(d)],capture_output=True,text=True,timeout=10)
  return dict(device=d,state=state,health_record_only=[x.strip() for x in h.stdout.splitlines() if 'Health Status' in x or 'Error Code' in x][:3])
 except subprocess.TimeoutExpired:return dict(device=d,state='unknown')
with ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(one,range(8)))
print(json.dumps(dict(utc=time.time(),devices=devices)))
'''
 history=saved/'occupancy-auto.json';observations=json.loads(history.read_text()) if history.exists() else []
 last=history if history.exists() else saved/'occupancy.json'
 if last.exists():time.sleep(min(60.,max(0.,last.stat().st_mtime+60-time.time())))
 selected=None
 for index in range(30):
  begin=time.monotonic();observation=call('python3 -c '+shlex.quote(idle),'auto-idle-'+str(len(observations)),40);observations.append(observation)
  history.write_text(json.dumps(observations,indent=2))
  free=[x['device'] for x in observation['devices'] if x['state']=='idle']
  if free:selected=7 if 7 in free else free[0];break
  if index<29:time.sleep(max(0,60-(time.monotonic()-begin)))
 if selected is None:print(json.dumps(dict(status='WAITING_FOR_IDLE',launched=False,cpu_build_reused=True)));return
 guest=(Path(__file__).parent/'guest.py').read_text(encoding='utf-8');compile(guest,'metadata-probe-guest','exec')
 command=shlex.join(['runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3','bash','-c','source "$1"; shift; exec "$@"','metadata-probe','/opt/pr3/runtime.env.sh','/opt/pr3/venv/bin/python3','-c',guest,str(selected),'run'])
 result=call(command,'resume-run',240);assert result['device']==selected and result['status']=='OBSERVED'
 result.update(host='ep64-63',idle_at_launch=True,cpu_build_reused=True,kernel_sha256=KERNEL)
 destination=Path.home()/'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/metadata-visibility-probe-v2';destination.mkdir(parents=True,exist_ok=True)
 (destination/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 (saved/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');result['destination']=str(destination)
 print(json.dumps(result,ensure_ascii=True))
if __name__=='__main__':main()
