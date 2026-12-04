"""只读检查指定 CANN 9.3 在八机的可见性、头文件、库和 Python 导入。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import shlex
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']
NODE = r'''
import hashlib,json,os,re,subprocess
from pathlib import Path
cann=Path('/mnt/share/chenxu/cann-9.3.0')
tool=Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
python='/home/anaconda3/envs/arc-vexa/bin/python'
result=dict(status='failed',cann_root=str(cann),read_only=True,npu_tests_run=False)
try:
    assert os.uname().machine=='aarch64', 'unexpected_host_architecture'
    required=['set_env.sh','bin/bisheng','lib64/libhcomm.so','lib64/libascendcl.so','lib64/libhccl.so',
        'lib64/libhccl_fwk.so','lib64/libopapi.so','include/hcomm/hcomm_channel.h','include/hccl/hccl.h',
        'tools/hcc/bin/aarch64-target-linux-gnu-g++']
    missing=[name for name in required if not (cann/name).is_file()]
    missing += [name for name in ('opp',) if not (cann/name).is_dir()]
    result['missing_paths']=missing
    assert not missing, 'selected_cann_missing_required_paths'
    hashes={name:hashlib.sha256((cann/name).read_bytes()).hexdigest() for name in required if name!='set_env.sh'}
    assert hashes['lib64/libhcomm.so']=='fcbf0e8e60d60e11fc458a26c21568583ad2730f4cf8b706079afbde590a379a', 'selected_hcomm_changed_since_scan'
    exports=subprocess.check_output(['nm','-D','--defined-only',str(cann/'lib64/libhcomm.so')],timeout=30).decode()
    apis=['HcommChannelGetRemoteMems','HcclGetRootInfo','HcclCommInitRootInfo','HcclCommMemReg',
        'HcclCommDestroy','HcclRankGraphGetLayers','HcclRankGraphGetRanksByLayer','HcclRankGraphGetLinks',
        'HcclChannelAcquire','HcclChannelGetRemoteMems']
    missing_apis=[name for name in apis if not re.search(r'\b'+name+r'(?:@@?[^\s]+)?$',exports,re.M)]
    result['missing_apis']=missing_apis
    assert not missing_apis, 'selected_hcomm_missing_required_apis'
    header=(cann/'include/hcomm/hcomm_channel.h').read_text()
    declaration=re.search(r'extern\s+HcommResult\s+HcommChannelGetRemoteMems\([^;]+;',header)
    assert declaration, 'official_remote_mem_declaration_missing'
    libs=str(tool/'lib')+':/home/anaconda3/envs/arc-vexa/lib:'+str(cann/'lib64')
    libs+=':/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
    probe=('import json,torch,torch_npu,ctypes,os; '
        'ctypes.CDLL("libhcomm.so"); ctypes.CDLL("libascendcl.so"); '
        'print(json.dumps(dict(torch=torch.__version__,torch_npu=torch_npu.__version__,opp_path=os.environ.get("ASCEND_OPP_PATH"))))')
    p=subprocess.run(['bash','-c','source "$1" >/dev/null || exit $?; shift; exec "$@"',
        'cann93-check',str(cann/'set_env.sh'),'env','ASCEND_HOME_PATH='+str(cann),
        'ASCEND_TOOLKIT_HOME='+str(cann),'ASCEND_OPP_PATH='+str(cann/'opp'),
        'ASCEND_AICPU_PATH='+str(cann),'LD_LIBRARY_PATH='+libs,'PYTHONPATH=',python,'-B','-c',probe],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=90)
    assert p.returncode==0, 'python_import_or_library_load_failed'
    imported=json.loads(p.stdout)
    assert imported['opp_path'] and Path(imported['opp_path']).is_relative_to(cann), 'unexpected_opp_path'
    compiler=subprocess.run(['bash','-c','source "$1" >/dev/null || exit $?; shift; exec "$@"',
        'cann93-compiler',str(cann/'set_env.sh'),'env','ASCEND_HOME_PATH='+str(cann),
        'ASCEND_TOOLKIT_HOME='+str(cann),'LD_LIBRARY_PATH='+libs,str(cann/'bin/bisheng'),'--version'],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    assert compiler.returncode==0, 'selected_bisheng_not_runnable'
    result.update(status='passed',hashes=hashes,python=imported,
        relocated_environment_paths=True,
        official_prototype=' '.join(declaration.group(0).split()),
        compiler_version=compiler.stdout.decode(errors='replace').splitlines()[:2])
except Exception as exc:
    result.update(error_type=type(exc).__name__,reason=str(exc)[:180] if isinstance(exc,AssertionError) else 'named_sdk_inspection_failed')
print(json.dumps(result))
raise SystemExit(0 if result['status']=='passed' else 1)
'''


def main():
    folder = ROOT / 'run/scripts' / ('cann93-preflight-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    def inspect(host):
        argv = ['python3', '-B', '-']
        if host != HOSTS[0]:
            argv = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                    '-o', 'StrictHostKeyChecking=accept-new', 'root@' + host, shlex.join(argv)]
        with (folder / (host + '.log')).open('xb') as log:
            try:
                p = subprocess.run(argv, input=NODE.encode(), stdout=subprocess.PIPE, stderr=log, timeout=180)
                log.write(p.stdout)
                row = json.loads(p.stdout)
                row.update(host=host, exit_code=p.returncode)
                if p.returncode:
                    row['status'] = 'failed'
                return row
            except Exception as exc:
                return dict(host=host, status='failed', error_type=type(exc).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(inspect, HOSTS))
    passed = all(row['status'] == 'passed' for row in rows)
    identical = passed and all(row['hashes'] == rows[0]['hashes'] for row in rows)
    result = dict(status='passed' if passed and identical else 'failed', phase='cann93_eight_host_preflight',
        cann_root='/mnt/share/chenxu/cann-9.3.0', read_only=True, npu_tests_run=False,
        all_eight_hosts_passed=passed, sdk_key_files_identical=identical, log_dir=str(folder), hosts=rows)
    (folder / 'results.json').write_text(json.dumps(result, indent=2))
    (ROOT / 'run/scripts/cann93-preflight-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
