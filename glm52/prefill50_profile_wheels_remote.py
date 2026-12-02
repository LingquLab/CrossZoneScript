# Copyright (c) 2026 TileXR Project.
# Repack only deployment metadata for the GLM text profile; verify every runtime byte is unchanged.
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import zipfile
ROOT=Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
ENV=ROOT/'env'
assert json.loads((ROOT/'prefill50-vllm-install-1.json').read_text())['status']=='PASS'
receipt=ROOT/'prefill50-profile-wheels-1-receipt.json'
assert not receipt.exists(), 'inspect existing text deployment profile before replay'
receipt.write_text(json.dumps({'pid':os.getpid(),'started_unix':time.time(),'kernel_launch_requested':False}))
report={'status':'FAIL','phase':'prepare-private-profile-wheels','profile':'glm52-text-prefill-1','kernel_launch_requested':False,'runtime_import_tested':False,'disabled_features':['rfork','video'],'runtime_code_unchanged':False,'wheels':[]}
state=ROOT/'prefill50-profile-wheels-1.json'
def save():state.write_text(json.dumps(report))
def digest_file(path):
    digest=hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda:handle.read(8388608),b''):digest.update(block)
    return digest.hexdigest()
environment={k:v for k,v in os.environ.items() if not k.startswith('PIP_')}
proxy='http://proxyuk.huawei.com:8080'
environment.update({'HTTP_PROXY':proxy,'HTTPS_PROXY':proxy,'http_proxy':proxy,'https_proxy':proxy,'NO_PROXY':'','no_proxy':'','PIP_CONFIG_FILE':os.devnull,'PIP_CACHE_DIR':str(ROOT/'pip-cache'),'PIP_DISABLE_PIP_VERSION_CHECK':'1','TORCH_DEVICE_BACKEND_AUTOLOAD':'0','ARCTIC_INFERENCE_ENABLED':'0'})
python=[str(ENV/'bin/python'),'-I','-B']
try:
    save()
    built={'wheel':{'path':str(ROOT/'built-packages/prefill50-vllm-1/vllm-0.30.0+empty-cp311-cp311-linux_aarch64.whl'),'sha256':'f020e31dabff69d6403ff366bc056bfca693fd87a3db193f97fcea6be4c5f8e4'}}
    sources=[('vllm',Path(built['wheel']['path']),built['wheel']['sha256'],'opencv-python-headless','video'),('ascend',ROOT/'packages/vllm_ascend-0.30.0-cp311-cp311-manylinux_2_34_aarch64.whl','ce7dc778fe84687eeb0886362cf26427e6e935b6501677d88caee750e63c2cd6','fastapi','rfork')]
    output=ROOT/'private-profile-wheels-prefill50-1'
    output.mkdir()
    profile_paths=[]
    for kind,source,source_sha,dependency,extra in sources:
        assert digest_file(source)==source_sha
        work=ROOT/'private-profile-work-prefill50-1'/kind
        work.mkdir(parents=True)
        with (ROOT/('text-profile-unpack-'+kind+'-1.log')).open('wb') as handle:
            process=subprocess.run(python+['-m','wheel','unpack','--dest',str(work),str(source)],env=environment,stdout=handle,stderr=subprocess.STDOUT,timeout=90)
        assert process.returncode==0
        directories=[path for path in work.iterdir() if path.is_dir()]
        assert len(directories)==1
        unpacked=directories[0]
        metadata_files=list(unpacked.glob('*.dist-info/METADATA'))
        assert len(metadata_files)==1
        metadata=metadata_files[0]
        original=metadata.read_text()
        header,separator,body=original.partition('\n\n')
        assert separator
        lines=header.splitlines()
        matched=[i for i,line in enumerate(lines) if line.startswith('Requires-Dist: '+dependency)]
        assert len(matched)==1
        position=matched[0]
        old=lines[position]
        assert ';' not in old
        lines[position]=old+'; extra == "'+extra+'"'
        if 'Provides-Extra: '+extra not in lines:lines.append('Provides-Extra: '+extra)
        metadata.write_text('\n'.join(lines)+'\n\n'+body)
        with (ROOT/('text-profile-pack-'+kind+'-1.log')).open('wb') as handle:
            process=subprocess.run(python+['-m','wheel','pack','--build-number','1glmtext','--dest-dir',str(output),str(unpacked)],env=environment,stdout=handle,stderr=subprocess.STDOUT,timeout=90)
        assert process.returncode==0
        parts=source.name.split('-')
        assert len(parts)==5
        target=output/('-'.join(parts[:2]+['1glmtext']+parts[2:]))
        assert target.is_file()
        changed=[]
        before_digest=hashlib.sha256()
        after_digest=hashlib.sha256()
        with zipfile.ZipFile(source) as first,zipfile.ZipFile(target) as second:
            names={name for name in first.namelist() if not name.endswith('/')}
            assert names=={name for name in second.namelist() if not name.endswith('/')}
            for name in sorted(names):
                first_body=first.read(name)
                second_body=second.read(name)
                if first_body!=second_body:
                    assert '.dist-info/' in name and name.rsplit('/',1)[-1] in ['METADATA','WHEEL','RECORD']
                    changed.append(name.rsplit('/',1)[-1])
                if '.dist-info/' not in name:
                    before_digest.update(name.encode()+bytes([0])+hashlib.sha256(first_body).digest())
                    after_digest.update(name.encode()+bytes([0])+hashlib.sha256(second_body).digest())
        assert before_digest.digest()==after_digest.digest() and 'METADATA' in changed and 'RECORD' in changed
        report['wheels'].append({'package':kind,'path':str(target),'bytes':target.stat().st_size,'sha256':digest_file(target),'original_sha256':source_sha,'changed_metadata_files':changed,'runtime_payload_sha256':before_digest.hexdigest(),'runtime_bytes_unchanged':True,'optional_dependency':{'original':old.removeprefix('Requires-Dist: '),'profile':lines[position].removeprefix('Requires-Dist: ')}})
        profile_paths.append(str(target))
        save()
    report['runtime_code_unchanged']=True
    report['status']='TEXT_PROFILE_WHEELS_READY'
    report['phase']='finished'
except Exception as error:
    report['error_class']=type(error).__name__
    if isinstance(error,subprocess.TimeoutExpired):report['timeout_seconds']=error.timeout
save()
print(json.dumps(report))
raise SystemExit(0 if report['status']=='TEXT_PROFILE_WHEELS_READY' else 1)
