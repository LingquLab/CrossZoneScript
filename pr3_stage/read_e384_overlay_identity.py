"""只补查第三轮已结束窗口的容器内候选身份；不重复工作负载或资源扫描。"""
import argparse
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sys

from run_queued64_full import BASE_SHA

RUN_ID='ep32-perf-combine-urma6-R1-fbd470e276'
IMAGE='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
REMOTE='''import json,subprocess,types
helpers=types.ModuleType('helpers');exec(compile(COMMON,'runtime','exec'),helpers.__dict__)
helpers.HOST=HOST
execute,image=helpers.runtime();assert image==EXPECTED_IMAGE
result=subprocess.run(execute+['/run/pr3-ep32-build/venv/bin/python3','-B','-c',PROBE],capture_output=True,text=True,timeout=45)
report=dict(status='PASS',container_image=image,query_exit_code=result.returncode,npu_workloads_started=False)
if result.returncode==0:report.update(json.loads(result.stdout.splitlines()[-1]))
else:report['error_class']='CONTAINER_PROBE_FAILED'
print(json.dumps(report),flush=True)
'''


def container_probe():
    # 解析未缩进的源常量；用repr跨越远端脚本边界，不将多行字符串整体缩进。
    tree=ast.parse(Path(__file__).with_name('e384_overlay_provenance_excerpt.py').read_text(encoding='utf-8'))
    value=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='probe' for t in n.targets))
    source='RUN_ID='+repr(RUN_ID)+'\n'+value
    compile(source,'container-identity-probe','exec')
    return source


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；仅65–68已验证容器，固定第三轮run；仅读原timer头及候选身份文件，不导入Torch、不编译、不启动NPU、不改安装包。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    active=json.loads((runs/'pr3-pod2-e384-combine-timer-diagnostic-20261214/3/execution/combine/active-window.json').read_text(encoding='utf-8'))
    assert active['run_id']==RUN_ID and active['worker_sha256']=='76c18f3972b25c52f3e96af0dffa9572fc0b9956694a473c8e3fb5d4a27e7017'
    source=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    probe=container_probe()
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    hosts=['7.248.102.'+str(i) for i in range(65,69)]
    with DirectSSH(output/'read-only-logs',HELPER) as ssh:
        def query(host):
            values=dict(COMMON=payload['common'],HOST=host,EXPECTED_IMAGE=IMAGE,PROBE=probe)
            prefix=''.join(k+'='+repr(v)+'\n' for k,v in values.items())
            return ssh.run(host,remote_script(REMOTE,prefix),'identity-'+host.rsplit('.',1)[1],timeout=65)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(query,hosts))
    ranks=[rank for n in nodes for rank in n.get('ranks',[])]
    report=dict(status='PASS',purpose='read-only candidate identity evidence; no workload or fix PASS',
        npu_workloads_started=False,run_id=RUN_ID,nodes=nodes,
        all_queries_passed=all(n.get('query_exit_code')==0 for n in nodes),
        installed_headers_unchanged=all(n.get('installed_header_sha256')=='6e8b139e3e56f06d8819608e49cfce5f9a092ee2b1110330c3cb1962fe8bad7a' for n in nodes),
        overlay_rank_records=len(ranks),overlay_identity_verified=sorted(ranks)==list(range(32)) and all(n.get('overlay_identities_match') is True for n in nodes))
    (output/'overlay-identity-evidence.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    assert report['all_queries_passed'],report
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
