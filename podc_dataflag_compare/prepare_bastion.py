"""Offline build first, then sequential verified deployment to avoid shared-path writers."""
from pathlib import Path
from datetime import datetime,timezone
import hashlib,json,subprocess,shlex
from constants import COMMITS,HOSTS,CANN
ROOT=Path(__file__).parent

def command(argv,timeout):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout);assert p.returncode==0,p.stderr[-2000:];return p.stdout

def sync(host,names):
 budget_file=ROOT/'deployment-input.json'
 unpacked=json.loads(budget_file.read_text()).get('unpacked_bytes',0) if budget_file.is_file() else 0
 required=sum((ROOT/n).stat().st_size for n in names)*2+unpacked*2+256*1024*1024
 storage='import os; s=os.statvfs("/home/hzy"); assert not s.f_flag&os.ST_RDONLY; assert s.f_bavail*s.f_frsize>='+str(required)+',"Insufficient original test storage; required bytes: '+str(required)+'";print("SPACE_OK")'
 command(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -c '+shlex.quote(storage)],20)
 expected={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in names}
 probe='import pathlib,hashlib,json; root=pathlib.Path('+repr(str(ROOT))+');expected='+repr(expected)+'\nprint(json.dumps([n for n,d in expected.items() if not (root/n).is_file() or hashlib.sha256((root/n).read_bytes()).hexdigest()!=d]))'
 result=command(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -c '+__import__('shlex').quote(probe)],30)
 missing=json.loads(result)
 if missing:
  command(['ssh','-T','-o','BatchMode=yes','root@'+host,'mkdir -p '+str(ROOT)],20)
  command(['scp','-o','BatchMode=yes',*[str(ROOT/n) for n in missing],'root@'+host+':'+str(ROOT)+'/'],100)


def main():
 state=dict(stage='offline_build',pass_=False,commits=COMMITS,world=64,batch_sizes=[256,512,1024],source_modified=False,npu_initialized=False,occupancy_checked=False)
 try:
  build_files=['constants.py','build_server.py','offline_cache.py','cache_tools.py','native_key.py','dataflag-source.tar.gz']
  sync(HOSTS[0],build_files)
  host_code='''import pathlib,hashlib,json,subprocess,shlex
root=pathlib.Path(ROOT_VALUE);names=NAMES_VALUE
subprocess.run(['docker','exec','deepep_test','mkdir','-p',str(root)],check=True,capture_output=True)
for name in names:
 p=root/name;digest=hashlib.sha256(p.read_bytes()).hexdigest();probe='import pathlib,hashlib;p=pathlib.Path('+repr(str(p))+');print(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "missing")'
 q=subprocess.run(['docker','exec','deepep_test','python3','-B','-c',probe],capture_output=True,text=True,timeout=20);assert q.returncode==0
 if q.stdout.strip()!=digest:subprocess.run(['docker','cp',str(p),'deepep_test:'+str(p)],check=True,capture_output=True,timeout=60)
cmd='. CANN_VALUE/set_env.sh >/dev/null 2>&1 && exec python3 -B '+str(root/'build_server.py')
p=subprocess.run(['docker','exec','deepep_test','bash','-c',cmd],capture_output=True,text=True,timeout=2000)
assert p.stdout.strip(),'Build exited before saved summary: '+p.stderr[-800:]
print(p.stdout.strip())
'''.replace('ROOT_VALUE',repr(str(ROOT))).replace('NAMES_VALUE',repr(build_files)).replace('CANN_VALUE',CANN)
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+HOSTS[0],'python3 -B -'],input=host_code,capture_output=True,text=True,timeout=2100)
  assert p.returncode==0,p.stderr[-1000:];build=json.loads(p.stdout);state['build']=build;assert build['pass_'],'Offline build failed'
  archive_branches=[r['branch'] for r in build['branches'] if r.get('archive_sha256')]
  for branch in archive_branches:
   archive=ROOT/(branch+'-prepared.tar.gz')
   if not archive.is_file():
    probe='import pathlib,hashlib,subprocess;p=pathlib.Path('+repr(str(archive))+');expected='+repr(build['branches'][list(COMMITS).index(branch)]['archive_sha256'])+'\nif not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=expected:subprocess.run(["docker","cp","deepep_test:"+str(p),str(p)],check=True,capture_output=True)\nprint("READY")'
    command(['ssh','-T','-o','BatchMode=yes','root@'+HOSTS[0],'python3 -B -c '+__import__('shlex').quote(probe)],60)
    command(['scp','-o','BatchMode=yes','root@'+HOSTS[0]+':'+str(archive),str(archive)],100)
  scripts=['constants.py','controller.py','retry_bastion.py','lease.py','launch.py','worker.py','measurement_finished.py','pid_evidence.py','occupancy.py','ownership_guard.py','failure_kind.py','verify_server.py','cache_tools.py','extract_prepared.py','deploy_host.py']
  cfg=dict(unpacked_bytes=sum(r.get('unpacked_bytes',0) for r in build['branches']),commits=COMMITS,builds={r['branch']:r for r in build['branches']},script_hashes={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in scripts})
  (ROOT/'deployment-input.json').write_text(json.dumps(cfg,indent=2));nodes=[];state['stage']='offline_deployment'
  for host in HOSTS:
   sync(host,scripts+['deployment-input.json']+[branch+'-prepared.tar.gz' for branch in archive_branches])
   result=json.loads(command(['ssh','-T','-o','BatchMode=yes','root@'+host,'python3 -B '+str(ROOT/'deploy_host.py')],240));nodes.append(dict(endpoint=host,**result))
  deployment=dict(stage='dataflag64_two_branch_offline_verified',pass_=all(n['pass_'] for n in nodes),commits=COMMITS,nodes=nodes,npu_initialized=False)
  (ROOT/'deployment-state.json').write_text(json.dumps(deployment,indent=2));state.update(stage='offline_ready',pass_=True,deployment=deployment)
 except Exception as exc:state.update(error_type=type(exc).__name__,error=str(exc)[-2000:])
 state['observed_at_utc']=datetime.now(timezone.utc).isoformat();(ROOT/'offline-state.json').write_text(json.dumps(state,indent=2))
 exported=json.loads(json.dumps(state))
 for b in exported.get('build',{}).get('branches',[]):b.pop('prepared_cache',None)
 print(json.dumps(exported));return 0 if state['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
