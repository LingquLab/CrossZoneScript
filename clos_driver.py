"""传输固定Clos测试脚本，在首台执行并保存受限结果；不重复准备环境。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--args-file',type=Path);args=parser.parse_args()
    assert not args.args_file or json.loads(args.args_file.read_text())=={}
    base=Path.cwd();context=json.loads((base/'arcvexa-a5-deploy-context.json').read_text())
    runtime=json.loads((base/'a5-runtime-result.json').read_text())
    assert runtime['status']=='passed' and runtime['mpi_launch']['mpi_launch_passed'],'runtime_not_ready'
    assert context['hosts']==['141.62.19.18','141.62.19.63']
    root='/home/c00996840/ai/ArcVexa'
    source=Path(__file__).with_name('clos_remote.py')
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    target=root+'/run/scripts/a5-ep16-clos-20261207/clos_remote.py'
    scp=str(Path(context['ssh']).with_name('scp.exe')) if os.name=='nt' else shutil.which('scp')
    options=['-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=accept-new']
    with (base/'a5-clos-driver.log').open('ab') as log:
        for host in context['hosts']:
            p=subprocess.run([scp,*options,str(source),'root@'+host+':'+target],stdout=log,stderr=log,timeout=40)
            assert p.returncode==0,'script_copy_failed'
            code='import hashlib,pathlib; assert hashlib.sha256(pathlib.Path('+repr(target)+').read_bytes()).hexdigest()=='+repr(digest)+'; print("script_hash_verified")'
            p=subprocess.run([context['ssh'],*options,'root@'+host,shlex.join(['python3','-c',code])],stdout=log,stderr=log,timeout=20)
            assert p.returncode==0,'script_copy_hash_failed'
        command=shlex.join(['python3','-u',target,'--run'])
        p=subprocess.run([context['ssh'],*options,'root@141.62.19.18',command],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=log,timeout=1000)
        (base/'a5-clos-stdout.log').write_bytes(p.stdout)
        report=json.loads(p.stdout)
        report['ssh_exit_code']=p.returncode
        (base/'a5-clos-result.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,ensure_ascii=True))
    return 0 if p.returncode==0 and report['status']=='passed' else 1

if __name__=='__main__':raise SystemExit(main())
