# Copyright (c) 2026 TileXR Project.
# Follow the upstream two-stage package order on one host, preserving all package metadata.
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import time
import zipfile
ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
ENV = ROOT / 'env'
previous = json.loads((ROOT / 'vllm-empty-build-1.json').read_text())
assert previous['status'] == 'EMPTY_VLLM_WHEEL_BUILT'
receipt = ROOT / 'engine-candidate-1-receipt.json'
assert not receipt.exists(), 'inspect prior candidate deployment before replay'
receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time(), 'kernel_launch_requested': False}))
report = {'status': 'FAIL', 'phase': 'verify-engine-artifacts', 'kernel_launch_requested': False, 'runtime_import_tested': False, 'package_metadata_modified': False, 'source_commit': previous['source_commit']}
state = ROOT / 'engine-candidate-1.json'
def save():
    state.write_text(json.dumps(report))
def digest_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda:handle.read(8388608), b''):
            digest.update(block)
    return digest.hexdigest()
try:
    save()
    vllm = Path(previous['wheel']['path'])
    assert vllm.is_file() and digest_file(vllm) == previous['wheel']['sha256']
    plugin = ROOT / 'packages/vllm_ascend-0.30.0-cp311-cp311-manylinux_2_34_aarch64.whl'
    triton = ROOT / 'packages/triton_ascend-3.6.0.post2-cp311-cp311-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl'
    assert digest_file(plugin) == 'ce7dc778fe84687eeb0886362cf26427e6e935b6501677d88caee750e63c2cd6'
    assert digest_file(triton) == '97dc8bfeefae48583c09b13e0d7ee67fd398b1e956ccce0680c566fcf652bbf5'
    with zipfile.ZipFile(vllm) as package:
        assert b'GlmMoeDsaForCausalLM' in package.read('vllm/model_executor/models/registry.py')
    environment = {k:v for k,v in os.environ.items() if not k.startswith('PIP_')}
    proxy = 'http://proxyuk.huawei.com:8080'
    environment.update({'HTTP_PROXY':proxy,'HTTPS_PROXY':proxy,'http_proxy':proxy,'https_proxy':proxy,'NO_PROXY':'','no_proxy':'','PIP_CONFIG_FILE':os.devnull,'PIP_CACHE_DIR':str(ROOT/'pip-cache'),'PIP_DISABLE_PIP_VERSION_CHECK':'1','TORCH_DEVICE_BACKEND_AUTOLOAD':'0'})
    command = [str(ENV/'bin/python'),'-I','-B','-m','pip','install','--only-binary=:all:','--index-url','https://mirrors.huaweicloud.com/repository/pypi/simple','--trusted-host','mirrors.huaweicloud.com','--constraint',str(ROOT/'framework-constraints.txt'),'--timeout','40','--retries','1']
    report['phase'] = 'install-vllm-and-common-dependencies'
    save()
    with (ROOT/'engine-candidate-vllm-1.log').open('wb') as handle:
        process = subprocess.run(command + ['--report',str(ROOT/'engine-candidate-vllm-1-report.json'),str(vllm)], env=environment,stdout=handle,stderr=subprocess.STDOUT,timeout=1500)
    report['vllm_pip_exit_code'] = process.returncode
    assert process.returncode == 0, 'vLLM package installation failed'
    report['phase'] = 'install-ascend-and-triton-dependencies'
    save()
    with (ROOT/'engine-candidate-ascend-1.log').open('wb') as handle:
        process = subprocess.run(command + ['--extra-index-url','https://mirrors.huaweicloud.com/ascend/repos/pypi','--report',str(ROOT/'engine-candidate-ascend-1-report.json'),str(plugin),str(triton)], env=environment,stdout=handle,stderr=subprocess.STDOUT,timeout=1500)
    report['ascend_pip_exit_code'] = process.returncode
    assert process.returncode == 0, 'Ascend package installation failed'
    report['phase'] = 'record-installed-versions-and-dependency-check'
    save()
    probe = "import importlib.metadata as m,json;names=['torch','torch-npu','vllm','vllm-ascend','triton-ascend','triton','transformers','numpy','fastapi','starlette','opencv-python-headless'];d={};\nfor n in names:\n try:d[n]=m.version(n)\n except m.PackageNotFoundError:d[n]=None\nprint(json.dumps(d))"
    process = subprocess.run([str(ENV/'bin/python'),'-I','-B','-c',probe],env=environment,capture_output=True,text=True,timeout=30)
    assert process.returncode == 0
    report['packages'] = json.loads(process.stdout)
    assert report['packages']['torch'].split('+')[0] == '2.10.0' and report['packages']['torch-npu'] == '2.10.0.post7'
    assert report['packages']['vllm'] == '0.30.0+empty' and report['packages']['vllm-ascend'] == '0.30.0' and report['packages']['triton-ascend'] == '3.6.0.post2'
    process = subprocess.run([str(ENV/'bin/python'),'-I','-B','-m','pip','check'],env=environment,capture_output=True,text=True,timeout=60)
    (ROOT/'engine-candidate-pip-check-1.log').write_text(process.stdout + process.stderr)
    report['pip_check_exit_code'] = process.returncode
    report['dependency_check_lines'] = [line[:400] for line in process.stdout.splitlines() if len(line)<500][:12]
    (ROOT/'engine-candidate-versions-1.json').write_text(json.dumps(report['packages']))
    report['phase'] = 'finished'
    report['status'] = 'ENGINE_CANDIDATE_INSTALLED_RUNTIME_UNVERIFIED'
except Exception as error:
    report['error_class'] = type(error).__name__
    if isinstance(error,subprocess.TimeoutExpired):
        report['timeout_seconds'] = error.timeout
save()
print(json.dumps(report))
raise SystemExit(0 if report['status']=='ENGINE_CANDIDATE_INSTALLED_RUNTIME_UNVERIFIED' else 1)
