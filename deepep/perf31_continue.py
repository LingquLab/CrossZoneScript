"""Distribute the proven wheel, install both hosts, and run the authorized EP32 test."""
import concurrent.futures
import json
import pathlib
import shlex
import perf31_config
perf31_config.configure()
from common import ARTIFACTS,BASE,HOSTS,SHA,SSH_OPTIONS,digest,emit,run,scp,ssh
EXPECTED='ed63badc1c86531a0320ce3b3a2aa0ac18922655334aa701d4123c36c6334ba9'
def main():
    ARTIFACTS.mkdir(exist_ok=True,parents=True)
    manifest=ARTIFACTS/'compile31-result.json'
    run(['scp',*SSH_OPTIONS,'root@'+HOSTS[0]+':'+BASE+'/compile31-result.json',str(manifest)],'perf31-download-manifest',30)
    report=json.loads(manifest.read_text(encoding='utf-8'))
    assert report['revision']==SHA and report['build_succeeded'] is True and report['wheel_sha256']==EXPECTED
    wheel=ARTIFACTS/pathlib.PurePosixPath(report['wheel']).name
    run(['scp',*SSH_OPTIONS,'root@'+HOSTS[0]+':'+report['wheel'],str(wheel)],'perf31-download-wheel',180)
    assert digest(wheel)==EXPECTED
    bundle=pathlib.Path(r'D:\7_server_check\crose-zone\DeepEP-compile-31a9644\source-31a9644.bundle')
    assert bundle.is_file(),'reuse the verified bundle; never fetch externally from the servers'
    ssh(HOSTS[1],'mkdir -p '+shlex.quote(str(pathlib.PurePosixPath(report['wheel']).parent)),'perf31-wheel-dir-86',20)
    scp(HOSTS[1],wheel,report['wheel'],'perf31-upload-wheel',180)
    scp(HOSTS[1],manifest,BASE+'/compile31-result.json','perf31-upload-manifest')
    scp(HOSTS[1],bundle,BASE+'/source-31a9644.bundle','perf31-upload-source',120)
    def install(host):
        scp(host,pathlib.Path(__file__).with_name('perf31_remote_install.py'),BASE+'/ops/perf31_remote_install.py','perf31-install-script-'+host[-2:])
        command='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python '+shlex.quote(BASE+'/ops/perf31_remote_install.py')+' --gid '+str(perf31_config.GIDS[host])
        result=json.loads(ssh(host,'timeout 280s bash -c '+shlex.quote(command),'perf31-install-'+host[-2:],305).strip())
        assert result['installed'] is True and result['revision']==SHA
        emit({'host':host,**result})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(install,HOSTS))
    from perf31_test import main as test
    test()
if __name__=='__main__':main()
