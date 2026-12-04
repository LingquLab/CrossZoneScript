"""只读搜索八机常见安装目录中的 HCOMM 库，并核验符号及相邻 SDK 头文件。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys

from ep64_preflight import HOSTS


REMOTE = r'''
import glob,hashlib,json,os,re,signal,subprocess
from pathlib import Path
signal.alarm(100)
api='HcommChannelGetRemoteMems'
patterns=['/usr/local/Ascend','/usr/local/ascend','/opt/Ascend','/opt/ascend',
    '/usr/local/cann*','/opt/cann*','/opt/ascend-toolkit*','/root/Ascend','/root/cann*',
    '/home/*/Ascend','/home/*/cann*','/home/*/ascend-toolkit*',
    '/mnt/Ascend','/data/Ascend','/data/cann*',
    '/home/c00996840/ai/ArcVexa/env/cann','/home/c00996840/ai/ArcVexa/env/Ascend']
roots=sorted({p for pattern in patterns for p in glob.glob(pattern) if Path(p).is_dir()})
sdk_roots={Path(p) for p in roots}
frontier=list(sdk_roots)
for depth in range(3):
    following=[]
    for folder in frontier:
        with os.scandir(folder) as entries:
            for index,entry in enumerate(entries):
                assert index<512, 'unexpectedly_large_sdk_directory'
                if entry.is_dir() and (depth==0 or re.search(r'(?i)cann|toolkit|^latest$|^\d',entry.name)):
                    candidate=Path(entry.path)
                    if candidate not in sdk_roots:
                        sdk_roots.add(candidate)
                        following.append(candidate)
    frontier=following
paths=sorted({str(p) for root in sdk_roots for relative in ('lib64','lib','aarch64-linux/lib64','hcomm/lib64')
    for p in (root/relative).glob('libhcomm.so*') if p.is_file()})
assert len(paths)<=128, 'too_many_hcomm_library_candidates'
seen={}
content={}
libraries=[]
for name in paths:
    path=Path(name)
    if not path.is_file(): continue
    real=path.resolve()
    if str(real) in seen:
        seen[str(real)]['aliases'].append(name)
        continue
    with real.open('rb') as stream:
        digest=hashlib.file_digest(stream,'sha256').hexdigest()
    if digest not in content:
        p=subprocess.run(['nm','-D','--defined-only',str(real)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
        symbols={line.rsplit(None,1)[-1].split('@')[0] for line in p.stdout.decode(errors='replace').splitlines() if line.strip()}
        content[digest]=dict(nm_exit_code=p.returncode,required_api_exported=api in symbols)
    parent=real.parent.parent
    if parent.name in ('aarch64-linux','x86_64-linux'): parent=parent.parent
    include_dirs=[parent/'include/hcomm',parent/'aarch64-linux/include/hcomm',parent/'pkg_inc/hcomm']
    headers=[]
    header_seen=set()
    for directory in include_dirs:
        if not directory.is_dir(): continue
        for header in directory.rglob('*.h'):
            resolved=header.resolve()
            if str(resolved) in header_seen or not resolved.is_file(): continue
            header_seen.add(str(resolved))
            data=resolved.read_bytes()
            if api.encode() in data:
                headers.append(dict(path=str(resolved),sha256=hashlib.sha256(data).hexdigest()))
    versions=[]
    for metadata in (parent/'share/info/hcomm/version.info',parent/'version.info',parent/'aarch64-linux/ascend_toolkit_install.info'):
        if metadata.is_file():
            fields=[line.strip()[:180] for line in metadata.read_text(errors='replace').splitlines()
                if re.match(r'(?i)^(version|timestamp|package_name|package_version|build\w*)\s*[:=]',line.strip())]
            versions.append(dict(path=str(metadata),fields=fields[:6]))
    row=dict(path=str(real),aliases=[name],sha256=digest,**content[digest],inferred_sdk_root=str(parent),
             headers_scanned=len(header_seen),headers_mentioning_required_api=headers,versions=versions)
    seen[str(real)]=row
    libraries.append(row)
complete=all(row['nm_exit_code']==0 for row in libraries)
known_default=Path('/usr/local/Ascend/cann-9.2.0/lib64/libhcomm.so').resolve()
assert any(row['path']==str(known_default) for row in libraries), 'known_default_library_not_discovered'
print(json.dumps(dict(inspection_complete=complete,read_only=True,search_scope='standard_and_shallow_user_sdk_locations',
    search_patterns=patterns,search_roots=roots,sdk_directories_checked=len(sdk_roots),
    full_filesystem_search=False,container_image_layers_scanned=False,
    library_count=len(libraries),libraries=libraries,npu_tests_run=False)))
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
        try:
            with (base/('ep64-hcomm-locations-'+host+'.log')).open('wb') as log:
                p=subprocess.run([context['ssh'],'-T','-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                    '-o','ConnectTimeout=15','root@'+host,'python3 -B -'],env=env,input=REMOTE.encode(),
                    stdout=subprocess.PIPE,stderr=log,timeout=125)
                log.write(p.stdout)
            if p.returncode!=0:
                return dict(host=host,inspection_complete=False,ssh_exit_code=p.returncode)
            return dict(host=host,**json.loads(p.stdout))
        except (subprocess.TimeoutExpired,json.JSONDecodeError) as e:
            return dict(host=host,inspection_complete=False,error_type=type(e).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts=list(pool.map(inspect,HOSTS))
    report=dict(inspection_complete=all(h['inspection_complete'] for h in hosts),read_only=True,hosts=hosts,npu_tests_run=False)
    (base/'ep64-hcomm-locations.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if not report['inspection_complete']:
        failed=[{k:h[k] for k in ('host','search_exit_code','search_timed_out','search_error_lines','ssh_exit_code','error_type') if k in h}
                for h in hosts if not h['inspection_complete']]
        print(json.dumps(dict(inspection_complete=False,failed_hosts=failed,saved_report='ep64-hcomm-locations.json')),file=sys.stderr)
        raise SystemExit(1)
    encoded=json.dumps(report)
    if len(encoded.encode())>60000:
        for host in hosts:
            host['libraries']=[row for row in host['libraries'] if row['required_api_exported'] or row['headers_mentioning_required_api']]
        report['nonmatching_libraries_omitted']=True
        encoded=json.dumps(report)
    assert len(encoded.encode())<=60000, 'read_saved_discovery_report_output_too_large'
    print(encoded)


if __name__=='__main__':
    main()
