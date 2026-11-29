"""Collect preserved totals, then one isolated phase-profile run on the same revision."""
import concurrent.futures
import json
import pathlib
import shlex
import quick_config
quick_config.configure()
from common import ARTIFACTS,BASE,HOSTS,SSH_OPTIONS,digest,emit,run,scp,ssh
ROOT=BASE+'/profile-83e4ce0-11'
SCRIPTS=pathlib.Path(__file__).parent
def invoke(host,entry,args,label,timeout):
    cmd='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python '+shlex.quote(BASE+'/ops/'+entry)+' '+args
    return ssh(host,'timeout '+str(timeout)+'s bash -c '+shlex.quote(cmd),label,timeout+25)
def main():
    for host in HOSTS:
        for name in ('profile83_remote.py','profile83_hook.py','profile83_report.py'):
            scp(host,SCRIPTS/name,BASE+'/ops/'+name,'profile-upload-'+name+'-'+host[-2:])
    for line in invoke(HOSTS[0],'profile83_report.py','--original-only','profile-existing-totals',60).splitlines():emit(json.loads(line))
    result=json.loads(invoke(HOSTS[0],'profile83_remote.py','build','profile-build',1470).strip())
    wheel=ARTIFACTS/pathlib.PurePosixPath(result['wheel']).name
    run(['scp',*SSH_OPTIONS,'root@'+HOSTS[0]+':'+result['wheel'],str(wheel)],'profile-wheel-download',180)
    assert digest(wheel)==result['wheel_sha256']
    receipt=ARTIFACTS/'profile-wheel.json';receipt.write_text(json.dumps(result),encoding='utf-8')
    ssh(HOSTS[1],'mkdir -p '+shlex.quote(ROOT+'/wheels'),'profile-mkdir-86',20)
    scp(HOSTS[1],wheel,result['wheel'],'profile-wheel-upload',180)
    scp(HOSTS[1],receipt,ROOT+'/wheel.json','profile-manifest-upload')
    def install(host):
        result=json.loads(invoke(host,'profile83_remote.py','install --gid '+str(quick_config.GIDS[host]),'profile-install-'+host[-2:],240).strip())
        emit({'host':host,**result})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(install,HOSTS))
    def test(item):
        node,host=item
        emit({'host':host,**json.loads(invoke(host,'profile83_remote.py','test --node '+str(node),'profile-test-'+host[-2:],1170).strip())})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(test,enumerate(HOSTS)))
    for host in HOSTS:
        for line in invoke(host,'profile83_report.py','','profile-report-'+host[-2:],120).splitlines():emit({'host':host,**json.loads(line)})
if __name__=='__main__':main()
