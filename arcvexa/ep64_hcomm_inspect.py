"""只读比较八机及既有源主机的 HCOMM 头文件和导出符号；不启动容器、不运行 NPU。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from ep64_preflight import HOSTS


REMOTE=r'''
import hashlib,io,json,os,re,signal,subprocess,tarfile
from pathlib import Path
signal.alarm(150)
api='HcommChannelGetRemoteMems'
cann=Path('/usr/local/Ascend/cann-9.2.0')
assert cann.is_dir()
def command(argv,timeout=30,**kwargs):
    p=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,**kwargs)
    return p.returncode,p.stdout
def symbols(path):
    code,data=command(['nm','-D','--defined-only',str(path)])
    names=[line.rsplit(None,1)[-1].split('@')[0] for line in data.decode(errors='replace').splitlines() if line.strip()]
    return dict(nm_exit_code=code,required_api_exported=api in names,
                related_exports=sorted(n for n in names if n.startswith('HcommChannel') and ('Mem' in n or 'Status' in n))[:24])
def header_info(data,path):
    text=data.decode(errors='replace')
    return dict(path=str(path),sha256=hashlib.sha256(data).hexdigest(),required_api_mentioned=api in text,
                related_names=sorted(set(re.findall(r'\bHcommChannel[A-Za-z0-9_]*(?:Mem|Status)[A-Za-z0-9_]*',text)))[:24])
seen=set()
headers=[]
for root in (cann/'include',cann/'aarch64-linux/include',cann/'aarch64-linux/asc/include'):
    if not root.is_dir(): continue
    for path in root.rglob('*.h'):
        if 'hcomm' not in str(path).lower() or not path.is_file(): continue
        real=path.resolve()
        if str(real) in seen: continue
        seen.add(str(real))
        headers.append(header_info(real.read_bytes(),real))
libraries=[]
seen_libs=set()
for folder in (cann/'lib64',cann/'aarch64-linux/lib64'):
    for path in folder.glob('libhcomm*.so*'):
        if not path.is_file(): continue
        real=path.resolve()
        if str(real) in seen_libs: continue
        seen_libs.add(str(real))
        with real.open('rb') as source: digest=hashlib.file_digest(source,'sha256').hexdigest()
        libraries.append(dict(path=str(real),sha256=digest,**symbols(real)))
versions=[]
for path in (cann/'version.cfg',cann/'version.info',cann/'aarch64-linux/ascend_toolkit_install.info',
             cann/'aarch64-linux/hcomm/version.info',cann/'share/info/hcomm/version.info'):
    if path.is_file():
        fields=[line.strip()[:200] for line in path.read_text(errors='replace').splitlines()
                if re.match(r'(?i)^(version|package_version|build|release|package_name)\s*[:=]',line.strip())]
        versions.append(dict(path=str(path),fields=fields[:8]))
result=dict(inspection_complete=True,read_only=True,cann_root=str(cann.resolve()),versions=versions,
            hcomm_headers_scanned=len(headers),resource_headers=[h for h in headers if Path(h['path']).name=='hcomm_res.h'],
            headers_mentioning_required_api=[h for h in headers if h['required_api_mentioned']],libraries=libraries,npu_tests_run=False)
if REFERENCE:
    name='arc-vexa-docker-8b395cbbbc3a-api-tilexr'
    code,data=command(['docker','container','inspect',name])
    container=json.loads(data)[0] if code==0 else None
    result['existing_container']=dict(name=name,exists=container is not None,state=container['State']['Status'] if container else None,started=False)
    if container:
        def copied(path):
            rc,raw=command(['docker','cp','-L',name+':'+path,'-'],timeout=45)
            if rc: return None
            with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
                members=[m for m in archive if m.isfile()]
                if len(members)!=1: return None
                return archive.extractfile(members[0]).read()
        home=copied('/etc/arcvexa/cann-home')
        if home:
            toolkit=home.decode().strip()
            assert toolkit.startswith('/usr/local/Ascend/') and '..' not in Path(toolkit).parts
            result['container_sdk_root']=toolkit
            for relative in ('include/hcomm/hcomm_res.h','aarch64-linux/include/hcomm/hcomm_res.h'):
                raw=copied(toolkit+'/'+relative)
                if raw is not None:
                    result['container_header']=header_info(raw,toolkit+'/'+relative)
                    break
            raw=copied(toolkit+'/lib64/libhcomm.so')
            if raw is not None:
                fd=os.memfd_create('arcvexa-hcomm-inspect')
                try:
                    with os.fdopen(os.dup(fd),'wb') as target: target.write(raw)
                    result['container_library']=dict(sha256=hashlib.sha256(raw).hexdigest(),
                        **symbols('/proc/'+str(os.getpid())+'/fd/'+str(fd)))
                finally: os.close(fd)
print(json.dumps(result))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args=parser.parse_args()
    if args.args_file: assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    env=dict(os.environ)
    env['PATH']=str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    def inspect(host):
        reference=host=='141.62.19.18'
        chosen=context['private_key_path'] if reference else str(key)
        code=('REFERENCE='+repr(reference)+'\n'+REMOTE).encode()
        with (base/('ep64-hcomm-inspect-'+host+'.log')).open('wb') as log:
            p=subprocess.run([context['ssh'],'-T','-i',chosen,'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                '-o','ConnectTimeout=15','root@'+host,'/usr/bin/python3.11 -B -' if reference else 'python3 -B -'],
                env=env,input=code,stdout=subprocess.PIPE,stderr=log,timeout=180)
            log.write(p.stdout)
        assert p.returncode==0 and p.stdout, 'read_only_sdk_inspection_failed'
        return dict(host=host,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts=list(pool.map(inspect,HOSTS+['141.62.19.18']))
    report=dict(inspection_complete=True,read_only=True,hosts=hosts,npu_tests_run=False)
    (base/'ep64-hcomm-inspection.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))


if __name__=='__main__': main()
