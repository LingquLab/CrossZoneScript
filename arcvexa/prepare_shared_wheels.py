"""核对超时现场，测试 Windows 下载路径并准备可校验的 Linux/aarch64 wheel。"""
import concurrent.futures
import contextlib
import email
import hashlib
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zipfile

from shared_progress import main as inspect_shared_progress


PROXY='http://141.1.209.5:9999'
SPECS=('torch-npu==2.13.0rc1','numpy==1.26.4','filelock','typing-extensions>=4.10',
       'sympy>=1.13.3','networkx>=2.5.1','jinja2','fsspec>=0.8.5','pyyaml','mpmath>=1.1,<1.4','markupsafe')
MIRRORS={'huawei':'https://repo.huaweicloud.com/repository/pypi/simple/',
         'tsinghua':'https://pypi.tuna.tsinghua.edu.cn/simple/'}
DOWNLOAD_HOSTS={'files.pythonhosted.org','pypi.org','repo.huaweicloud.com',
                'mirrors.huaweicloud.com','pypi.tuna.tsinghua.edu.cn'}


class ScopedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,request,fp,code,message,headers,newurl):
        parsed=urllib.parse.urlsplit(newurl)
        assert parsed.scheme=='https' and parsed.hostname in DOWNLOAD_HOSTS,'unexpected_download_redirect'
        return super().redirect_request(request,fp,code,message,headers,newurl)


def opener(mode):
    proxy={} if mode=='direct' else dict(http=PROXY,https=PROXY)
    context=ssl.create_default_context() if mode=='direct' else ssl._create_unverified_context()
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxy),urllib.request.HTTPSHandler(context=context),ScopedRedirect())


def metadata(package,version,mode):
    url='https://pypi.org/pypi/'+urllib.parse.quote(package,safe='')+'/'+urllib.parse.quote(version,safe='')+'/json'
    with opener(mode).open(url,timeout=20) as response:
        raw=response.read(1024*1024+1)
    assert len(raw)<=1024*1024,'package_metadata_too_large'
    return json.loads(raw)


def probe(label,url):
    started=time.monotonic()
    try:
        request=urllib.request.Request(url,headers={'Range':'bytes=0-262143'})
        with opener('proxy').open(request,timeout=20) as response:
            partial=response.status==206
            sample=response.read(262144)
        duration=time.monotonic()-started
        assert len(sample)==262144,'incomplete_download_probe'
        return dict(label=label,url=url,status='passed',bytes=len(sample),seconds=round(duration,3),
                    bytes_per_second=round(len(sample)/max(duration,.001)),range_supported=partial,
                    prefix_sha256=hashlib.sha256(sample[:65536]).hexdigest(),tls_verification=False)
    except Exception as exc:
        return dict(label=label,status='failed',error_type=type(exc).__name__)


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs=[]

    def handle_starttag(self,tag,attrs):
        if tag=='a':
            self.hrefs.extend(value for key,value in attrs if key=='href' and value)


def mirror_candidate(label,index,filename):
    try:
        with opener('proxy').open(index+'torch-npu/',timeout=15) as response:
            raw=response.read(2*1024*1024+1)
        assert len(raw)<=2*1024*1024,'mirror_index_too_large'
        parser=Links()
        parser.feed(raw.decode('utf-8'))
        urls=[urllib.parse.urljoin(index+'torch-npu/',href) for href in parser.hrefs
              if urllib.parse.unquote(urllib.parse.urlsplit(href).path).rsplit('/',1)[-1]==filename]
        assert urls,'wheel_missing_from_mirror'
        parsed=urllib.parse.urlsplit(urls[0])
        assert parsed.scheme=='https' and parsed.hostname in DOWNLOAD_HOSTS,'unexpected_wheel_host'
        return probe(label,urllib.parse.urlunsplit(parsed._replace(fragment='')))
    except Exception as exc:
        return dict(label=label,status='failed',error_type=type(exc).__name__)


