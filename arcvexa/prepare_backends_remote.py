"""从绿区本地 Git bundle 初始化固定后端，凭据配置不随源码传输。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile


def main():
    root=Path('/home/c00996840/ai/ArcVexa')
    assert os.geteuid()==0 and root.is_dir() and not root.is_symlink()
    assert PREPARATION['commit']=='ca2f19228625c9fab77c9e232b1b62caff2ae24b'
    package=Path(PREPARATION['package'])
    assert package.parent==root/'.arcvexa/packages/git'
    digest=hashlib.sha256()
    with package.open('rb') as incoming:
        for chunk in iter(lambda:incoming.read(1048576),b''):
            digest.update(chunk)
    assert digest.hexdigest()==PREPARATION['package_sha256']
    work=Path(tempfile.mkdtemp(prefix='backend-seed-',dir=package.parent))
    allowed={item['bundle'] for item in PREPARATION['repositories']}
    with tarfile.open(package) as archive:
        for item in archive:
            assert item.isfile() and item.name in allowed and Path(item.name).name==item.name
            with archive.extractfile(item) as source,(work/item.name).open('wb') as target:
                shutil.copyfileobj(source,target)
    logs=root/'run/scripts'
    logs.mkdir(parents=True,exist_ok=True)
    stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path=logs/('backend-source-prepare_'+stamp+'.log')
    env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never',GIT_LFS_SKIP_SMUDGE='1',
             http_proxy=PREPARATION['proxy'],https_proxy=PREPARATION['proxy'],HTTP_PROXY=PREPARATION['proxy'],HTTPS_PROXY=PREPARATION['proxy'])
    git=['git','-c','filter.lfs.process=','-c','filter.lfs.smudge=','-c','filter.lfs.required=false']
    results=[]
    with log_path.open('wb') as log:
        def run(args,cwd=root,capture=False,timeout=120):
            p=subprocess.run(list(map(str,args)),cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE if capture else log,stderr=log,timeout=timeout)
            if p.returncode:
                raise subprocess.CalledProcessError(p.returncode,'backend-source-prepare')
            return p.stdout.decode().strip() if capture else ''
        for item in PREPARATION['repositories']:
            relative=Path(item['path'])
            assert not relative.is_absolute() and '..' not in relative.parts and relative.parts[0]=='third_party'
            dest=root/relative
            assert not dest.is_symlink()
            if not (dest/'.git').exists():
                staged=work/('checkout-'+str(len(results)))
                run(git+['clone','--no-checkout',work/item['bundle'],staged],timeout=180)
                run(git+['checkout','--detach',item['commit']],cwd=staged,timeout=180)
                dest.parent.mkdir(parents=True,exist_ok=True)
                if dest.exists():
                    if not any(dest.iterdir()):
                        dest.rmdir()
                    else:
                        backup=root/'.arcvexa/source-backups'/stamp/relative
                        backup.parent.mkdir(parents=True,exist_ok=True)
                        dest.rename(backup)
                staged.rename(dest)
            assert run(git+['rev-parse','HEAD'],cwd=dest,capture=True)==item['commit']
            assert not run(git+['status','--porcelain'],cwd=dest,capture=True)
            run(git+['remote','set-url','origin',item['url']],cwd=dest)
            results.append(dict(path=item['path'],commit=item['commit'],git_checkout=True))
            (logs/'backend-source-prepare-progress.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
        for item in PREPARATION['repositories']:
            assert not run(git+['status','--porcelain'],cwd=root/item['path'],capture=True)
    shutil.copyfile(log_path,logs/'backend-source-prepare_final.log')
    print(json.dumps(dict(source_preparation_complete=True,commit=PREPARATION['commit'],repositories=results,
                          credentials_configuration_received=False,global_proxy_changed=False)))


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps(dict(stage='prepare_backend_sources',error_type=type(exc).__name__,exit_code=getattr(exc,'returncode',None),partial_work_preserved=True,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
