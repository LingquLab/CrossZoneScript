"""核对已有任务环境并制作离线包；只读原环境，不运行 NPU 或修改其依赖。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import urllib.request


REMOTE = r'''
import hashlib,importlib.metadata as metadata,json,os,platform,signal,sys
from pathlib import Path
prefix=Path('/root/miniconda3/envs/arc-vexa')
assert sys.prefix==str(prefix) and sys.version_info[:2]==(3,12) and platform.machine()=='aarch64'
versions={name:metadata.version(name) for name in ('torch','torch-npu','numpy')}
assert versions=={'torch':'2.13.0+cpu','torch-npu':'2.13.0rc1','numpy':'1.26.4'}, 'source_versions_differ'
for process in Path('/proc').iterdir():
    if not process.name.isdigit() or process.name==str(os.getpid()): continue
    try: args=process.joinpath('cmdline').read_bytes().split(b'\0')
    except OSError: continue
    package_manager=any(Path(os.fsdecode(a)).name in ('pip','conda') for a in args if a)
    assert not (any(str(prefix).encode() in a for a in args) and package_manager), 'source_package_manager_active'
with Path(TOOL).open('rb') as stream: assert hashlib.file_digest(stream,'sha256').hexdigest()==TOOL_HASH
archive=Path(ARCHIVE)
assert not archive.exists(), 'existing_archive_requires_inspection'
sys.path.insert(0,TOOL)
import conda_pack
signal.alarm(1120)
conda_pack.pack(prefix=str(prefix),output=str(archive),dest_prefix='/home/anaconda3/envs/arc-vexa',
                format='tar.gz',compress_level=1,n_threads=4,verbose=False)
assert versions=={name:metadata.version(name) for name in versions}
with archive.open('rb') as stream: digest=hashlib.file_digest(stream,'sha256').hexdigest()
result=dict(source_prefix=str(prefix),destination_prefix='/home/anaconda3/envs/arc-vexa',
            archive=str(archive),size=archive.stat().st_size,sha256=digest,versions=versions,
            conda_pack_version='0.8.1',npu_tests_run=False,
            conda_compiler_present=(prefix/'bin/aarch64-conda-linux-gnu-c++').is_file())
archive.with_suffix('.json').write_text(json.dumps(result,indent=2))
signal.alarm(0)
print(json.dumps(result))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args=parser.parse_args()
    if args.args_file: assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    inspection=json.loads((base/'ep64-deploy-inspection.json').read_text())
    assert len(inspection['hosts'])==8 and all(not h['owned_install_processes'] and not h['arc_vexa_directory_exists'] for h in inspection['hosts'])
    cache=Path(context['source'])/'.arcvexa/packages/ep64-offline'
    cache.mkdir(parents=True,exist_ok=True)
    proxy='http://141.1.209.5:9999'
    opener=urllib.request.build_opener(urllib.request.ProxyHandler(dict(http=proxy,https=proxy)),
        urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
    with opener.open('https://pypi.org/pypi/conda-pack/0.8.1/json',timeout=30) as response:
        release=json.load(response)
    matches=[item for item in release['urls'] if item['filename'].endswith('none-any.whl')]
    assert len(matches)==1
    item=matches[0]
    assert item['url'].startswith('https://files.pythonhosted.org/')
    wheel=cache/item['filename']
    with opener.open(item['url'],timeout=60) as response: wheel.write_bytes(response.read(1024*1024))
    digest=hashlib.sha256(wheel.read_bytes()).hexdigest()
    assert digest==item['digests']['sha256'] and wheel.stat().st_size==item['size']
    ssh=context['ssh']
    options=['-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
             '-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new']
    scp=str(Path(ssh).with_name('scp.exe' if os.name=='nt' else 'scp'))
    env=dict(os.environ)
    env['PATH']=str(Path(ssh).parent)+os.pathsep+env.get('PATH','')
    host='141.62.19.18'
    target='/home/c00996840/ai/ArcVexa/.arcvexa/packages/ep64-offline'
    with (base/'ep64-pack-environment.log').open('wb') as log:
        def run(argv,timeout=120,data=None,capture=False):
            p=subprocess.run(argv,env=env,input=data,stdout=subprocess.PIPE if capture else log,stderr=log,timeout=timeout)
            assert p.returncode==0,'offline_pack_command_failed_read_saved_log'
            return p.stdout if capture else None
        run([ssh,*options,'root@'+host,'mkdir -p '+target])
        run([scp,*options,str(wheel),'root@'+host+':'+target+'/'])
        remote_archive=target+'/arc-vexa-py312-aarch64.tar.gz'
        code='TOOL='+repr(target+'/'+wheel.name)+'\nTOOL_HASH='+repr(digest)+'\nARCHIVE='+repr(remote_archive)+'\n'+REMOTE
        payload=run([ssh,*options,'root@'+host,'/root/miniconda3/envs/arc-vexa/bin/python -B -'],
                    timeout=1200,data=code.encode(),capture=True)
        result=json.loads(payload)
        local=cache/Path(remote_archive).name
        assert not local.exists()
        run([scp,*options,'root@'+host+':'+remote_archive,str(local)],timeout=600)
    assert local.stat().st_size==result['size']
    with local.open('rb') as stream: assert hashlib.file_digest(stream,'sha256').hexdigest()==result['sha256']
    result.update(pc_archive=str(local),source_host=host,pc_copy_verified=True,source_environment_modified=False)
    (base/'ep64-offline-environment.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__': main()
