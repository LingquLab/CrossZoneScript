"""绿区入口：传输测试配方，再由跳板机协调四机。"""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tarfile


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path)
    args=parser.parse_args()
    params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params)<= {'phase','batch','resume','idle_timeout_seconds','idle_interval_seconds','idle_stable_seconds'}
    phase=params.get('phase','smoke')
    batch=params.get('batch','smoke01')
    resume=params.get('resume',False)
    idle_timeout=params.get('idle_timeout_seconds',120)
    idle_interval=params.get('idle_interval_seconds',5)
    idle_stable=params.get('idle_stable_seconds',0)
    assert isinstance(idle_timeout,int) and 1<=idle_timeout<=21600
    assert isinstance(idle_interval,int) and 1<=idle_interval<=60
    assert isinstance(idle_stable,int) and 0<=idle_stable<=120
    assert isinstance(resume,bool)
    assert phase in ('smoke','matrix') and re.fullmatch('[a-z0-9.-]{1,32}',batch)
    stage=Path('D:/1-code/261209_mega/sentinel32-compare')
    bundle=stage/(batch+'-suite.tar')
    with tarfile.open(bundle,'w') as tar:
        for name in ('node_case.py','make_bench.py','controller.py'):
            tar.add(Path(__file__).with_name(name),arcname=name)
    opts=['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ForwardAgent=no','-o','ConnectTimeout=8']
    ssh=shutil.which('ssh.exe') or shutil.which('ssh')
    base=[ssh,'-i','C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519','-p','8120',*opts,'root@7.221.134.132']
    import shlex
    extract="import pathlib,sys,tarfile,shutil; root=pathlib.Path('/home/cyj/combine32-compare/recipe'); root.mkdir(parents=True,exist_ok=True)\nwith tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for member in tar:\n  assert member.isfile() and member.name in ('node_case.py','make_bench.py','controller.py')\n  with tar.extractfile(member) as source,(root/member.name).open('wb') as dest: shutil.copyfileobj(source,dest)\n"
    with bundle.open('rb') as stream:
        r=sp.run([*base,'python3 -c '+shlex.quote(extract)],stdin=stream,capture_output=True,timeout=60)
    assert r.returncode==0,'BASTION_RECIPE_EXTRACT_FAILED'
    with bundle.open('rb') as stream:
        r=sp.run([*base,'cat > /home/cyj/combine32-compare/recipe/suite.tar'],stdin=stream,capture_output=True,timeout=60)
    assert r.returncode==0,'BASTION_RECIPE_TRANSFER_FAILED'
    command='python3 /home/cyj/combine32-compare/recipe/controller.py --phase '+phase+' --batch '+batch
    command+=' --idle-timeout '+str(idle_timeout)+' --idle-interval '+str(idle_interval)
    command+=' --idle-stable '+str(idle_stable)
    if resume:command+=' --resume'
    budget=3300 if phase=='smoke' else 27000
    relay=stage/(batch+'-relay.log')
    if resume and relay.exists():
        for number in range(1,100):
            backup=stage/(batch+'-relay-before-resume'+str(number)+'.log')
            if not backup.exists():break
        else:raise RuntimeError('RESUME_LOG_BACKUP_LIMIT')
        shutil.copy2(relay,backup)
    r=sp.run([*base,command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=budget)
    relay.write_text(r.stdout+'\n'+r.stderr,encoding='utf-8')
    for line in r.stdout.splitlines():
        if line.startswith('{'):
            value=json.loads(line)
            print(json.dumps(value,separators=(',',':')),flush=True)
            if r.returncode:
                if value.get('stage')=='WAITING_FOR_IDLE':
                    for node in value.get('nodes',[]):
                        states=list(node.get('occupancy',{}).values())
                        print('WAITING_FOR_IDLE',node['node'],'idle='+str(states.count('idle')),
                              'busy='+str(states.count('busy')),'unknown='+str(states.count('unknown')),file=sys.stderr)
                elif 'nodes' in value:
                    for node in value['nodes']:
                        print('NODE_FAILURE',node.get('node'),node.get('status',node.get('exit_code')),
                              '; '.join(node.get('diagnostics',[])[:2])[:500],file=sys.stderr)
                elif value.get('stage'):
                    print('SUITE_FAILURE',value.get('stage'),value.get('detail',''),file=sys.stderr)
    return r.returncode


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print('GREEN_SUITE_ERROR',type(error).__name__,str(error)[:180])
        sys.exit(1)
