"""Fan out completed archives and prepared commands; no resource reservation."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import hashlib,json,pathlib,subprocess
ROOT=pathlib.Path(__file__).parent
HOSTS=['7.248.102.'+str(n) for n in range(65,69)]

def command(argv,timeout=60):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
 assert p.returncode==0,p.stderr[-2200:];return p.stdout

def main():
 cfg=json.loads((ROOT/'deployment-input.json').read_text())
 for row in cfg['builds']:
  p=ROOT/(row['branch']+'-prepared.tar.gz')
  command(['ssh','-o','BatchMode=yes','root@'+HOSTS[0],'docker cp openeuler-vllm-ascend-26.3.0.B063:'+str(p)+' '+str(p)])
  command(['scp','-o','BatchMode=yes','root@'+HOSTS[0]+':'+str(p),str(p)])
  assert hashlib.sha256(p.read_bytes()).hexdigest()==row['archive_sha256']
 def deploy(host):
  try:
   command(['ssh','-o','BatchMode=yes','root@'+host,'mkdir -p '+str(ROOT)],15)
   files=list(cfg['script_hashes'])+['deployment-input.json']+[r['branch']+'-prepared.tar.gz' for r in cfg['builds']]
   # One scp connection per target for the whole prepared payload.
   command(['scp','-o','BatchMode=yes',*[str(ROOT/name) for name in files],'root@'+host+':'+str(ROOT)+'/'],90)
   r=json.loads(command(['ssh','-T','-o','BatchMode=yes','root@'+host,'python3 '+str(ROOT/'deploy_host.py')],200));r['host']=host;return r
  except Exception as e:return dict(host=host,pass_=False,error_type=type(e).__name__,error=str(e)[-2400:])
 with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(deploy,HOSTS))
 result=dict(stage='all_podb_32p_offline_deployment_verified',pass_=all(row['pass_'] for row in rows),commits=cfg['commits'],nodes=rows,npu_operator_launched=False,occupancy_checked=False,observed_at_utc=datetime.now(timezone.utc).isoformat())
 (ROOT/'deployment-state.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
