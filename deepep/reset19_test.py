"""One post-reset EP32 attempt, retaining all previous environments and results."""
import concurrent.futures
import json
import pathlib
import shlex
import cann93_config
cann93_config.configure()
import common
from common import ARTIFACTS,BASE,HOSTS,SHA,emit,scp,ssh
import cann93_test
common.LOGS=pathlib.Path.cwd()/'repeat19-logs'

def invoke(host,entry,args,label,timeout):
    command='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1 && exec /root/miniconda3/envs/py311_zyq/bin/python '+shlex.quote(BASE+'/ops/'+entry)+' '+args
    return json.loads(ssh(host,'timeout '+str(timeout)+'s bash -c '+shlex.quote(command),label,timeout+25).strip())

def remote_code():
    code=cann93_test.remote_code().replace('ubx_bs32_ep32_dcd2752_cann930_18','ubx_bs32_ep32_dcd2752_cann930_reset_19').replace('cann93-perf','repeat19-perf').replace('gid-fix.json','gid-fix-repeat19.json').replace('BASE / ".venv/bin/python"','BASE / ".venv-repeat19/bin/python"')
    code=code.replace('    assert head(REPO) == SHA\n','    assert head(REPO) == SHA\n    from reset19_remote import gids\n    assert gids() == json.loads((BASE / "gid-fix-repeat19.json").read_text())["roce_gid_snapshot"]\n')
    compile(code,'repeat19_remote_perf.py','exec')
    assert '.venv-repeat19/bin/python' in code
    return code

def main():
    scripts=pathlib.Path(__file__).parent
    def prepare(host):
        scp(host,scripts/'reset19_remote.py',BASE+'/ops/reset19_remote.py','repeat19-upload-prepare-'+host[-2:])
        emit({'host':host,**invoke(host,'reset19_remote.py','','repeat19-prepare-'+host[-2:],240)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(prepare,HOSTS))
    ARTIFACTS.mkdir(exist_ok=True,parents=True)
    script=ARTIFACTS/'repeat19_remote_perf.py';script.write_text(remote_code(),encoding='utf-8')
    for host in HOSTS:
        scp(host,script,BASE+'/ops/repeat19_remote_perf.py','repeat19-upload-test-'+host[-2:])
        emit({'host':host,**invoke(host,'repeat19_remote_perf.py','preflight','repeat19-preflight-'+host[-2:],70)})
    def launch(item):
        node,host=item
        result=invoke(host,'repeat19_remote_perf.py','test --node '+str(node),'repeat19-test-'+host[-2:],1010)
        assert result['revision']==SHA and result['exit_code']==0 and result['gid_fix']['gid_index']==1
        emit({'host':host,**result})
        return result
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(launch,enumerate(HOSTS)))
    emit({'test_passed':True,'revision':SHA,'cann':'9.3.0','world_size':32,'host_gid_indices':dict.fromkeys(HOSTS,1),'performance_tested':True,'hosts_completed':len(results)})

if __name__=='__main__':main()
