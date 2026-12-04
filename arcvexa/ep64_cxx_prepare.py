"""按固定清单通过显式代理下载 GCC13 工具链，仅写本任务依赖缓存，不运行 NPU。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


REMOTE = r'''
import concurrent.futures,datetime,hashlib,json,os,signal,subprocess,tarfile
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
cache=root/'.arcvexa/packages/ep64-cxx'
cache.mkdir(parents=True,exist_ok=True)
assert os.geteuid()==0 and MANIFEST['platform']=='linux-aarch64' and MANIFEST['compiler']=='13.4.0'
signal.alarm(1400)
def download(item):
    assert item['url'].startswith('https://conda.anaconda.org/conda-forge/')
    assert Path(item['fn']).name==item['fn'] and item['fn'].endswith('.conda')
    target=cache/item['fn']
    def valid(path):
        if not path.is_file() or path.stat().st_size!=item['size']: return False
        with path.open('rb') as stream: return hashlib.file_digest(stream,'sha256').hexdigest()==item['sha256']
    if target.exists():
        assert valid(target),'existing_compiler_package_hash_mismatch'
        return dict(name=item['name'],status='passed',cache_reused=True)
    incoming=target.with_suffix('.download')
    assert not incoming.exists(), 'partial_compiler_download_requires_inspection'
    log_path=cache/(item['name']+'.log')
    with log_path.open('xb') as log:
        p=subprocess.run(['curl','--fail','--location','--insecure','--http1.1','--proxy','http://141.1.209.5:9999',
            '--retry','1','--retry-delay','1','--connect-timeout','15','--max-time','180','--output',str(incoming),item['url']],
            stdout=log,stderr=log,timeout=390)
    if p.returncode or not valid(incoming):
        return dict(name=item['name'],status='failed',curl_exit_code=p.returncode,
                    received_bytes=incoming.stat().st_size if incoming.is_file() else 0,log=str(log_path))
    incoming.rename(target)
    return dict(name=item['name'],status='passed',cache_reused=False)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    packages=list(pool.map(download,MANIFEST['packages']))
result=dict(status='failed',packages=packages,proxy='http://141.1.209.5:9999',tls_verification='download_local_bypass',npu_tests_run=False)
if all(item['status']=='passed' for item in packages):
    manifest_path=cache/'manifest.json'
    manifest_path.write_text(json.dumps(MANIFEST,indent=2))
    archive=cache/'gcc13-packages.tar'
    assert not archive.exists(), 'existing_compiler_archive_requires_inspection'
    with tarfile.open(archive,'w') as output:
        output.add(manifest_path,arcname='manifest.json',recursive=False)
        for item in MANIFEST['packages']: output.add(cache/item['fn'],arcname=item['fn'],recursive=False)
    with archive.open('rb') as stream: digest=hashlib.file_digest(stream,'sha256').hexdigest()
    result.update(status='passed',archive=str(archive),size=archive.stat().st_size,sha256=digest,
                  compiler=MANIFEST['compiler'],glibc_target=MANIFEST['glibc_target'])
    archive.with_suffix('.json').write_text(json.dumps(result,indent=2))
(cache/'prepare-result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
raise SystemExit(0 if result['status']=='passed' else 1)
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args=parser.parse_args()
    if args.args_file: assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    manifest=json.loads(Path(__file__).with_name('ep64_cxx_manifest.json').read_text(encoding='utf-8'))
    assert len(manifest['packages'])==19 and manifest['glibc_target']=='2.28'
    code=('MANIFEST='+repr(manifest)+'\n'+REMOTE).encode()
    env=dict(os.environ)
    env['PATH']=str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    with (base/'ep64-cxx-prepare.log').open('wb') as log:
        p=subprocess.run([context['ssh'],'-T','-i',context['private_key_path'],'-o','IdentitiesOnly=yes',
            '-o','BatchMode=yes','-o','ConnectTimeout=15','root@141.62.19.18','/usr/bin/python3.11 -B -'],
            env=env,input=code,stdout=subprocess.PIPE,stderr=log,timeout=1470)
        log.write(p.stdout)
    assert p.stdout, 'compiler_preparation_stdout_missing_read_saved_log'
    result=json.loads(p.stdout)
    (base/'ep64-cxx-package.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    if p.returncode or result['status']!='passed':
        print(json.dumps(dict(phase='compiler_package',failed_packages=[item for item in result['packages'] if item['status']!='passed'])),file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__=='__main__': raise SystemExit(main())
