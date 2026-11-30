"""Rebuild SDK and wheel under the selected CANN, then test only when all NPUs are free."""
import concurrent.futures
import json
import pathlib
import shlex
import cann93_config
cann93_config.configure()
from common import ARTIFACTS,BASE,HOSTS,SHA,SSH_OPTIONS,digest,emit,run,scp,ssh
SCRIPTS=pathlib.Path(__file__).parent
def invoke(host,args,label,timeout):
    command='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1 && exec /root/miniconda3/envs/py311_zyq/bin/python '+shlex.quote(BASE+'/ops/cann93_remote.py')+' '+args
    return json.loads(ssh(host,'timeout '+str(timeout)+'s bash -c '+shlex.quote(command),label,timeout+25).strip())
def main():
    ARTIFACTS.mkdir(exist_ok=True,parents=True)
    def prepare(host):
        ssh(host,'mkdir -p '+shlex.quote(BASE+'/ops'),'cann93-mkdir-'+host[-2:],20)
        scp(host,SCRIPTS/'cann93_remote.py',BASE+'/ops/cann93_remote.py','cann93-script-'+host[-2:])
        emit({'host':host,**invoke(host,'prepare','cann93-prepare-'+host[-2:],700)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(prepare,HOSTS))
    report=invoke(HOSTS[0],'build','cann93-build-83',2800)
    emit({'host':HOSTS[0],**report})
    wheel=ARTIFACTS/pathlib.PurePosixPath(report['wheel']).name
    run(['scp',*SSH_OPTIONS,'root@'+HOSTS[0]+':'+report['wheel'],str(wheel)],'cann93-wheel-download',180)
    assert digest(wheel)==report['wheel_sha256']
    manifest=ARTIFACTS/'wheel-result.json';manifest.write_text(json.dumps(report),encoding='utf-8')
    ssh(HOSTS[1],'mkdir -p '+shlex.quote(BASE+'/wheels'),'cann93-wheel-dir',20)
    scp(HOSTS[1],wheel,report['wheel'],'cann93-wheel-upload',180)
    scp(HOSTS[1],manifest,BASE+'/wheel-result.json','cann93-manifest-upload')
    def install(host):emit({'host':host,**invoke(host,'install --gid '+str(cann93_config.GIDS[host]),'cann93-install-'+host[-2:],240)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(install,HOSTS))
    from cann93_test import main as test
    test()
if __name__=='__main__':main()
