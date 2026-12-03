"""核对超时现场，测试 Windows 下载路径并准备可校验的 Linux/aarch64 wheel。"""
import concurrent.futures
import contextlib
import email
import hashlib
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


def opener(mode):
    proxy={} if mode=='direct' else dict(http=PROXY,https=PROXY)
    context=ssl.create_default_context() if mode=='direct' else ssl._create_unverified_context()
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxy),urllib.request.HTTPSHandler(context=context))


def metadata(package,version,mode):
    url='https://pypi.org/pypi/'+urllib.parse.quote(package,safe='')+'/'+urllib.parse.quote(version,safe='')+'/json'
    with opener(mode).open(url,timeout=20) as response:
        raw=response.read(1024*1024+1)
    assert len(raw)<=1024*1024,'package_metadata_too_large'
    return json.loads(raw)


def probe(mode,url):
    started=time.monotonic()
    try:
        request=urllib.request.Request(url,headers={'Range':'bytes=0-1048575'})
        with opener(mode).open(request,timeout=20) as response:
            sample=response.read(1048576)
        duration=time.monotonic()-started
        return dict(mode=mode,status='passed',bytes=len(sample),seconds=round(duration,3),
                    bytes_per_second=round(len(sample)/max(duration,.001)),tls_verification=mode=='direct')
    except Exception as exc:
        return dict(mode=mode,status='failed',error_type=type(exc).__name__)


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
        info=None
        metadata_failures=[]
        for mode in ('direct','proxy'):
            try:
                info=metadata('torch-npu','2.13.0rc1',mode)
                break
            except Exception as exc:
                metadata_failures.append(dict(mode=mode,error_type=type(exc).__name__))
        report['metadata_failures']=metadata_failures
        assert info is not None,'pypi_metadata_unavailable'
        matches=[item for item in info['urls'] if '-cp312-cp312-' in item['filename'] and
                 'manylinux' in item['filename'] and 'aarch64' in item['filename'] and item['filename'].endswith('.whl')]
        assert len(matches)==1,'ambiguous_torch_npu_wheel'
        candidate=matches[0]
        assert urllib.parse.urlsplit(candidate['url']).hostname=='files.pythonhosted.org'
        stage='download_path_probe'
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            probes=list(pool.map(lambda mode:probe(mode,candidate['url']),('direct','proxy')))
        report['download_probes']=probes
        working=[item for item in probes if item['status']=='passed' and item['bytes']==1048576]
        assert working,'no_working_windows_download_path'
        best=max(working,key=lambda item:item['bytes_per_second'])
        report['selected_mode']=best['mode']
        assert best['bytes_per_second']>=65536,'windows_download_path_still_slow'
        stage='download_wheels'
        args=[sys.executable,'-m','pip','download','--no-deps','--only-binary=:all:',
              '--platform','manylinux_2_28_aarch64','--platform','manylinux2014_aarch64',
              '--python-version','312','--implementation','cp','--abi','cp312',
              '--dest',str(destination),'--index-url','https://pypi.org/simple','--timeout','120']
        if best['mode']=='proxy':
            args+=['--proxy',PROXY,'--trusted-host','pypi.org','--trusted-host','files.pythonhosted.org']
        args+=list(SPECS)
        env=dict(os.environ,PIP_CONFIG_FILE=os.devnull,PIP_EXTRA_INDEX_URL='')
        for key in ('http_proxy','https_proxy','HTTP_PROXY','HTTPS_PROXY','all_proxy','ALL_PROXY',
                    'PIP_TRUSTED_HOST','PIP_PROXY','PIP_NO_INDEX','PIP_FIND_LINKS'):
            env.pop(key,None)
        with (base/'green-windows-wheel-download.log').open('wb') as log:
            downloaded=subprocess.run(args,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=1800,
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
            release=metadata(package['Name'],package['Version'],best['mode'])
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
