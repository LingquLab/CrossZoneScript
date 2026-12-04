"""只读检查从 180 向 220 同路径同步既有 CANN 9.2.0 的条件。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess


REMOTE = r'''
import hashlib,json,os,shutil,signal,subprocess
from pathlib import Path
signal.alarm(80)
root=Path('/home/Ascend/cann-9.2.0')
ancestor=root.parent
while not ancestor.exists(): ancestor=ancestor.parent
space=shutil.disk_usage(ancestor)
result=dict(inspection_complete=True,read_only=True,path=str(root),path_exists=os.path.lexists(root),
    path_is_symlink=root.is_symlink(),parent_exists=root.parent.is_dir(),free_bytes=space.free,
    rsync=shutil.which('rsync'),ssh=shutil.which('ssh'),npu_tests_run=False)
if root.is_dir():
    result['realpath']=str(root.resolve())
    library=root/'aarch64-linux/lib64/libhcomm.so'
    if library.is_file():
        with library.open('rb') as stream: digest=hashlib.file_digest(stream,'sha256').hexdigest()
        p=subprocess.run(['nm','-D','--defined-only',str(library)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
        names={line.rsplit(None,1)[-1].split('@')[0] for line in p.stdout.decode(errors='replace').splitlines() if line.strip()}
        result['hcomm']=dict(sha256=digest,nm_exit_code=p.returncode,required_api_exported='HcommChannelGetRemoteMems' in names)
    versions=root/'share/info/hcomm/version.info'
    if versions.is_file():
        result['hcomm_version_fields']=[line.strip() for line in versions.read_text().splitlines()
            if line.startswith(('Version=','timestamp='))][:4]
if IS_SOURCE:
    assert root.is_dir() and result.get('hcomm',{}).get('required_api_exported'), 'source_sdk_or_api_missing'
    p=subprocess.run(['du','-sb',str(root.resolve())],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    assert p.returncode==0, 'source_size_check_failed'
    result['source_bytes']=int(p.stdout.split()[0])
    p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=yes',
        'root@141.61.54.220','command -v rsync'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
    result['direct_ssh']=dict(exit_code=p.returncode,rsync_available=p.returncode==0 and bool(p.stdout.strip()))
    error=p.stderr.decode(errors='replace').lower()
    if p.returncode:
        result['direct_ssh']['reason']='host_key_verification' if 'host key verification' in error else (
            'authentication' if 'permission denied' in error else 'connection_or_remote_command')
print(json.dumps(result))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args=parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    env=dict(os.environ)
    env['PATH']=str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    def inspect(host):
        code='IS_SOURCE='+repr(host=='141.61.54.180')+'\n'+REMOTE
        with (base/('ep64-cann-copy-preflight-'+host+'.log')).open('wb') as log:
            p=subprocess.run([context['ssh'],'-T','-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                '-o','ConnectTimeout=15','root@'+host,'python3 -B -'],env=env,input=code.encode(),
                stdout=subprocess.PIPE,stderr=log,timeout=105)
            log.write(p.stdout)
        assert p.returncode==0 and p.stdout, 'read_only_copy_preflight_failed_read_saved_log'
        return dict(host=host,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts=list(pool.map(inspect,['141.61.54.180','141.61.54.220']))
    report=dict(inspection_complete=True,read_only=True,hosts=hosts,npu_tests_run=False)
    (base/'ep64-cann-copy-preflight.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))


if __name__=='__main__':
    main()
