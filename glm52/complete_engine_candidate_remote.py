# Copyright (c) 2026 TileXR Project.
# Build the required CPU-only Arctic source distribution and continue only the failed Ascend phase.
import hashlib
import json
import os
from pathlib import Path
import ssl
import subprocess
import time
import urllib.request
import zipfile
ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
ENV = ROOT / 'env'
previous = json.loads((ROOT/'engine-candidate-1.json').read_text())
assert previous['status']=='FAIL' and previous['phase']=='install-ascend-and-triton-dependencies' and previous['vllm_pip_exit_code']==0
previous_receipt=json.loads((ROOT/'engine-candidate-1-receipt.json').read_text())
assert not Path('/proc',str(previous_receipt['pid'])).exists(), 'previous candidate controller still present'
receipt=ROOT/'engine-candidate-2-receipt.json'
assert not receipt.exists(), 'inspect earlier candidate completion before replay'
receipt.write_text(json.dumps({'pid':os.getpid(),'started_unix':time.time(),'kernel_launch_requested':False}))
report={'status':'FAIL','phase':'verify-installed-vllm-and-build-protobuf','kernel_launch_requested':False,'runtime_import_tested':False,'package_metadata_modified':False,'source_commit':previous['source_commit'],'vllm_installation_reused':True}
state=ROOT/'engine-candidate-2.json'
def save():state.write_text(json.dumps(report))
def digest_file(path):
    digest=hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda:handle.read(8388608),b''):digest.update(block)
    return digest.hexdigest()
