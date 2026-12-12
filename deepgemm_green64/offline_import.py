"""在容器内从固定Git bundle恢复源码和子模块，不访问外网。"""
import hashlib,json,pathlib,subprocess
work=pathlib.Path(CONFIG['work']);records=CONFIG['offline_sources'];logs=work/'logs';logs.mkdir(exist_ok=True)
items={x['key']:x for x in records}
def git(args):
    r=subprocess.run(['git',*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180)
    if r.returncode:raise RuntimeError('offline_git_failed '+(r.stdout+r.stderr).decode(errors='replace')[-1600:])
    return r.stdout.decode().strip()
def restore(key,path):
    item=items[key];bundle=pathlib.Path(item['remote_bundle'])
    assert bundle.is_file() and bundle.stat().st_size==item['bytes'],'bundle_size_mismatch '+key
    h=hashlib.sha256()
    with bundle.open('rb') as stream:
        for data in iter(lambda:stream.read(8*1024**2),b''):h.update(data)
    assert h.hexdigest()==item['sha256'],'bundle_sha256_mismatch '+key
    path=pathlib.Path(path)
    if not (path/'.git').exists():
        if path.exists():assert not any(path.iterdir()),'existing_source_not_git '+str(path)
        path.mkdir(parents=True,exist_ok=True);git(['init',str(path)]);git(['-C',str(path),'remote','add','origin',item['url']])
    assert git(['-C',str(path),'remote','get-url','origin'])==item['url']
    git(['-C',str(path),'bundle','verify',str(bundle)])
    git(['-C',str(path),'fetch',str(bundle),item['ref']])
    current=subprocess.run(['git','-C',str(path),'rev-parse','--verify','HEAD'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout.decode().strip()
    if current:assert current==item['commit'],'source_revision_changed '+key
    else:git(['-C',str(path),'checkout','--detach',item['commit']])
    assert git(['-C',str(path),'rev-parse','HEAD'])==item['commit']
    return path
try:
    source=restore('deepgemm',work/'DeepGEMM-Ascend');sdk=restore('tilexr',work/'TileXR/source')
    git(['-C',str(source),'submodule','init','--','third-party/deep-jit','third-party/magic_enum'])
    git(['-C',str(sdk),'submodule','init','--','3rdparty/spdlog'])
    restore('deepjit',source/'third-party/deep-jit');restore('magic-enum',source/'third-party/magic_enum');restore('spdlog',sdk/'3rdparty/spdlog')
    git(['-C',str(source),'submodule','absorbgitdirs','--','third-party/deep-jit','third-party/magic_enum'])
    git(['-C',str(sdk),'submodule','absorbgitdirs','--','3rdparty/spdlog'])
    print(json.dumps(dict(stage='offline_sources_imported',commits={x['key']:x['commit'] for x in records})),flush=True)
except BaseException as error:
    print(json.dumps(dict(stage='failed',error=str(error)[-2200:])),flush=True);raise
