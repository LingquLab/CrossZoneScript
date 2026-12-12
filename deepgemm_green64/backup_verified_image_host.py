"""在54备份已通过8p和16p的镜像，保留原镜像ID并保存验证记录。"""
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import time

IMAGE='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
TAG='deepep-tilexr-pr3:VERIFIED-8P-16P-MTE-CLOS-URMA-20261212'
DIRECTORY=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images')
ARCHIVE=DIRECTORY/'deepep-tilexr-pr3-VERIFIED-8P-16P-MTE-CLOS-URMA-20261212.tar'
MARKER=ARCHIVE.with_suffix('.json')
evidence=DIRECTORY/'deepep-tilexr-pr3-VERIFIED-8P-16P-records-20261212'


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for data in iter(lambda:stream.read(8*1024**2),b''):
            h.update(data)
    return h.hexdigest()


def docker(*args, optional=False, timeout=30):
    result=subprocess.run(['docker',*args],capture_output=True,text=True,timeout=timeout)
    if result.returncode:
        if optional:return None
        raise RuntimeError('docker '+args[0]+' failed: '+result.stderr[-600:])
    return result.stdout.strip()


def update(stage):
    target=DIRECTORY/'verified-backup-stage.json'
    temporary=target.with_suffix('.tmp')
    temporary.write_text(json.dumps(dict(stage=stage,tag=TAG,updated=time.time()))+'\n')
    temporary.replace(target)


def main():
    with (DIRECTORY/'verified-backup.lock').open('a+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert EVIDENCE['ep8']['status']=='PASS' and EVIDENCE['ep8']['ranks_verified']==8
        assert EVIDENCE['ep16']['status']=='PASS' and EVIDENCE['ep16']['world_size']==16
        assert EVIDENCE['ep16']['mte_urma_output_sha256_match']
        assert EVIDENCE['ep8']['image']==EVIDENCE['ep16']['image']==IMAGE
        assert docker('image','inspect','--format','{{.Id}}',IMAGE)==IMAGE
        current=docker('image','inspect','--format','{{.Id}}',TAG,optional=True)
        if current is None:
            docker('tag',IMAGE,TAG)
        else:
            assert current==IMAGE,'backup tag already belongs to another image'
        assert docker('image','inspect','--format','{{.Id}}',TAG)==IMAGE
        if ARCHIVE.is_file():
            report=json.loads(MARKER.read_text())
            assert report['image_id']==IMAGE and report['tag']==TAG
            assert digest(ARCHIVE)==report['archive_sha256']
            print(json.dumps(report),flush=True)
            return
        image_info=json.loads(docker('image','inspect',IMAGE))[0]
        assert image_info['Architecture']=='arm64' and image_info['Os']=='linux'
        assert shutil.disk_usage(DIRECTORY).free>image_info['Size']+4*1024**3
        evidence.mkdir(exist_ok=True)
        for name,value in EVIDENCE.items():
            (evidence/(name+'.json')).write_text(json.dumps(value,indent=2)+'\n')
        update('saving_verified_image')
        with tempfile.TemporaryDirectory(dir=DIRECTORY,prefix='.verified-image-') as tmp:
            saved=Path(tmp)/ARCHIVE.name
            with (DIRECTORY/'verified-backup.log').open('ab') as log:
                result=subprocess.run(['docker','image','save','--output',str(saved),TAG],
                                      stdin=subprocess.DEVNULL,stdout=log,stderr=log,timeout=1800)
            assert result.returncode==0,'Docker save failed; inspect verified-backup.log'
            update('verifying_verified_archive')
            with tarfile.open(saved,'r:') as archive:
                rows=json.load(archive.extractfile('manifest.json'))
                row,=[row for row in rows if TAG in row.get('RepoTags',[])]
                config=archive.extractfile(row['Config']).read()
                assert 'sha256:'+hashlib.sha256(config).hexdigest()==IMAGE
                assert json.loads(config)['rootfs']['diff_ids']==image_info['RootFS']['Layers']
                assert all(archive.getmember(layer).isfile() for layer in row['Layers'])
            checksum=digest(saved)
            report=dict(tag=TAG,image_id=IMAGE,archive=str(ARCHIVE),archive_bytes=saved.stat().st_size,
                        archive_sha256=checksum,checksum_file=str(ARCHIVE)+'.sha256',validation_records=str(evidence),
                        verified_world_sizes=[8,16],rounds=3,tokens_per_rank=32,transports=['mte','clos-urma'],
                        npu_workloads_started=False)
            pending=Path(tmp)/MARKER.name
            pending.write_text(json.dumps(report,indent=2)+'\n')
            saved.rename(ARCHIVE)
            pending.replace(MARKER)
        Path(str(ARCHIVE)+'.sha256').write_text(checksum+'  '+ARCHIVE.name+'\n')
        update('completed')
        print(json.dumps(report),flush=True)


if __name__=='__main__':
    main()