try:
    save()
    environment={k:v for k,v in os.environ.items() if not k.startswith('PIP_')}
    proxy='http://proxyuk.huawei.com:8080'
    environment.update({'HTTP_PROXY':proxy,'HTTPS_PROXY':proxy,'http_proxy':proxy,'https_proxy':proxy,'NO_PROXY':'','no_proxy':'','PIP_CONFIG_FILE':os.devnull,'PIP_CACHE_DIR':str(ROOT/'pip-cache'),'PIP_DISABLE_PIP_VERSION_CHECK':'1','TORCH_DEVICE_BACKEND_AUTOLOAD':'0','ARCTIC_INFERENCE_PRECOMPILED_OPS':'0','ARCTIC_INFERENCE_ENABLED':'0','ARCTIC_MINIMAL_BUILD':'0','CMAKE_BUILD_PARALLEL_LEVEL':'2','CMAKE_ARGS':'-DPython_EXECUTABLE='+str(ENV/'bin/python'),'PATH':str(ENV/'bin')+os.pathsep+os.environ.get('PATH','')})
    probe="import importlib.metadata as m,json;print(json.dumps({n:m.version(n) for n in ['torch','torch-npu','vllm','protobuf']}))"
    process=subprocess.run([str(ENV/'bin/python'),'-I','-B','-c',probe],env=environment,capture_output=True,text=True,timeout=30)
    assert process.returncode==0
    versions=json.loads(process.stdout)
    assert versions['torch'].split('+')[0]=='2.10.0' and versions['torch-npu']=='2.10.0.post7' and versions['vllm']=='0.30.0+empty'
    protobuf_pin=ROOT/'arctic-build-protobuf-pin.txt'
    protobuf_pin.write_text('protobuf=='+versions['protobuf']+'\n')
    command=[str(ENV/'bin/python'),'-I','-B','-m','pip','install','--only-binary=:all:','--index-url','https://mirrors.huaweicloud.com/repository/pypi/simple','--trusted-host','mirrors.huaweicloud.com','--constraint',str(ROOT/'framework-constraints.txt'),'--timeout','40','--retries','1']
    report['phase']='install-arctic-cpu-build-tools'
    save()
    with (ROOT/'arctic-build-tools-1.log').open('wb') as handle:
        process=subprocess.run(command+['--constraint',str(protobuf_pin),'--report',str(ROOT/'arctic-build-tools-1-report.json'),'nanobind==2.9.2','grpcio-tools'],env=environment,stdout=handle,stderr=subprocess.STDOUT,timeout=600)
    report['arctic_build_tools_exit_code']=process.returncode
    assert process.returncode==0
    report['phase']='download-verified-arctic-source'
    save()
    archive=ROOT/'sources/arctic_inference-0.1.1.tar.gz'
    source_sha='36857e2fbe3ead34821a04be98dfab95086050c1e38199c8fdfe308234fdcf63'
    if not archive.is_file():
        url='https://mirrors.huaweicloud.com/repository/pypi/packages/2a/d2/3bcebda042d08cfa0f35a2bbc6dd168d60fea60b6678824665c7a3665418/arctic_inference-0.1.1.tar.gz'
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({'http':proxy,'https':proxy}),urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
        with opener.open(url,timeout=30) as response:body=response.read(122019)
        assert len(body)==122018 and hashlib.sha256(body).hexdigest()==source_sha
        with archive.open('xb') as handle:handle.write(body)
    assert archive.stat().st_size==122018 and digest_file(archive)==source_sha
    report['arctic_source']={'version':'0.1.1','bytes':122018,'sha256':source_sha,'verified':True,'cuda_extensions_requested':False}
    report['phase']='build-arctic-cpu-wheel'
    save()
    output=ROOT/'built-packages/arctic-011-1'
    output.mkdir(parents=True)
    with (ROOT/'arctic-wheel-build-1.log').open('wb') as handle:
        process=subprocess.run([str(ENV/'bin/python'),'-I','-B','-m','pip','wheel','--no-deps','--no-build-isolation','--wheel-dir',str(output),str(archive)],env=environment,stdout=handle,stderr=subprocess.STDOUT,timeout=900)
    report['arctic_wheel_build_exit_code']=process.returncode
    assert process.returncode==0
    candidates=list(output.glob('arctic_inference-0.1.1-*.whl'))
    assert len(candidates)==1
    wheel=candidates[0]
    with zipfile.ZipFile(wheel) as package:
        assert any(name.startswith('arctic_inference/suffix_decoding/_C') and name.endswith('.so') for name in package.namelist())
        assert not any(name.startswith('arctic_inference/custom_ops') and name.endswith('.so') for name in package.namelist())
    report['arctic_wheel']={'path':str(wheel),'bytes':wheel.stat().st_size,'sha256':digest_file(wheel)}
    report['phase']='install-built-arctic-wheel'
    save()
    with (ROOT/'arctic-wheel-install-1.log').open('wb') as handle:
        process=subprocess.run([str(ENV/'bin/python'),'-I','-B','-m','pip','install','--no-deps','--no-index',str(wheel)],env=environment,stdout=handle,stderr=subprocess.STDOUT,timeout=120)
    report['arctic_install_exit_code']=process.returncode
    assert process.returncode==0
    report['phase']='continue-ascend-and-triton-dependencies'
    save()
    plugin=ROOT/'packages/vllm_ascend-0.30.0-cp311-cp311-manylinux_2_34_aarch64.whl'
    triton=ROOT/'packages/triton_ascend-3.6.0.post2-cp311-cp311-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl'
    assert digest_file(plugin)=='ce7dc778fe84687eeb0886362cf26427e6e935b6501677d88caee750e63c2cd6'
    assert digest_file(triton)=='97dc8bfeefae48583c09b13e0d7ee67fd398b1e956ccce0680c566fcf652bbf5'
    with (ROOT/'engine-candidate-ascend-2.log').open('wb') as handle:
        process=subprocess.run(command+['--extra-index-url','https://mirrors.huaweicloud.com/ascend/repos/pypi','--report',str(ROOT/'engine-candidate-ascend-2-report.json'),str(plugin),str(triton)],env=environment,stdout=handle,stderr=subprocess.STDOUT,timeout=1500)
    report['ascend_pip_exit_code']=process.returncode
    assert process.returncode==0
    report['phase']='record-installed-versions-and-dependency-check'
    save()
    probe="import importlib.metadata as m,json;ns=['torch','torch-npu','vllm','vllm-ascend','triton-ascend','triton','arctic-inference','transformers','numpy','fastapi','starlette','mcp','opencv-python-headless'];d={};\nfor n in ns:\n try:d[n]=m.version(n)\n except m.PackageNotFoundError:d[n]=None\nprint(json.dumps(d))"
    process=subprocess.run([str(ENV/'bin/python'),'-I','-B','-c',probe],env=environment,capture_output=True,text=True,timeout=30)
    assert process.returncode==0
    report['packages']=json.loads(process.stdout)
    assert report['packages']['torch'].split('+')[0]=='2.10.0' and report['packages']['torch-npu']=='2.10.0.post7'
    assert report['packages']['vllm']=='0.30.0+empty' and report['packages']['vllm-ascend']=='0.30.0' and report['packages']['triton-ascend']=='3.6.0.post2' and report['packages']['arctic-inference']=='0.1.1'
    process=subprocess.run([str(ENV/'bin/python'),'-I','-B','-m','pip','check'],env=environment,capture_output=True,text=True,timeout=60)
    (ROOT/'engine-candidate-pip-check-2.log').write_text(process.stdout+process.stderr)
    report['pip_check_exit_code']=process.returncode
    report['dependency_check_lines']=[line[:400] for line in process.stdout.splitlines() if len(line)<500][:12]
    (ROOT/'engine-candidate-versions-2.json').write_text(json.dumps(report['packages']))
    report['phase']='finished'
    report['status']='ENGINE_CANDIDATE_INSTALLED_RUNTIME_UNVERIFIED'
except Exception as error:
    report['error_class']=type(error).__name__
    if isinstance(error,subprocess.TimeoutExpired):report['timeout_seconds']=error.timeout
save()
print(json.dumps(report))
raise SystemExit(0 if report['status']=='ENGINE_CANDIDATE_INSTALLED_RUNTIME_UNVERIFIED' else 1)
