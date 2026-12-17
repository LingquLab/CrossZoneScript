"""Install only manifest-listed migration files under /home/cyj; no NPU use."""
import argparse
import hashlib
import json
from pathlib import Path,PurePosixPath
import shutil
import sys
import tarfile

BASE=Path('/home/cyj')


def sha(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def checked_members(tar,manifest):
    members=tar.getmembers()
    names={entry.name for entry in members}
    assert len(names)==len(members) and names==set(manifest['files'])|{'pod3-migration-manifest.json'}
    for entry in members:
        parts=PurePosixPath(entry.name)
        assert entry.isfile() and not parts.is_absolute() and '..' not in parts.parts,'UNSAFE_ARCHIVE_MEMBER'
        if entry.name=='pod3-migration-manifest.json':continue
        assert parts.parts[0] in ('combine32-compare','verified32-sentinel')
        assert entry.size==manifest['files'][entry.name]['bytes']
    return members


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--node',type=int,choices=range(57,65),required=True)
    parser.add_argument('--sha256',required=True)
    args=parser.parse_args()
    assert len(args.sha256)==64
    BASE.mkdir(exist_ok=True)
    stage=BASE/'.pod3-abba-migration1217'
    stage.mkdir(exist_ok=True)
    assert not stage.is_symlink()
    archive=stage/'source.tar.gz'
    if archive.exists():
        assert sha(archive)==args.sha256,'SAVED_MIGRATION_ARCHIVE_CHANGED'
        # The sender may retry transfer only with this exact immutable archive.
        incoming=hashlib.sha256()
        for data in iter(lambda:sys.stdin.buffer.read(1024*1024),b''):incoming.update(data)
        assert incoming.hexdigest()==args.sha256,'INCOMING_ARCHIVE_CHANGED'
    else:
        temporary=stage/'source.tar.gz.part'
        assert not temporary.exists(),'PARTIAL_TARGET_TRANSFER_REQUIRES_INSPECTION'
        with temporary.open('xb') as target:shutil.copyfileobj(sys.stdin.buffer,target)
        assert sha(temporary)==args.sha256,'MIGRATION_ARCHIVE_HASH_MISMATCH'
        temporary.rename(archive)
    with tarfile.open(archive,'r:gz') as tar:
        manifest=json.loads(tar.extractfile('pod3-migration-manifest.json').read())
        assert manifest['native_revision']=='0d169414b9e080b3e9e487da66ee4caf33557dc7'
        assert manifest['benchmark_sha256']=='a5efc765d518d3fabd74bf1219220f01e0453163e283404aaf76afdc144e1690'
        members=checked_members(tar,manifest)
        assert shutil.disk_usage(BASE).free>manifest['total_file_bytes']+1024**3,'TARGET_DISK_TOO_SMALL'
        image=Path(manifest['shared_image'])
        assert image==Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/rootfs-verified32')
        assert all(sha(image/name)==value for name,value in manifest['image_identity_files'].items()),'SHARED_IMAGE_IDENTITY_MISMATCH'
        for member in members:
            if member.name=='pod3-migration-manifest.json':continue
            destination=BASE/member.name
            assert destination.resolve().is_relative_to(BASE) and not destination.is_symlink()
            expected=manifest['files'][member.name]
            if destination.exists():
                assert destination.is_file() and sha(destination)==expected['sha256'],'EXISTING_TARGET_DIFFERS'
                continue
            destination.parent.mkdir(parents=True,exist_ok=True)
            temporary=destination.with_name(destination.name+'.pod3-part')
            assert not temporary.exists(),'PARTIAL_TARGET_FILE_REQUIRES_INSPECTION'
            with tar.extractfile(member) as source,temporary.open('xb') as target:shutil.copyfileobj(source,target)
            assert sha(temporary)==expected['sha256']
            temporary.chmod(expected['mode']);temporary.rename(destination)
    for name,entry in manifest['files'].items():assert sha(BASE/name)==entry['sha256']
    link=BASE/'verified32-sentinel/images/rootfs-verified32'
    link.parent.mkdir(exist_ok=True)
    if link.is_symlink():assert link.resolve()==image
    else:
        assert not link.exists();link.symlink_to(image,target_is_directory=True)
    root=BASE/'combine32-compare'
    for name in ('logs','artifacts','home','tmp','cache','config'):(root/name).mkdir(exist_ok=True)
    saved=root/'pod3-migration1217';saved.mkdir(exist_ok=True)
    (saved/'source-manifest.json').write_text(json.dumps(manifest,indent=2))
    receipt=dict(stage='POD3_NODE_MIGRATION_COMPLETE',node=args.node,files=len(manifest['files']),
        expanded_bytes=manifest['total_file_bytes'],bundle_sha256=args.sha256,
        native_revision=manifest['native_revision'],benchmark_sha256=manifest['benchmark_sha256'],
        working_root=str(BASE),image_mode='existing shared read-only rootfs',image_identity_files=len(manifest['image_identity_files']),
        local_image_link=str(link),disk_free_bytes=shutil.disk_usage(BASE).free,new_npu_tests=0,processes_stopped=0)
    (saved/'migration-complete.json').write_text(json.dumps(receipt,indent=2))
    print(json.dumps(receipt,separators=(',',':')),flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
