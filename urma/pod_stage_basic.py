"""在已核对的同组八节点部署同一测试产物，绝不启动 NPU 用例。"""
import argparse
import concurrent.futures
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from native_ssh_probe import find_ssh, read_credentials, classify_error
from pod_ssh_auth import auth_options


def main(args):
    revision=args['revision']
    assert len(revision)==40 and all(c in '0123456789abcdef' for c in revision)
    _,_,_,allowed=read_credentials(args['credential_file'],args['host'])
    assert len(allowed)==8
    hosts=[args['host']]+sorted(allowed-{args['host']},key=ipaddress.ip_address)
    work=Path.cwd()/('basic-cluster-stage-'+revision[:12])
    work.mkdir(exist_ok=True)
    ssh=find_ssh()
    scp=ssh.with_name('scp.exe' if os.name=='nt' else 'scp')
    known=Path.home()/'.ssh/known_hosts'
    assert known.is_file()
    remote='/tmp/tilexr-basic-cluster-86d5-'+revision[:12]
    body=Path(__file__).with_name('remote_stage_basic.py').read_text()
    def execute(command, **kwargs):
        for attempt in range(2):
            result=subprocess.run(command,**kwargs)
            auth_failed=result.returncode==255 and not result.stdout and classify_error(result.stderr.decode('utf-8','replace'))=='AUTHENTICATION_FAILED'
            if attempt==0 and auth_failed:
                time.sleep(5)
                continue
            return result
    def transport(node):
        host=hosts[node]
        user,_,port,approved=read_credentials(args['credential_file'],host)
        assert host in approved
        directory=tempfile.TemporaryDirectory(prefix='ssh-',dir=work)
        helper=Path(directory.name)/'askpass.sh'
        helper.write_text('#!/bin/sh\nexec "$MEGAMOE_PYTHON" "$MEGAMOE_ASKPASS_READER" --askpass "$@"\n',newline='\n')
        helper.chmod(0o700)
        env=dict(os.environ,SSH_ASKPASS=helper.as_posix(),SSH_ASKPASS_REQUIRE='force',DISPLAY='unused:0',
                 MEGAMOE_PYTHON=Path(sys.executable).as_posix(),MEGAMOE_ASKPASS_READER=Path(__file__).with_name('native_ssh_probe.py').as_posix(),
                 MEGAMOE_CREDENTIAL_FILE=args['credential_file'],MEGAMOE_TARGET_HOST=host)
        options=['-o','BatchMode=no','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10','-o','ConnectionAttempts=1',
                 '-o','NumberOfPasswordPrompts=1',*auth_options(args,host,user,port),
                 '-o','UserKnownHostsFile='+known.as_posix()]
        return directory,env,options,user,host,port
    def call(node,action,extra=None):
        directory,env,options,user,host,port=transport(node)
        try:
            cfg=dict(root_prefix=args.get('root_prefix'),full_source=args.get('full_source',False),runtime=args.get('runtime','container'),suite=args.get('suite','dispatch'),revision=revision,node=node,action=action,seed=hosts[0],**(extra or {}))
            p=execute([str(ssh),'-T',*options,'-p',str(port),user+'@'+host,'python3 -'],input=('CONFIG='+repr(cfg)+'\n'+body).encode(),capture_output=True,env=env,timeout=180)
            (work/(str(node)+'-'+action+'.log')).write_bytes(p.stdout+p.stderr)
            if p.returncode:
                raise RuntimeError(classify_error(p.stderr.decode('utf-8','replace')))
            data=json.loads(p.stdout)
            assert data['revision']==revision and data['node']==node
            return dict(data,host=host)
        finally:
            directory.cleanup()
    def copy(node,download=False):
        directory,env,options,user,host,port=transport(node)
        try:
            if download:
                paths=[user+'@'+host+':'+remote+'/cluster-bundle.tar.gz',str(work/'cluster-bundle.tar.gz')]
            else:
                paths=[str(work/'cluster-bundle.tar.gz'),user+'@'+host+':'+remote+'/cluster-bundle.tar.gz']
            p=execute([str(scp),'-q',*options,'-P',str(port),*paths],stdin=subprocess.DEVNULL,capture_output=True,env=env,timeout=120)
            (work/(str(node)+'-copy.log')).write_bytes(p.stdout+p.stderr)
            if p.returncode:
                raise RuntimeError(classify_error(p.stderr.decode('utf-8','replace')))
        finally:
            directory.cleanup()
    report=dict(runtime=args.get('runtime','container'),revision=revision,status='FAIL',npu_test_run=False,occupancy_checked=False,nodes=[])
    try:
        previous={}
        if args.get('resume_failed',False):
            previous=json.loads((work/'summary.json').read_text())
            assert previous.get('runtime','container')==args.get('runtime','container')
            assert previous['revision']==revision and len(previous['nodes'])==8
            exported={'sha256':previous['bundle_sha256'],'artifacts':previous['nodes'][0]['artifacts']}
        else:
            exported=call(0,'export')
            assert exported['status']=='PASS'
            copy(0,download=True)
        assert hashlib.sha256((work/'cluster-bundle.tar.gz').read_bytes()).hexdigest()==exported['sha256']
        report['bundle_sha256']=exported['sha256']
        def prepare(node):
            try:
                if previous and previous['nodes'][node]['status']=='PASS':
                    assert previous['nodes'][node]['artifacts']==exported['artifacts']
                    return previous['nodes'][node]
                if node:
                    ready=call(node,'mkdir')
                    assert ready['status']=='PASS'
                    copy(node)
                return call(node,'prepare',dict(sha256=exported['sha256'],artifacts=exported['artifacts']))
            except Exception as exc:
                return dict(node=node,host=hosts[node],status='FAIL',error_type=type(exc).__name__,
                            reason=str(exc) if isinstance(exc,RuntimeError) else None)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            report['nodes']=list(pool.map(prepare,range(8)))
        if all(node['status']=='PASS' for node in report['nodes']):report['status']='PASS'
    except Exception as exc:
        report['error_type']=type(exc).__name__
    (work/'summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
