"""Fetch on the green PC, SCP a bundle, build once and run the unchanged EP32 benchmark."""
import concurrent.futures
import json
import pathlib
import shlex
import perf3ab_config
perf3ab_config.configure()
from common import ARTIFACTS,BASE,HOSTS,SHA,SSH_OPTIONS,digest,emit,run,scp,ssh
SCRIPTS=pathlib.Path(__file__).parent
def invoke(host,mode,timeout):
    command='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python '+shlex.quote(BASE+'/ops/perf3ab_remote_update.py')+' '+mode
    return json.loads(ssh(host,'timeout '+str(timeout)+'s bash -c '+shlex.quote(command),'perf3ab-'+mode.replace(' ','-')+'-'+host[-2:],timeout+25).strip())
def main():
    ARTIFACTS.mkdir(parents=True,exist_ok=True)
    repo=pathlib.Path(r'D:\7_server_check\crose-zone\DeepEP-latest-a83011c')
    run(['git','-C',str(repo),'fetch','--no-recurse-submodules','origin',SHA],'perf3ab-green-fetch',150)
    run(['git','-C',str(repo),'update-ref','refs/heads/perf-3ab09f5',SHA],'perf3ab-green-ref',15)
    bundle=ARTIFACTS/'source-3ab09f5.bundle'
    assert not bundle.exists(),'previous bundle preparation exists; inspect before repeating'
    run(['git','-C',str(repo),'bundle','create',str(bundle),'refs/heads/perf-3ab09f5','^83e4ce0225c33949426ad562b695d26d79d115ed'],'perf3ab-green-bundle',60)
    def prepare(host):
        scp(host,bundle,BASE+'/source-3ab09f5.bundle','perf3ab-source-'+host[-2:],180)
        scp(host,SCRIPTS/'perf3ab_remote_update.py',BASE+'/ops/perf3ab_remote_update.py','perf3ab-script-'+host[-2:])
        emit({'host':host,**invoke(host,'prepare',180)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(prepare,HOSTS))
    report=invoke(HOSTS[0],'build',1250)
    wheel=ARTIFACTS/pathlib.PurePosixPath(report['wheel']).name
    run(['scp',*SSH_OPTIONS,'root@'+HOSTS[0]+':'+report['wheel'],str(wheel)],'perf3ab-wheel-download',180)
    assert digest(wheel)==report['wheel_sha256']
    manifest=ARTIFACTS/'perf3ab-wheel-result.json';manifest.write_text(json.dumps(report),encoding='utf-8')
    ssh(HOSTS[1],'mkdir -p '+shlex.quote(str(pathlib.PurePosixPath(report['wheel']).parent)),'perf3ab-wheel-dir',20)
    scp(HOSTS[1],wheel,report['wheel'],'perf3ab-wheel-upload',180)
    scp(HOSTS[1],manifest,BASE+'/perf3ab-wheel-result.json','perf3ab-manifest-upload')
    def install(host):emit({'host':host,**invoke(host,'install --gid '+str(perf3ab_config.GIDS[host]),170)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(install,HOSTS))
    from perf3ab_test import main as test
    test()
if __name__=='__main__':main()
