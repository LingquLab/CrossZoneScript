"""Fetch latest pinned source, build once, install both hosts and immediately run EP32."""
import concurrent.futures
import json
import pathlib
import shlex
import quick_config
quick_config.configure()
from common import ARTIFACTS,BASE,HOSTS,SHA,SSH_OPTIONS,digest,emit,remote_python,run,scp,ssh

def invoke(host,mode,timeout):
    command='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python '+shlex.quote(BASE+'/ops/quick_remote_update.py')+' '+mode
    return json.loads(ssh(host,'timeout '+str(timeout)+'s bash -c '+shlex.quote(command),'quick-'+mode.replace(' ','-')+'-'+host.rsplit('.',1)[1],timeout+25).strip())
def main():
    ARTIFACTS.mkdir(parents=True,exist_ok=True)
    def prepare(host):
        scp(host,pathlib.Path(__file__).with_name('quick_remote_update.py'),BASE+'/ops/quick_remote_update.py','quick-upload-'+host.rsplit('.',1)[1])
        emit({'host':host,**invoke(host,'prepare',180)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(prepare,HOSTS))
    report=invoke(HOSTS[0],'build',1250)
    wheel=ARTIFACTS/pathlib.PurePosixPath(report['wheel']).name
    run(['scp',*SSH_OPTIONS,'root@'+HOSTS[0]+':'+report['wheel'],str(wheel)],'quick-download-wheel',180)
    assert digest(wheel)==report['wheel_sha256']
    receipt=ARTIFACTS/'quick-wheel-result.json'
    receipt.write_text(json.dumps(report),encoding='utf-8')
    ssh(HOSTS[1],'mkdir -p '+shlex.quote(str(pathlib.PurePosixPath(report['wheel']).parent)),'quick-wheel-dir-86',20)
    scp(HOSTS[1],wheel,report['wheel'],'quick-upload-wheel',180)
    scp(HOSTS[1],receipt,BASE+'/quick-wheel-result.json','quick-upload-receipt')
    def install(host):
        emit({'host':host,**invoke(host,'install --gid '+str(quick_config.GIDS[host]),160)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(install,HOSTS))
    # Configuration is already active; import the launcher without configuring a second time.
    import quick_perf_test
    quick_perf_test.main()
if __name__=='__main__':
    main()
