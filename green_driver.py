"""通过已授权的绿区SSH上下文执行固定部署阶段，详细输出保留绿区本地。"""
import argparse
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile

COMMIT='689b42bc14e1ee73f2e97160f6f1c991c236368e'
HOSTS=['141.62.19.18','141.62.19.63']
ROOT='/home/c00996840/ai/ArcVexa'

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path)
    options=parser.parse_args()
    args=json.loads(options.args_file.read_text()) if options.args_file else {}
    assert args=={},'unexpected_arguments'
    base=Path.cwd()
    context=json.loads((base/'arcvexa-a5-deploy-context.json').read_text())
    assert context['hosts']==HOSTS and context['target']==ROOT
    source=Path('D:/cross_zone/ArcVexa')
    env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never',GIT_LFS_SKIP_SMUDGE='1')
    git=['git','-c','filter.lfs.process=','-c','filter.lfs.smudge=','-c','filter.lfs.required=false']
    log=(base/'a5-prepare-driver.log').open('ab')
    def run(argv,timeout=120,cwd=None,data=None):
        process=subprocess.run(list(map(str,argv)),cwd=cwd,env=env,input=data,stdout=subprocess.PIPE,stderr=log,timeout=timeout)
        assert process.returncode==0,'command_failed_rc_'+str(process.returncode)
        return process.stdout
    source.parent.mkdir(parents=True,exist_ok=True)
    if not source.exists():
        run(git+['clone','--no-checkout','https://github.com/LingquLab/ArcVexa.git',source],timeout=180)
    origin=run(git+['remote','get-url','origin'],cwd=source).decode().strip()
    assert origin=='https://github.com/LingquLab/ArcVexa.git','unexpected_source_origin'
    run(git+['fetch','origin',COMMIT],timeout=180,cwd=source)
    assert run(git+['rev-parse','FETCH_HEAD'],cwd=source).decode().strip()==COMMIT
    original=run(git+['archive','--format=tar',COMMIT],timeout=60,cwd=source)
    package=base/'a5-platform-source.tar.gz'
    files={}
    with tarfile.open(fileobj=io.BytesIO(original)) as incoming,tarfile.open(package,'w:gz') as outgoing:
        for member in incoming:
            if not member.isfile():continue
            assert not member.name.startswith(('.git/','.arcvexa/','run/','backup/','third_party/'))
            data=incoming.extractfile(member).read()
            if member.name=='REVISION':data=(COMMIT+'\n').encode();member.size=len(data)
            files[member.name]={'sha256':hashlib.sha256(data).hexdigest(),'mode':member.mode & 0o777}
            outgoing.addfile(member,io.BytesIO(data))
    payload=dict(commit=COMMIT,target=ROOT,files=files,package_sha256=hashlib.sha256(package.read_bytes()).hexdigest())
    (base/'a5-platform-source-manifest.json').write_text(json.dumps(payload,indent=2))
    remote=(Path(__file__).parent/'prepare_remote.py').read_text()
    code='PAYLOAD='+repr(payload)+'\n'+remote
    ssh=context['ssh']
    scp=str(Path(ssh).with_name('scp.exe')) if os.name=='nt' else shutil.which('scp')
    def sshargs(host,command):
        return [ssh,'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=accept-new','root@'+host,command]
    def prepare(host):
        folder=ROOT+'/run/scripts/a5-ep16-clos-20261207'
        run(sshargs(host,'mkdir -p '+shlex.quote(folder)),timeout=30)
        run([scp,'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',package,'root@'+host+':'+folder+'/source.tar.gz'],timeout=120)
        p=subprocess.run(sshargs(host,'python3 -'),input=code.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180)
        (base/('a5-prepare-'+host+'.log')).write_bytes(p.stdout+p.stderr)
        if p.returncode:return dict(host=host,status='failed',exit_code=p.returncode,reason=p.stderr.decode(errors='replace')[-1500:])
        return dict(host=host,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: reports=list(pool.map(prepare,HOSTS))
    report=dict(phase='prepare_platform_and_runtime',commit=COMMIT,hosts=reports,npu_tests_started=False)
    (base/'a5-prepare-result.json').write_text(json.dumps(report,indent=2))
    log.close()
    print(json.dumps(report,ensure_ascii=True))
    return 0 if all(x['status']=='passed' for x in reports) else 1

if __name__=='__main__':
    raise SystemExit(main())
