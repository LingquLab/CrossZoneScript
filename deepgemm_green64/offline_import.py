"""从已校验的固定提交元数据恢复工作树和子模块。"""
import hashlib,json,pathlib,subprocess,tarfile,tempfile,uuid
work=pathlib.Path(CONFIG['work']);records=CONFIG['offline_sources'];items={x['key']:x for x in records}
def git(args):
    r=subprocess.run(['git',*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180)
    if r.returncode:raise RuntimeError('offline_git_failed '+(r.stdout+r.stderr).decode(errors='replace')[-1700:])
    return r.stdout.decode().strip()
def restore(key,path):
    item=items[key];archive=pathlib.Path(item['remote_bundle']);assert item['format']=='git-metadata-tar-v1'
    assert archive.is_file() and archive.stat().st_size==item['bytes'],'archive_size_mismatch '+key
    h=hashlib.sha256()
    with archive.open('rb') as stream:
        for data in iter(lambda:stream.read(8*1024**2),b''):h.update(data)
    assert h.hexdigest()==item['sha256'],'archive_hash_mismatch '+key
    path=pathlib.Path(path);existing=path/'.git'
    if existing.exists():
        actual=git(['-C',str(path),'remote','get-url','origin']);assert actual==item['url']
        current=subprocess.run(['git','-C',str(path),'rev-parse','--verify','HEAD'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout.decode().strip()
        if current:
            assert current==item['commit'] and git(['-C',str(path),'rev-parse','HEAD^{tree}'])==item['tree'],'existing_source_changed'
            return path
        assert existing.is_dir() and not [x for x in path.iterdir() if x.name!='.git'],'existing_unborn_source_not_empty'
    path.mkdir(parents=True,exist_ok=True)
    backups=work/'state/unborn-git-backups';backups.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.gitmeta-',dir=str(work)) as temporary:
        with tarfile.open(archive,'r:gz') as saved:
            for member in saved.getmembers():
                relative=pathlib.PurePosixPath(member.name)
                assert not relative.is_absolute() and '..' not in relative.parts and relative.parts[0]=='.git','unsafe_git_metadata_path'
                assert member.isdir() or member.isfile(),'unsupported_git_metadata_entry'
            saved.extractall(temporary,filter='data')
        incoming=pathlib.Path(temporary)/'.git'
        assert (incoming/'HEAD').is_file() and (incoming/'config').is_file()
        if existing.exists():existing.rename(backups/(key+'-'+uuid.uuid4().hex[:8]))
        incoming.rename(existing)
    git(['-C',str(path),'config','core.bare','false']);git(['-C',str(path),'config','core.filemode','true']);git(['-C',str(path),'config','core.symlinks','true']);git(['-C',str(path),'config','core.autocrlf','false'])
    git(['-C',str(path),'symbolic-ref','HEAD','refs/heads/green64-restoring-unborn'])
    git(['-C',str(path),'checkout','--detach',item['commit']])
    assert git(['-C',str(path),'rev-parse','HEAD'])==item['commit']
    assert git(['-C',str(path),'rev-parse','HEAD^{tree}'])==item['tree']
    git(['-C',str(path),'fsck','--connectivity-only','--no-dangling'])
    return path
try:
    source=restore('deepgemm',work/'DeepGEMM-Ascend');sdk=restore('tilexr',work/'TileXR/source')
    git(['-C',str(source),'submodule','init','--','third-party/deep-jit','third-party/magic_enum']);git(['-C',str(sdk),'submodule','init','--','3rdparty/spdlog'])
    restore('deepjit',source/'third-party/deep-jit');restore('magic-enum',source/'third-party/magic_enum');restore('spdlog',sdk/'3rdparty/spdlog')
    git(['-C',str(source),'submodule','absorbgitdirs','--','third-party/deep-jit','third-party/magic_enum']);git(['-C',str(sdk),'submodule','absorbgitdirs','--','3rdparty/spdlog'])
    print(json.dumps(dict(stage='offline_sources_imported',commits={x['key']:x['commit'] for x in records})),flush=True)
except BaseException as error:
    print(json.dumps(dict(stage='failed',error=str(error)[-2200:])),flush=True);raise
