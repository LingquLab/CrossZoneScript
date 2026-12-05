# Copyright (c) 2026 TileXR Project.
# 从已验证 worktree 生成自包含 bundle，经 scp 上传授权目录，再用 tssh 前台并行构建。
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess

WORKTREE = Path('D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4')
BASE = '/home/h30059441/tilexr-pr271-81bb1db4'
REVISION = '81bb1db4795e855d0251830627bf09aea43f299b'


def main():
    resources=Path(__file__).parent/'resources'
    artifact=Path.cwd()/'tilexr-full.bundle'
    dependencies=resources/'tilexr-dependencies-81bb1db4.tar.gz'
    assert hashlib.sha256(dependencies.read_bytes()).hexdigest() == '40d9b9659b9212c7179e7d7fa538d094056a60d501dacb31c8297f1571045009'
    actual=subprocess.check_output(['git','-C',str(WORKTREE),'rev-parse','HEAD'],text=True).strip()
    assert actual==REVISION
    made=subprocess.run(['git','-C',str(WORKTREE),'bundle','create',str(artifact),'HEAD'],capture_output=True,timeout=180)
    assert made.returncode==0, 'self-contained bundle creation failed'
    digest=hashlib.sha256(artifact.read_bytes()).hexdigest()
    manifest=Path.cwd()/'transfer.sha256'
    manifest.write_text(digest+'  tilexr-full.bundle\n'+hashlib.sha256(dependencies.read_bytes()).hexdigest()+'  dependencies.tar.gz\n',encoding='ascii')
    inventory=json.loads((WORKTREE/'tools/tssh/clusters.json').read_text(encoding='utf-8'))
    cluster=inventory['clusters']['green-daf-assessment']
    assert {host['name'] for host in cluster['hosts']}=={'green18','green63'}
    tssh=[os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str(WORKTREE/'tools/tssh/tssh.cmd'),'-C','green-daf-assessment','--connect-timeout','8']
    setup=subprocess.run(tssh+['--timeout','20','-I','--','bash','-s'],input=('set -e\nmkdir -p '+BASE+'\n').encode(),capture_output=True,timeout=30)
    assert setup.returncode==0, 'authorized directory creation failed'

    def upload(host):
        for source,target in [(artifact,'tilexr-full.bundle'),(dependencies,'dependencies.tar.gz'),(manifest,'transfer.sha256')]:
            result=subprocess.run(['scp','-O','-q','-o','BatchMode=yes','-o','ConnectTimeout=8',str(source),cluster['user']+'@'+host['address']+':'+BASE+'/'+target],capture_output=True,timeout=180)
            assert result.returncode==0, 'artifact upload failed for '+host['name']
        return host['name']

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        uploaded=list(pool.map(upload,cluster['hosts']))
    script=(Path(__file__).parent/'remote_build.sh').read_bytes()
    built=subprocess.run(tssh+['--timeout','1500','-I','--','bash','-s'],input=script,capture_output=True,timeout=1520)
    print(json.dumps({'revision':REVISION,'bundle_sha256':digest,'uploaded':uploaded,'authorized_remote_root':BASE,'build_exit_code':built.returncode,'output':built.stdout.decode('utf-8',errors='replace')[:22000],'stderr':built.stderr.decode('utf-8',errors='replace')[:2000],'npu_tests_launched':False},ensure_ascii=True))
    return 0 if built.returncode==0 else 3


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (AssertionError,OSError,subprocess.SubprocessError) as error:
        print(json.dumps({'status':'BLOCKED','detail':str(error)[:350],'error_type':type(error).__name__,'npu_tests_launched':False}))
        raise SystemExit(3)
