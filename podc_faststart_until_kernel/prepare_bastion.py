"""Verify existing 64P fast-start artifacts and deploy only a separate test harness."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,subprocess
ROOT=Path(__file__).parent
COMMIT='6ed077d7fc75c46ca328fd1b08f9997caa4ca719'
ARTIFACT_ROOT='/home/hzy/test-runs/pr43-faststart-6ed077d-64p-retry-20261213'
HOSTS=['7.248.102.'+str(i) for i in range(57,65)]

def command(argv,timeout):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
 assert p.returncode==0,p.stderr[-2200:]
 return p.stdout

def main():
 state=dict(stage='offline_verification',pass_=False,commit=COMMIT,world=64,batch_sizes=[256,512,1024],source_modified=False,npu_initialized=False,occupancy_checked=False,reused_artifacts=ARTIFACT_ROOT)
 try:
  names=['worker.py','launch.py','lease.py','occupancy.py','ownership_guard.py','measurement_finished.py','verify_server.py','cache_tools.py','profile_analysis.py','native_profile.py','pid_evidence.py','deploy_host.py']
  cfg=dict(commits={'faststart':COMMIT},script_hashes={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in names})
  (ROOT/'deployment-input.json').write_text(json.dumps(cfg,indent=2))
  def one(host):
   try:
    command(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'mkdir -p '+str(ROOT)],20)
    command(['scp','-o','BatchMode=yes','-o','ConnectTimeout=8',*[str(ROOT/n) for n in names+['deployment-input.json']],'root@'+host+':'+str(ROOT)+'/'],45)
    r=json.loads(command(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 '+str(ROOT/'deploy_host.py')],160))
    return dict(host=host,**r)
   except Exception as e:return dict(host=host,pass_=False,error_type=type(e).__name__,error=str(e)[-2300:])
  with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,HOSTS))
  deployment=dict(stage='podc_faststart_64p_offline_deployment_verified',pass_=all(n['pass_'] for n in nodes),commits=cfg['commits'],nodes=nodes,npu_initialized=False,resources_reserved=False)
  (ROOT/'deployment-state.json').write_text(json.dumps(deployment,indent=2));state['deployment']=deployment
  assert deployment['pass_'],'Existing 64P source/cache verification failed'
  state.update(stage='podc_faststart_64p_offline_ready',pass_=True)
 except Exception as e:state.update(error_type=type(e).__name__,error=str(e)[-2200:])
 state['observed_at_utc']=datetime.now(timezone.utc).isoformat()
 (ROOT/'offline-state.json').write_text(json.dumps(state,indent=2));print(json.dumps(state));return 0 if state['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
