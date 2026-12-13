"""用户询问当前64p占用归属：八机有界只读查询，不恢复已暂停测试。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sys

from run_queued64_full import SOURCE_SHA,literal_assignments


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='空JSON；固定57–64各0–7；查询NPU占用PID、OS用户、启动时间及最多7层父链元数据。不启动NPU、不排队、不终止进程。')
    args=parser.parse_args()
    assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    runs=Path.cwd()/'runs';output=args.args_file.resolve().parent
    source=(runs/'pr3-green64-full-main-matrix-20261213/3/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==SOURCE_SHA
    resource=literal_assignments(source)['RESOURCE_CODE']
    remote=Path(__file__).with_name('identify_64_occupants_remote.py').read_text(encoding='utf-8')
    compile(remote,'occupants-remote','exec')
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    import direct_ssh
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    hosts=['7.248.102.'+str(i) for i in range(57,65)]
    direct_ssh.PORTS.update({h:22 for h in hosts})
    with direct_ssh.DirectSSH(output/'ownership-logs',HELPER) as ssh:
        def query(host):
            prelude='HOST='+repr(host)+'\nRESOURCE_CODE='+repr(resource)+'\n'
            return ssh.run(host,remote_script(remote,prelude),'occupants-'+host.rsplit('.',1)[1],timeout=60)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            nodes=list(pool.map(query,hosts))
    assert all(n.get('status')=='queried' for n in nodes),'ownership query incomplete; no test launched'
    report=dict(status='PASS',purpose='current process ownership only; no workload PASS',read_only=True,npu_workloads_started=False,nodes=nodes)
    (output/'current64-occupants.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    # 全部设备PID保留；相同父链仅返回一次，跨区限额内返回每节点最多两个设备进程及所有非设备祖先。
    for n in nodes:
        ids=set(n['device_pids'])
        n['processes']=[r for r in n['processes'] if r['pid'] not in ids or r['pid'] in n['device_pids'][:2]]
    assert len(json.dumps(report).encode())<55000,'selected metadata too large; saved locally, no workload rerun'
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
