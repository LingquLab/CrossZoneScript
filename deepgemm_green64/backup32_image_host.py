"""将实际验证的32p源码及wheel封入独立镜像，保存归档和验证记录。"""
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import time

BASE='deepep-tilexr-pr3:VERIFIED-8P-16P-MTE-CLOS-URMA-20261212'
BASE_ID='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
TAG='deepep-tilexr-pr3:VERIFIED-32P-MTE-CLOS-URMA-20261212'
ROOT=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212')
WORK=ROOT/'work/ep32-6eecf7c3b0db'
IMAGES=ROOT/'images'
FINAL=IMAGES/'deepep-tilexr-pr3-VERIFIED-32P-MTE-CLOS-URMA-20261212.tar'


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for data in iter(lambda:stream.read(8*1024**2),b''):
            h.update(data)
    return h.hexdigest()


def docker(args,timeout=30):
    r=subprocess.run(['docker',*args],capture_output=True,text=True,timeout=timeout)
    if r.returncode:
        raise RuntimeError('docker '+args[0]+' failed; '+r.stderr[-700:])
    return r.stdout.strip()


def stage(value):
    path=IMAGES/'verified32-backup-stage.json'
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(stage=value,tag=TAG,updated=time.time()))+'\n')
    temp.replace(path)


def main():
    lock=(IMAGES/'verified32-backup.lock').open('a+')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert EVIDENCE['status']=='PASS' and EVIDENCE['world_size']==32 and EVIDENCE['mte_urma_output_sha256_match']
    build=json.loads((WORK/'build-result.json').read_text())
    assert build['candidate']==EVIDENCE['candidate']=='6eecf7c3b0dbc57b4468be31de391053ed5d8201'
    assert build['wheel_sha256']==EVIDENCE['wheel_sha256']=='06ebbfd75e4b999f23614bea103aea27cd3f4375057e9a4e632ede4256b5a81b'
    marker=FINAL.with_suffix('.json')
    if FINAL.is_file():
        report=json.loads(marker.read_text())
        assert report['tag']==TAG and digest(FINAL)==report['archive_sha256']
        print(json.dumps(report));return
    assert docker(['image','inspect','--format','{{.Id}}',BASE])==BASE_ID
    wheel=WORK/'wheels'/Path(build['wheel']).name
    assert digest(wheel)==build['wheel_sha256']
    assert digest(WORK/'source.tar')==build['source_archive_sha256']
    evidence_path=IMAGES/'deepep-tilexr-pr3-VERIFIED-32P-records-20261212.json'
    evidence_path.write_text(json.dumps(EVIDENCE,indent=2)+'\n')
    with tempfile.TemporaryDirectory(dir=IMAGES,prefix='.backup32-') as temporary:
        context=Path(temporary)
        shutil.copyfile(WORK/'source.tar',context/'source.tar')
        shutil.copyfile(wheel,context/wheel.name)
        shutil.copyfile(WORK/'source/csrc/apis/aclnn.hpp',context/'aclnn.hpp')
        shutil.copyfile(WORK/'source/deep_gemm/__init__.py',context/'init.py')
        meta=json.loads((IMAGES/'rootfs/opt/pr3/build.json').read_text())
        meta.update(candidate=build['candidate'],source_tree=build['source_tree'],
                    source_archive_sha256=build['source_archive_sha256'],wheel_sha256=build['wheel_sha256'],
                    compatibility_patches=build['compatibility_patches'],base_image=BASE_ID,
                    verified_world_sizes=[32],tokens_per_rank=32,rounds=3)
        (context/'build.json').write_text(json.dumps(meta,indent=2)+'\n')
        (context/'Dockerfile').write_text(
            'FROM '+BASE+'\nUSER root\nWORKDIR /opt/pr3\n'
            'ADD source.tar /opt/pr3/DeepGEMM-Ascend/\n'
            'COPY aclnn.hpp /opt/pr3/DeepGEMM-Ascend/csrc/apis/aclnn.hpp\n'
            'COPY init.py /opt/pr3/DeepGEMM-Ascend/deep_gemm/__init__.py\n'
            'COPY '+wheel.name+' /opt/pr3/wheels/'+wheel.name+'\n'
            'RUN /opt/pr3/venv/bin/python3 -m pip --disable-pip-version-check install --no-cache-dir --no-index --no-deps --ignore-installed /opt/pr3/wheels/'+wheel.name+'\n'
            'COPY build.json /opt/pr3/build.json\n'
            'ENV PYTHONPATH=/opt/pr3/venv/lib/python3.12/site-packages:/usr/local/python3.12.16/lib/python3.12/site-packages\n'
            'LABEL org.opencontainers.image.revision="'+build['candidate']+'"\n'
            'ENTRYPOINT ["/bin/sleep"]\nCMD ["infinity"]\n')
        stage('building_standalone_32p_image')
        import os
        with (IMAGES/'verified32-backup.log').open('ab') as log:
            compiled=subprocess.run(['docker','build','--network=none','--pull=false','-t',TAG,str(context)],
                                    stdin=subprocess.DEVNULL,stdout=log,stderr=log,timeout=600,
                                    env=dict(os.environ,DOCKER_BUILDKIT='0'))
        assert compiled.returncode==0,'image build failed; inspect verified32-backup.log'
        info=json.loads(docker(['image','inspect',TAG]))[0]
        probe="""import hashlib,importlib.metadata as m,json,pathlib,zipfile
root=pathlib.Path('/opt/pr3')
meta=json.loads((root/'build.json').read_text())
wheel,=(root/'wheels').glob('deep_gemm-*.whl')
assert hashlib.sha256(wheel.read_bytes()).hexdigest()==meta['wheel_sha256']
pkg=m.distribution('deep_gemm')
with zipfile.ZipFile(wheel) as archive:
    for name in archive.namelist():
        if name.startswith('deep_gemm/') and not name.endswith('/'):
            installed=pathlib.Path(pkg.locate_file(name))
            assert installed.is_relative_to(root/'venv') and hashlib.sha256(installed.read_bytes()).digest()==hashlib.sha256(archive.read(name)).digest(),name
assert hashlib.sha256((root/'TileXR/install/lib64/libtile-comm.so').read_bytes()).hexdigest()==meta['sdk_library_sha256']
assert (root/'DeepGEMM-Ascend/csrc/backends/tilexr_topology.hpp').is_file()
print('verified')
"""
        assert docker(['run','--rm','--network=none','--entrypoint','/opt/pr3/venv/bin/python3',TAG,'-c',probe],120)=='verified'
        stage('saving_verified32_archive')
        saved=context/FINAL.name
        with (IMAGES/'verified32-backup.log').open('ab') as log:
            saved_status=subprocess.run(['docker','image','save','--output',str(saved),TAG],
                                        stdin=subprocess.DEVNULL,stdout=log,stderr=log,timeout=1800)
        assert saved_status.returncode==0,'image save failed; inspect verified32-backup.log'
        with tarfile.open(saved,'r:') as archive:
            row,=[row for row in json.load(archive.extractfile('manifest.json')) if TAG in row.get('RepoTags',[])]
            assert 'sha256:'+hashlib.sha256(archive.extractfile(row['Config']).read()).hexdigest()==info['Id']
        stage('hashing_verified32_archive')
        checksum=digest(saved)
        report=dict(tag=TAG,image_id=info['Id'],base_image=BASE_ID,candidate=build['candidate'],
                    archive=str(FINAL),archive_bytes=saved.stat().st_size,archive_sha256=checksum,
                    wheel_sha256=build['wheel_sha256'],validation_records=str(evidence_path),
                    standalone_code_and_wheel=True,npu_workloads_started=False)
        pending=context/marker.name
        pending.write_text(json.dumps(report,indent=2)+'\n')
        saved.rename(FINAL);pending.replace(marker)
        Path(str(FINAL)+'.sha256').write_text(checksum+'  '+FINAL.name+'\n')
        stage('completed')
        print(json.dumps(report),flush=True)


if __name__=='__main__':
    main()