def cached_prefix(base,context,target,destination):
    code=Path(__file__).with_name('wheel_cache_remote.py').read_bytes()
    code+=('\ninspect('+repr(target)+')\n').encode('utf-8')
    def inspect(host):
        command=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','root@'+host,'/usr/bin/python3.11 -B -']
        with (base/('green-wheel-cache-'+host+'.log')).open('wb') as log:
            checked=subprocess.run(command,input=code,stdout=subprocess.PIPE,stderr=log,timeout=120)
        assert checked.returncode==0,'remote_cache_inspection_failed'
        return dict(host=host,**json.loads(checked.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        observations=list(pool.map(inspect,context['hosts']))
    choices=[dict(host=item['host'],**match) for item in observations for match in item['matches']]
    if not choices:
        return None,observations
    best=max(choices,key=lambda item:item['size'])
    source=best['path']
    assert source.startswith('/home/c00996840/ai/ArcVexa/.arcvexa/') and not any(c in source for c in '\r\n\0'),'unexpected_cache_path'
    copied=destination/(target['filename']+'.cached-prefix')
    scp=str(Path(context['ssh']).with_name('scp.exe' if os.name=='nt' else 'scp'))
    command=[scp,'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
             '-o','ConnectTimeout=15','root@'+best['host']+':'+source,str(copied)]
    with (base/'green-wheel-cache-copy.log').open('wb') as log:
        subprocess.run(command,stdout=log,stderr=log,timeout=180,check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    assert copied.stat().st_size==best['size'],'cache_changed_during_copy'
    with copied.open('rb') as stream:
        assert hashlib.sha256(stream.read(65536)).hexdigest()==target['prefix_sha256'],'cache_prefix_mismatch'
    return copied,observations


def download_large_wheel(target,selected,destination,seed):
    final=destination/target['filename']
    def valid(path):
        if not path.is_file() or path.stat().st_size!=target['size']:
            return False
        digest=hashlib.sha256()
        with path.open('rb') as stream:
            while block:=stream.read(1024*1024):
                digest.update(block)
        return digest.hexdigest()==target['digests']['sha256']
    if final.exists():
        assert valid(final),'existing_wheel_integrity_mismatch'
        return dict(reused_complete_wheel=True,downloaded_bytes=0)
    assert selected['range_supported'],'download_range_unavailable'
    start=seed.stat().st_size if seed else 0
    parts=destination/'.parts'/target['digests']['sha256']
    parts.mkdir(parents=True,exist_ok=True)
    deadline=time.monotonic()+900
    def segment(bounds):
        first,last=bounds
        path=parts/(str(first)+'-'+str(last)+'.part')
        size=last-first+1
        if path.is_file() and path.stat().st_size==size:
            return path
        temporary=path.with_suffix('.pending')
        for attempt in range(2):
            try:
                request=urllib.request.Request(selected['url'],headers={'Range':f'bytes={first}-{last}'})
                with opener('proxy').open(request,timeout=30) as response,temporary.open('wb') as output:
                    assert response.status==206,'download_range_ignored'
                    assert response.headers.get('Content-Range')==f"bytes {first}-{last}/{target['size']}",'download_range_mismatch'
                    remaining=size
                    while remaining:
                        assert time.monotonic()<deadline,'segmented_download_deadline'
                        block=response.read(min(65536,remaining))
                        assert block,'incomplete_download_segment'
                        output.write(block)
                        remaining-=len(block)
                assert temporary.stat().st_size==size,'segment_size_mismatch'
                temporary.replace(path)
                return path
            except Exception:
                if attempt==1 or time.monotonic()>=deadline:
                    raise
    ranges=[(offset,min(offset+2*1024*1024,target['size'])-1) for offset in range(start,target['size'],2*1024*1024)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        chunks=list(pool.map(segment,ranges))
    assembled=destination/(target['filename']+'.verified-download')
    with assembled.open('wb') as output:
        for path in ([seed] if seed else [])+chunks:
            with path.open('rb') as stream:
                while block:=stream.read(1024*1024):
                    output.write(block)
    assert valid(assembled),'wheel_integrity_mismatch'
    assembled.replace(final)
    return dict(reused_complete_wheel=start==target['size'],cached_prefix_bytes=start,downloaded_bytes=target['size']-start,parallel_downloads=4)


def main():
    base=Path.cwd()
    captured=io.StringIO()
    with contextlib.redirect_stdout(captured):
        inspect_shared_progress()
    progress=json.loads(captured.getvalue())
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    source=Path(context['source'])
    assert source==Path('D:/cross_zone/ArcVexa')
    destination=source/'.arcvexa/wheelhouse/py312-aarch64'
    destination.mkdir(parents=True,exist_ok=True)
    report=dict(hosts=progress['hosts'],dependencies_installed=False,npu_tests_run=False,wheelhouse=str(destination))
    stage='metadata'
    try:
        info=metadata('torch-npu','2.13.0rc1','proxy')
        matches=[item for item in info['urls'] if '-cp312-cp312-' in item['filename'] and
                 'manylinux' in item['filename'] and 'aarch64' in item['filename'] and item['filename'].endswith('.whl')]
        assert len(matches)==1,'ambiguous_torch_npu_wheel'
        candidate=matches[0]
        assert urllib.parse.urlsplit(candidate['url']).hostname=='files.pythonhosted.org'
        stage='download_path_probe'
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futures=[pool.submit(probe,'pypi',candidate['url'])]
            futures += [pool.submit(mirror_candidate,label,index,candidate['filename']) for label,index in MIRRORS.items()]
            probes=[future.result() for future in futures]
        report['download_probes']=[{key:value for key,value in item.items() if key not in ('url','prefix_sha256')} for item in probes]
        working=[item for item in probes if item['status']=='passed' and item['range_supported']]
        assert working,'no_working_windows_download_path'
        official=next((item for item in working if item['label']=='pypi'),None)
        assert official is not None,'official_wheel_prefix_unavailable'
        working=[item for item in working if item['prefix_sha256']==official['prefix_sha256']]
        best=max(working,key=lambda item:item['bytes_per_second'])
        report['selected_mode']=best['label']
        candidate['prefix_sha256']=official['prefix_sha256']
        stage='reuse_project_cache'
        seed,observations=cached_prefix(base,context,candidate,destination)
        report['cache_observations']=observations
        stage='download_torch_npu'
        report['large_wheel']=download_large_wheel(candidate,best,destination,seed)
        stage='download_wheels'
        args=[sys.executable,'-m','pip','download','--no-deps','--only-binary=:all:',
              '--platform','manylinux_2_28_aarch64','--platform','manylinux2014_aarch64',
              '--python-version','312','--implementation','cp','--abi','cp312',
              '--dest',str(destination),'--index-url',MIRRORS.get(best['label'],'https://pypi.org/simple'),'--timeout','120',
              '--proxy',PROXY]
        for host in sorted(DOWNLOAD_HOSTS):
            args+=['--trusted-host',host]
        args+=list(SPECS[1:])
        env=dict(os.environ,PIP_CONFIG_FILE=os.devnull,PIP_EXTRA_INDEX_URL='')
        for key in ('http_proxy','https_proxy','HTTP_PROXY','HTTPS_PROXY','all_proxy','ALL_PROXY',
                    'PIP_TRUSTED_HOST','PIP_PROXY','PIP_NO_INDEX','PIP_FIND_LINKS'):
            env.pop(key,None)
        with (base/'green-windows-wheel-download.log').open('wb') as log:
            downloaded=subprocess.run(args,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=1500,
                                      creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        assert downloaded.returncode==0,'pip_wheel_download_failed'
        stage='verify_wheels'
        verified=[]
        for path in destination.glob('*.whl'):
            with zipfile.ZipFile(path) as wheel:
                entry=next(name for name in wheel.namelist() if name.endswith('.dist-info/METADATA'))
                package=email.message_from_bytes(wheel.read(entry))
            name=package['Name'].lower().replace('_','-')
            expected={spec.split('=')[0].split('>')[0] for spec in SPECS}
            if name not in expected:
                continue
            release=metadata(package['Name'],package['Version'],'proxy')
            records=[item for item in release['urls'] if item['filename']==path.name]
            assert len(records)==1,'wheel_not_in_official_release'
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            assert digest==records[0]['digests']['sha256'] and path.stat().st_size==records[0]['size'],'wheel_integrity_mismatch'
            verified.append(dict(package=name,version=package['Version'],filename=path.name,size=path.stat().st_size,sha256=digest))
        assert {item['package'] for item in verified}==expected,'wheel_set_incomplete'
        (destination/'manifest.json').write_text(json.dumps(dict(specs=SPECS,wheels=verified),indent=2),encoding='utf-8')
        report.update(status='passed',wheels=verified)
    except Exception as exc:
        report.update(status='failed',failed_stage=stage,error_type=type(exc).__name__,
                      reason=str(exc) if isinstance(exc,AssertionError) else None,logs_saved_locally=True)
    (base/'green-windows-wheel-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if report['status']!='passed':
        failure={key:report[key] for key in ('status','failed_stage','error_type','reason',
                                            'metadata_failures','download_probes','selected_mode') if key in report}
        failure['hosts']=[{key:host[key] for key in ('host','commit','packages','processes') if key in host}
                          for host in progress['hosts']]
        failure.update(logs_saved_locally=True,dependencies_installed=False,npu_tests_run=False)
        print(json.dumps(failure),file=sys.stderr)
        return 1
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
