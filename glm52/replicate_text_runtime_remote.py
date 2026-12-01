# Copyright (c) 2026 TileXR Project.
# Install the verified text runtime on the second node; no model or device operations.
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time

ROOT=Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
proof=json.loads(sys.argv[1])
assert proof['verified'] is True
archive=ROOT/'runtime-replica-1.tar'
assert archive.stat().st_size==proof['bytes'] and hashlib.sha256(archive.read_bytes()).hexdigest()==proof['sha256']
assert json.loads((ROOT/'mirror-framework-1.json').read_text())['status']=='LOCAL_FRAMEWORK_INSTALLED'
receipt=ROOT/'runtime-replica-1-receipt.json'
with receipt.open('x') as handle:json.dump({'pid':os.getpid(),'started_unix':time.time(),'kernel_launch_requested':False},handle)
report={'status':'FAIL','phase':'unpack-verified-runtime','kernel_launch_requested':False,
        'runtime_import_tested':False,'source_port':31815,'target_port':31414,'artifacts':[]}
try:
    output=ROOT/'runtime-replica-1'
    output.mkdir(exist_ok=False)
    with tarfile.open(archive,'r') as bundle:
        members=bundle.getmembers()
        assert len(members)==5
        for member in members:
            assert member.isfile() and Path(member.name).name==member.name
            assert member.name.endswith('.whl') or member.name in ['constraints.txt','profile.json']
            assert member.size<30000000
            with (output/member.name).open('xb') as handle:handle.write(bundle.extractfile(member).read())
    exported=json.loads((output/'profile.json').read_text())
    assert exported['source_imports_passed'] and exported['runtime_code_unchanged']
    wheels=[]
    for entry in exported['wheels']:
        path=output/entry['name']
        assert path.stat().st_size==entry['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest()==entry['sha256']
        wheels.append(str(path))
        report['artifacts'].append(entry)
    triton=ROOT/'packages/triton_ascend-3.6.0.post2-cp311-cp311-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl'
    digest=hashlib.sha256()
    with triton.open('rb') as handle:
        for block in iter(lambda:handle.read(8388608),b''):digest.update(block)
    assert digest.hexdigest()=='97dc8bfeefae48583c09b13e0d7ee67fd398b1e956ccce0680c566fcf652bbf5'
    environment={k:v for k,v in os.environ.items() if not k.startswith('PIP_')}
    proxy='http://proxyuk.huawei.com:8080'
    environment.update({'HTTP_PROXY':proxy,'HTTPS_PROXY':proxy,'http_proxy':proxy,'https_proxy':proxy,
                        'NO_PROXY':'','no_proxy':'','PIP_CONFIG_FILE':os.devnull,'PIP_DISABLE_PIP_VERSION_CHECK':'1',
                        'PIP_CACHE_DIR':str(ROOT/'pip-cache'),'TORCH_DEVICE_BACKEND_AUTOLOAD':'0','ARCTIC_INFERENCE_ENABLED':'0'})
    python=[str(ROOT/'env/bin/python'),'-I','-B']
    report['phase']='install-matching-text-runtime'
    command=python+['-m','pip','install','--only-binary=:all:','--constraint',str(output/'constraints.txt'),
                    '--index-url','https://mirrors.huaweicloud.com/repository/pypi/simple',
                    '--extra-index-url','https://mirrors.huaweicloud.com/ascend/repos/pypi',
                    '--trusted-host','mirrors.huaweicloud.com','--timeout','40','--retries','1',
                    '--report',str(ROOT/'runtime-replica-1-pip-report.json')]+wheels+[str(triton),
                    'fastapi[standard]>=0.133,<0.137','starlette>=1.0.1,<2','opencv-python-headless==4.11.0.86']
    with (ROOT/'runtime-replica-1-install.log').open('wb') as handle:
        process=subprocess.run(command,env=environment,stdout=handle,stderr=subprocess.STDOUT,timeout=1800)
    report['pip_install_exit_code']=process.returncode
    assert process.returncode==0
    process=subprocess.run(python+['-m','pip','check'],env=environment,capture_output=True,text=True,timeout=60)
    (ROOT/'runtime-replica-1-pip-check.log').write_text(process.stdout+process.stderr)
    report['pip_check_exit_code']=process.returncode
    assert process.returncode==0
    probe="import importlib.metadata as m,json;names="+repr(list(exported['versions']))+";print(json.dumps({n:m.version(n) for n in names}))"
    process=subprocess.run(python+['-c',probe],env=environment,capture_output=True,text=True,timeout=30)
    assert process.returncode==0
    report['packages']=json.loads(process.stdout)
    assert report['packages']==exported['versions']
    report['status']='TEXT_PREFILL_DEPENDENCIES_CONFIGURED'
    report['phase']='finished'
    report['runtime_code_unchanged']=True
    (ROOT/'deployment-profile-glm52-text-1.json').write_text(json.dumps(report))
except Exception as error:report['error_class']=type(error).__name__
(ROOT/'runtime-replica-1.json').write_text(json.dumps(report))
print(json.dumps(report))
raise SystemExit(0 if report['status']=='TEXT_PREFILL_DEPENDENCIES_CONFIGURED' else 1)
