"""补齐六个固定校验值的 GCC13 包，复用其余缓存；不运行 NPU 或安装工具链。"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from ep64_cxx_prepare import REMOTE as PREPARE


RESOURCE_COMMIT='8124ec3bf4667f6774c16ed9894bb9424f69e5b3'
VERIFY=r'''
import hashlib,json,subprocess
from pathlib import Path
cache=Path('/home/c00996840/ai/ArcVexa/.arcvexa/packages/ep64-cxx')
item=ITEM
target=cache/item['fn']
staged=cache/(item['fn']+'.blue-scp')
def valid(path):
    if not path.is_file() or path.stat().st_size!=item['size']: return False
    with path.open('rb') as stream: return hashlib.file_digest(stream,'sha256').hexdigest()==item['sha256']
method='existing_cache'
if target.exists():
    assert valid(target), 'existing_compiler_package_hash_mismatch'
else:
    if valid(staged): method='scp'
    else:
        incoming=cache/(item['fn']+'.github-download')
        assert not incoming.exists(), 'partial_github_download_requires_inspection'
        with (cache/(item['name']+'.github.log')).open('wb') as log:
            p=subprocess.run(['curl','--fail','--location','--insecure','--http1.1','--proxy','http://141.1.209.5:9999',
                '--retry','1','--connect-timeout','15','--max-time','180','--output',str(incoming),RESOURCE_URL],
                stdout=log,stderr=log,timeout=390)
        assert p.returncode==0 and valid(incoming), 'fixed_github_resource_download_failed'
        staged=incoming
        method='fixed_github_resource'
    staged.rename(target)
assert valid(target)
print(json.dumps(dict(name=item['name'],sha256=item['sha256'],status='passed',method=method)))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args=parser.parse_args()
    if args.args_file: assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base,scripts=Path.cwd(),Path(__file__).resolve().parent
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    manifest=json.loads((scripts/'ep64_cxx_manifest.json').read_text(encoding='utf-8'))
    additions=json.loads((scripts/'vendor/ep64-cxx/manifest.json').read_text(encoding='utf-8'))['packages']
    assert len(additions)==6 and all(item in manifest['packages'] for item in additions)
    ssh=context['ssh']
    options=['-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=15']
    scp=str(Path(ssh).with_name('scp.exe' if os.name=='nt' else 'scp'))
    env=dict(os.environ)
    env['PATH']=str(Path(ssh).parent)+os.pathsep+env.get('PATH','')
    cache='/home/c00996840/ai/ArcVexa/.arcvexa/packages/ep64-cxx'
    def transfer(item):
        source=scripts/'vendor/ep64-cxx'/item['fn']
        digest=hashlib.sha256()
        with source.open('rb') as stream:
            for chunk in iter(lambda:stream.read(1024*1024),b''): digest.update(chunk)
        assert source.stat().st_size==item['size'] and digest.hexdigest()==item['sha256']
        url='https://raw.githubusercontent.com/LingquLab/CrossZoneScript/'+RESOURCE_COMMIT+'/arcvexa/vendor/ep64-cxx/'+item['fn']
        with (base/('ep64-cxx-complete-'+item['name']+'.log')).open('wb') as log:
            try:
                copied=subprocess.run([scp,*options,str(source),'root@141.62.19.18:'+cache+'/'+item['fn']+'.blue-scp'],
                    env=env,stdout=log,stderr=log,timeout=300)
                scp_code=copied.returncode
            except subprocess.TimeoutExpired: scp_code=-1
            code=('ITEM='+repr(item)+'\nRESOURCE_URL='+repr(url)+'\n'+VERIFY).encode()
            p=subprocess.run([ssh,*options,'root@141.62.19.18','/usr/bin/python3.11 -B -'],
                env=env,input=code,stdout=subprocess.PIPE,stderr=log,timeout=450)
            log.write(p.stdout)
            assert p.returncode==0 and p.stdout, 'compiler_resource_transfer_failed_read_saved_log'
            return dict(scp_exit_code=scp_code,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        transferred=list(pool.map(transfer,additions))
    code=('MANIFEST='+repr(manifest)+'\n'+PREPARE).encode()
    with (base/'ep64-cxx-complete-package.log').open('wb') as log:
        p=subprocess.run([ssh,*options,'root@141.62.19.18','/usr/bin/python3.11 -B -'],
            env=env,input=code,stdout=subprocess.PIPE,stderr=log,timeout=180)
        log.write(p.stdout)
    assert p.returncode==0 and p.stdout, 'compiler_package_verification_failed_read_saved_log'
    result=json.loads(p.stdout)
    assert result['status']=='passed'
    result['supplement_transfers']=transferred
    (base/'ep64-cxx-package.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__': main()
