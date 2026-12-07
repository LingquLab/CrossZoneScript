"""Deploy immutable code plus the verified native binary; run fixed POD cases."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'urma'))
from native_ssh_probe import find_ssh, read_credentials

ORIGIN='https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git'


def main(args):
    revision=args['revision']
    compiled=args['compiled_revision']
    work=Path.cwd()/('comm-multi-'+revision[:12])
    work.mkdir(exist_ok=True)
    text=Path(args['credential_file']).read_bytes()
    try: text=text.decode('utf-8-sig')
    except UnicodeDecodeError: text=text.decode('gb18030')
    hosts=[]; section=''
    for line in text.splitlines():
        if '【' in line: section=line
        if 'POD' in section.upper(): hosts+=re.findall(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])',line)
    assert len(hosts)==8 and len(set(hosts))==8
    ssh=find_ssh(); scp=ssh.with_name('scp.exe' if os.name=='nt' else 'scp')
    known=Path.home()/'.ssh/known_hosts'; assert known.is_file()
    body=Path(__file__).with_name('remote_multi.py').read_text()
    remote='/tmp/comm-86d5-multi-'+revision[:12]
    container='comm-86d5-'+revision[:12]
    base=dict(root=remote,container=container,revision=revision,compiled_revision=compiled,
              compiled_root='/tmp/comm-86d5-'+compiled[:12],compiled_container=args['compiled_container'])
    report=dict(revision=revision,binary_revision=compiled,status='FAIL',root=remote,cases=[],npu_test_run=False)
    stage='source_archive'

    def git(argv,repo=None):
        p=subprocess.run(['git','-c','core.longpaths=true',*argv],cwd=repo,capture_output=True,timeout=180)
        with (work/'git.log').open('ab') as f: f.write(p.stdout+p.stderr)
        assert p.returncode==0,'GIT_FAILED'
        return p.stdout.decode('utf-8','replace').strip()

    def transport(node):
        host=hosts[node]
        user,_,port,allowed=read_credentials(args['credential_file'],host)
        assert host in allowed
        directory=tempfile.TemporaryDirectory(prefix='ssh-',dir=work)
        helper=Path(directory.name)/'askpass.sh'
        helper.write_text('#!/bin/sh\nexec "$MEGAMOE_PYTHON" "$MEGAMOE_ASKPASS_READER" --askpass "$@"\n',newline='\n')
        helper.chmod(0o700)
        env=os.environ.copy()
        env.update(SSH_ASKPASS=helper.as_posix(),SSH_ASKPASS_REQUIRE='force',DISPLAY='unused:0',
                   MEGAMOE_PYTHON=Path(sys.executable).as_posix(),
                   MEGAMOE_ASKPASS_READER=(Path(__file__).resolve().parents[1]/'urma/native_ssh_probe.py').as_posix(),
                   MEGAMOE_CREDENTIAL_FILE=args['credential_file'],MEGAMOE_TARGET_HOST=host)
        options=['-o','BatchMode=no','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10',
                 '-o','ConnectionAttempts=1','-o','NumberOfPasswordPrompts=1',
                 '-o','PreferredAuthentications=password','-o','PubkeyAuthentication=no',
                 '-o','UserKnownHostsFile='+known.as_posix()]
        return directory,env,options,user,host,port

    def call(node,action,extra=None,budget=90):
        directory,env,options,user,host,port=transport(node)
        try:
            cfg=dict(base,action=action,node=node,host=host)
            cfg.update(extra or {})
            script='CONFIG = '+repr(cfg)+'\n'+body
            p=subprocess.run([str(ssh),'-T',*options,'-p',str(port),user+'@'+host,'python3 -'],
                             input=script.encode(),capture_output=True,env=env,timeout=budget)
            with (work/(str(node)+'-'+action+'.log')).open('wb') as f: f.write(p.stdout+p.stderr)
            result=json.loads(p.stdout)
            assert result['revision']==revision and result['node']==node
            return result
        except Exception as exc:
            return dict(node=node,action=action,status='FAIL',error_type=type(exc).__name__)
        finally: directory.cleanup()

    def copy(node,sources=None,download=False):
        directory,env,options,user,host,port=transport(node)
        try:
            if download:
                argv=[user+'@'+host+':'+remote+'/artifacts.tar.gz',str(work/'artifacts.tar.gz')]
            else:
                argv=[*(str(p) for p in sources),user+'@'+host+':'+remote+'/']
            p=subprocess.run([str(scp),'-q',*options,'-P',str(port),*argv],stdin=subprocess.DEVNULL,
                             capture_output=True,env=env,timeout=180)
            assert p.returncode==0,'COPY_FAILED'
        finally: directory.cleanup()

    def all_call(action,extra=None,budget=90):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda i:call(i,action,extra,budget),range(8)))

    try:
        repo=Path.cwd()/('comm-compile-'+compiled[:12])/'source-git'
        assert repo.is_dir() and git(['remote','get-url','origin'],repo)==ORIGIN
        git(['fetch','--depth','1','origin',revision],repo)
        assert git(['rev-parse',revision],repo)==revision
        git(['diff','--quiet',compiled,revision,'--','csrc','deep_gemm/include'],repo)
        source=work/'source.tar'
        git(['archive','--format=tar','--output='+str(source),revision],repo)
        source_sha=hashlib.sha256(source.read_bytes()).hexdigest()
        stage='runtime_artifacts'
        if args.get('reuse_artifacts'):
            previous=json.loads((work/'summary.json').read_text())
            assert previous['revision']==revision and previous['binary_revision']==compiled
            exported=previous['export']
            assert exported['status']=='PASS'
            report['artifacts_reused']=True
        else:
            exported=call(0,'export',budget=240)
            assert exported['status']=='PASS'
            copy(0,download=True)
        report['export']=exported
        artifact_sha=hashlib.sha256((work/'artifacts.tar.gz').read_bytes()).hexdigest()
        assert artifact_sha==exported['artifacts_sha256']
        stage='deploy'
        def prepare(i):
            # A gate call also creates this task's empty directory before SCP.
            deadline=time.monotonic()+120
            while True:
                gate=call(i,'gate')
                if gate['status']=='PASS': break
                if time.monotonic()>=deadline or 'indeterminate' in gate.get('devices',[]): return gate
                time.sleep(5)
            try: copy(i,[source,work/'artifacts.tar.gz'])
            except Exception as exc: return dict(node=i,status='FAIL',action='copy',error_type=type(exc).__name__)
            return call(i,'prepare',dict(source_sha256=source_sha,artifacts_sha256=artifact_sha),budget=180)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            report['preparation']=list(pool.map(prepare,range(8)))
        assert all(r['status']=='PASS' for r in report['preparation'])
        for case in args['cases']:
            assert case in ('F03','F04','F06','F07')
            stage=case+':idle_gate'
            deadline=time.monotonic()+120
            while True:
                gates=all_call('gate')
                if all(r['status']=='PASS' for r in gates): break
                if time.monotonic()>=deadline:
                    report['gates']=gates
                    raise RuntimeError('CLUSTER_NOT_IDLE')
                time.sleep(5)
            stage=case+':run'
            report['npu_test_run']=True
            extra=dict(case=case,attempt=args.get('attempt','attempt1'),master=hosts[0],port=args.get('port',29917))
            row=dict(case=case,nodes=all_call('run',extra,budget=360))
            report['cases'].append(row)
            row['status']='PASS' if all(r['status']=='PASS' for r in row['nodes']) else 'FAIL'
            (work/'summary.json').write_text(json.dumps(report,indent=2))
            assert row['status']=='PASS','MULTI_CASE_FAILED'
        report['status']='PASS'
    except Exception as exc:
        report.update(failure_stage=stage,error_type=type(exc).__name__)
    finally:
        report['cleanup']=all_call('cleanup',budget=60)
        report['cleanup_complete']=all(r['status']=='PASS' for r in report['cleanup'])
        if not report['cleanup_complete']: report['status']='FAIL'
    (work/'summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    raise SystemExit(main(args))
