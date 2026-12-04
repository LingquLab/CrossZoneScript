"""离线补齐 Python 构建工具，并从已检查的 180 构建检查点继续；不运行 NPU。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


REMOTE=r'''
import hashlib,json,shutil,tarfile
from pathlib import Path
cache=Path('/home/c00996840/ai/ArcVexa/.arcvexa/packages/ep64-cxx')
original=cache/'gcc13-packages.tar'
with original.open('rb') as source: assert hashlib.file_digest(source,'sha256').hexdigest()==ORIGINAL['sha256']
for item in WHEELS['wheels']:
    path=cache/item['filename']
    assert Path(item['filename']).name==item['filename'] and path.stat().st_size==item['size']
    with path.open('rb') as source: assert hashlib.file_digest(source,'sha256').hexdigest()==item['sha256']
for item in EXTRAS['packages']:
    path=cache/item['fn']
    assert Path(item['fn']).name==item['fn'] and path.stat().st_size==item['size']
    with path.open('rb') as source: assert hashlib.file_digest(source,'sha256').hexdigest()==item['sha256']
archive=cache/('gcc13-build-inputs-elfutils.tar' if EXTRAS['packages'] else 'gcc13-build-inputs.tar')
if archive.exists():
    result=json.loads(archive.with_suffix('.json').read_text())
    assert result['compiler_archive_sha256']==ORIGINAL['sha256'] and result['build_wheels']==WHEELS['wheels']
    assert result.get('elfutils_packages',[])==EXTRAS['packages']
    with archive.open('rb') as source: assert hashlib.file_digest(source,'sha256').hexdigest()==result['sha256']
else:
    wheels_manifest=cache/'build-wheels.json'
    wheels_manifest.write_text(json.dumps(WHEELS,indent=2))
    shutil.copyfile(original,archive)
    with tarfile.open(archive,'a') as output:
        output.add(wheels_manifest,arcname='build-wheels.json',recursive=False)
        for item in WHEELS['wheels']: output.add(cache/item['filename'],arcname=item['filename'],recursive=False)
        if EXTRAS['packages']:
            extra_manifest=cache/'elfutils-manifest.json'
            extra_manifest.write_text(json.dumps(EXTRAS,indent=2))
            output.add(extra_manifest,arcname='elfutils-manifest.json',recursive=False)
            for item in EXTRAS['packages']: output.add(cache/item['fn'],arcname=item['fn'],recursive=False)
    with archive.open('rb') as source: digest=hashlib.file_digest(source,'sha256').hexdigest()
    result=dict(status='passed',archive=str(archive),size=archive.stat().st_size,sha256=digest,
                compiler='13.4.0',glibc_target='2.28',compiler_archive_sha256=ORIGINAL['sha256'],
                build_wheels=WHEELS['wheels'],elfutils_packages=EXTRAS['packages'],npu_tests_run=False)
    archive.with_suffix('.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；支持 elfutils，默认关闭；仅恢复 180')
    parser.add_argument('--elfutils',action='store_true',help='补齐已确认缺少的 elfutils 开发依赖，默认关闭')
    args=parser.parse_args()
    if args.args_file:
        config=json.loads(args.args_file.read_text(encoding='utf-8'))
        assert isinstance(config,dict) and not set(config)-{'elfutils'}
        args.elfutils=config.get('elfutils',args.elfutils)
    assert type(args.elfutils) is bool
    base,scripts=Path.cwd(),Path(__file__).resolve().parent
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    inspected=json.loads((base/'ep64-build-inspection.json').read_text(encoding='utf-8'))
    assert inspected['saved_result']['failed_stage']=='build_deepep_wheel' and inspected['saved_result']['cxx20_format_passed']
    assert inspected['wheel_files']==[]
    original=json.loads((base/'ep64-cxx-package.json').read_text(encoding='utf-8'))
    wheels=json.loads((scripts/'vendor/ep64-build/manifest.json').read_text(encoding='utf-8'))
    extras=json.loads((scripts/'vendor/ep64-elfutils/manifest.json').read_text(encoding='utf-8')) if args.elfutils else dict(packages=[])
    if args.elfutils:
        latest=json.loads((base/'ep64-backend-build-results.json').read_text(encoding='utf-8'))['hosts'][0]
        assert latest['host']=='141.61.54.180' and latest['failed_stage']=='build_deepep_wheel'
        assert any('elfutils/libdwfl.h' in line for line in latest['error_excerpt'])
    ssh=context['ssh']
    options=['-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=15']
    scp=str(Path(ssh).with_name('scp.exe' if os.name=='nt' else 'scp'))
    env=dict(os.environ)
    env['PATH']=str(Path(ssh).parent)+os.pathsep+env.get('PATH','')
    with (base/'ep64-build-repair.log').open('wb') as log:
        resources=[(scripts/'vendor/ep64-build'/item['filename'],item) for item in wheels['wheels']]
        resources.extend((scripts/'vendor/ep64-elfutils'/item['fn'],item) for item in extras['packages'])
        for path,item in resources:
            assert path.stat().st_size==item['size'] and hashlib.sha256(path.read_bytes()).hexdigest()==item['sha256']
        subprocess.run([scp,*options,*[str(path) for path,_ in resources],
            'root@141.62.19.18:/home/c00996840/ai/ArcVexa/.arcvexa/packages/ep64-cxx/'],
            env=env,stdout=log,stderr=log,timeout=300,check=True)
        code=('ORIGINAL='+repr(original)+'\nWHEELS='+repr(wheels)+'\nEXTRAS='+repr(extras)+'\n'+REMOTE).encode()
        p=subprocess.run([ssh,*options,'root@141.62.19.18','/usr/bin/python3.11 -B -'],env=env,input=code,
            stdout=subprocess.PIPE,stderr=log,timeout=180)
        log.write(p.stdout)
        assert p.returncode==0 and p.stdout, 'build_input_package_preparation_failed'
        package=json.loads(p.stdout)
        (base/'ep64-build-inputs-package.json').write_text(json.dumps(package,indent=2),encoding='utf-8')
        build=subprocess.run([sys.executable,str(scripts/'ep64_backend_build.py'),'--hosts','141.61.54.180','--resume'],
            cwd=base,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=1830)
        log.write(build.stdout)
        log.write(build.stderr)
    if build.returncode:
        print(build.stderr.decode(errors='replace')[-2800:],file=sys.stderr)
        return 1
    print(build.stdout.decode().strip())
    return 0


if __name__=='__main__': raise SystemExit(main())
