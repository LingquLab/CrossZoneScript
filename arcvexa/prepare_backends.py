"""更新 PR #2 和子模块，通过本地 Git 数据为两台服务器准备构建源码。"""
import concurrent.futures
import configparser
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

from deploy_green import main as deploy_platform


COMMIT='ca2f19228625c9fab77c9e232b1b62caff2ae24b'
PREVIOUS='027c481f8ecacb6b19d46491d742033e2583f38f'
PROXY='http://141.1.209.5:9999'


def main():
    base=Path.cwd()
    scripts=Path(__file__).resolve().parent
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    source=Path(context['source'])
    assert source==Path('D:/cross_zone/ArcVexa') and context['hosts']==['141.62.19.18','141.62.19.63']
    env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never',GIT_LFS_SKIP_SMUDGE='1')
    git=['git','-c','filter.lfs.process=','-c','filter.lfs.smudge=','-c','filter.lfs.required=false']
    stage_name='update_main_source'
    prepared=[]
    with (base/'arcvexa-prepare-backends-driver.log').open('wb') as log:
        def run(args,cwd=source,capture=False,timeout=120,data=None):
            p=subprocess.run(list(map(str,args)),cwd=cwd,env=env,input=data,
                             stdout=subprocess.PIPE if capture else log,stderr=log,timeout=timeout)
            if p.returncode:
                raise subprocess.CalledProcessError(p.returncode,'scoped-backend-preparation')
            return p.stdout.decode('utf-8').strip() if capture else ''
        assert not run(git+['status','--porcelain'],capture=True)
        head=run(git+['rev-parse','HEAD'],capture=True)
        assert head in (PREVIOUS,COMMIT)
        if head!=COMMIT:
            run(git+['fetch','--depth','2','origin','codex/arcvexa-platform'])
            assert run(git+['rev-parse','FETCH_HEAD'],capture=True)==COMMIT
            run(git+['merge','--ff-only',COMMIT])
        context['commit']=COMMIT
        (base/'arcvexa-green-deploy-context.json').write_text(json.dumps(context,indent=2),encoding='utf-8')
        stage_name='initialize_selected_submodules'
        for name in ('ops-transformer','tilexr','deepep-lueelu','deepep-ascend','simai'):
            run([sys.executable,source/'arcvexa','fetch',name],timeout=420)
        assert not run(git+['status','--porcelain'],capture=True)
        sys.path.insert(0,str(source/'src'))
        from arcvexa.environment.profiles import REPOS,SUBMODULES
        cache=source/'run/scripts/cache'
        cache.mkdir(parents=True,exist_ok=True)
        work=Path(tempfile.mkdtemp(prefix='green-backend-seed-',dir=cache))
        repositories=[]
        for name in ('ops-transformer','tilexr','deepep-lueelu','deepep-ascend'):
            config=SUBMODULES[name]
            parent=source/config['path']
            commit=run(git+['rev-parse','HEAD'],cwd=parent,capture=True)
            repositories.append(dict(path=config['path'],commit=commit,url=REPOS[name][0]))
            modules=configparser.ConfigParser()
            modules.read(parent/'.gitmodules',encoding='utf-8')
            for nested in config['nested']:
                section=next(section for section in modules.sections() if modules[section].get('path')==nested)
                pinned=run(git+['rev-parse','HEAD'],cwd=parent/nested,capture=True)
                repositories.append(dict(path=config['path']+'/'+nested,commit=pinned,url=modules[section]['url']))
        stage_name='create_credential_free_git_bundles'
        for index,item in enumerate(repositories):
            item['bundle']='backend-'+str(index)+'.bundle'
            checkout=source/item['path']
            assert not run(git+['status','--porcelain'],cwd=checkout,capture=True)
            run(git+['bundle','create',work/item['bundle'],'HEAD'],cwd=checkout,timeout=180)
        package=work/'backends-ca2f192.tar'
        with tarfile.open(package,'w') as archive:
            for item in repositories:
                archive.add(work/item['bundle'],arcname=item['bundle'],recursive=False)
        digest=hashlib.sha256()
        with package.open('rb') as incoming:
            for chunk in iter(lambda:incoming.read(1048576),b''):
                digest.update(chunk)
        package_hash=digest.hexdigest()
        remote_package='/home/c00996840/ai/ArcVexa/.arcvexa/packages/git/backends-ca2f192.tar'
        payload=dict(commit=COMMIT,proxy=PROXY,package=remote_package,package_sha256=package_hash,repositories=repositories)
        (base/'arcvexa-backend-source-preparation.json').write_text(json.dumps(payload,indent=2),encoding='utf-8')
        remote='PREPARATION = '+repr(payload)+'\n'+(scripts/'prepare_backends_remote.py').read_text(encoding='utf-8')

        def prepare(host):
            ssh=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new','root@'+host]
            run(ssh+['mkdir -p /home/c00996840/ai/ArcVexa/.arcvexa/packages/git'])
            transfer='task_key=$(cygpath -u "$1"); task_source=$(cygpath -u "$2"); exec scp -i "$task_key" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new "$task_source" "$3"'
            run([context['bash'],'--noprofile','--norc','-c',transfer,'arcvexa-transfer',context['private_key_path'],package,
                 'root@'+host+':'+remote_package],timeout=300)
            result=json.loads(run(ssh+['python3 -'],capture=True,timeout=600,data=remote.encode()))
            assert result['source_preparation_complete'] and result['commit']==COMMIT
            return dict(host=host,**result)
        stage_name='prepare_server_git_checkouts'
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            prepared=list(pool.map(prepare,context['hosts']))
        (base/'arcvexa-backend-source-results.json').write_text(json.dumps(prepared,indent=2),encoding='utf-8')
        stage_name='deploy_current_platform'
        output=io.StringIO()
        with contextlib.redirect_stdout(output):
            deploy_platform()
        platform=json.loads(output.getvalue())
        print(json.dumps(dict(status='passed',source=str(source),commit=COMMIT,prepared_git_sources=prepared,
                              platform_deployment=platform,dependencies_installed=False,npu_tests_run=False)))


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps(dict(stage='prepare_backends',error_type=type(exc).__name__,exit_code=getattr(exc,'returncode',None),
                              partial_work_preserved=True,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
