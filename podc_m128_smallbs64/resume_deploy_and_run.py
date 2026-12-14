"""Resume the storage-interrupted deployment without rebuilding, then benchmark."""
import json
from pathlib import Path
import sys

import config
from prepare_run import WORK
import run_group

sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump


def main():
    code='''from datetime import datetime,timezone
import fcntl,hashlib,json,pathlib,sys
root=pathlib.Path(ROOT_VALUE);sys.path.insert(0,str(root))
import prepare_bastion as helper
with open(str(root/'resume-deployment.lock'),'a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 state=json.loads((root/'offline-state.json').read_text())
 assert state['stage']=='offline_deployment' and not state['pass_'] and state['build']['pass_']
 assert state['commits']==COMMITS_VALUE and state['batch_sizes']==[32,64,128]
 assert not (root/'benchmark-state.json').exists(),'Inspect benchmark state before replay'
 cfg=json.loads((root/'deployment-input.json').read_text())
 assert cfg['commits']==COMMITS_VALUE and list(cfg['builds'])==['m128']
 build=cfg['builds']['m128'];archive=root/'m128-prepared.tar.gz'
 assert build['archive_sha256']=='bf4e837b0b3260355482fcdd1a830fc2f4d9b7f3ea97b821552c33f80fb883a9'
 assert hashlib.sha256(archive.read_bytes()).hexdigest()==build['archive_sha256']
 scripts=list(cfg['script_hashes'])
 for name,digest in cfg['script_hashes'].items():assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
 nodes=[]
 for host in HOSTS_VALUE:
  helper.sync(host,scripts+['deployment-input.json','m128-prepared.tar.gz'])
  result=json.loads(helper.command(['ssh','-T','-o','BatchMode=yes','root@'+host,'python3 -B '+str(root/'deploy_host.py')],240))
  assert result['pass_'] and result['npu_initialized'] is False
  nodes.append(dict(endpoint=host,**result))
 deployment=dict(stage='m128_smallbs64_offline_verified',pass_=True,commits=COMMITS_VALUE,nodes=nodes,npu_initialized=False)
 state.update(stage='offline_ready',pass_=True,deployment=deployment,build_reused=True,observed_at_utc=datetime.now(timezone.utc).isoformat())
 (root/'deployment-state.json').write_text(json.dumps(deployment,indent=2))
 (root/'offline-state.json').write_text(json.dumps(state,indent=2))
 print(json.dumps(state))
'''.replace('ROOT_VALUE',repr(config.ROOT)).replace('COMMITS_VALUE',repr(config.COMMITS)).replace('HOSTS_VALUE',repr(config.HOSTS))
    result=jump(code,2400)
    assert result['pass_'] and result['stage']=='offline_ready'
    (WORK/'offline-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(stage='offline_ready',pass_=True,build_reused=True,world=64,batch_sizes=[32,64,128],verified_hosts=len(result['deployment']['nodes']))),flush=True)
    for bs in (32,64,128):
        status=run_group.main(bs)
        if status:return status
    return 0


if __name__=='__main__':
    raise SystemExit(main())
