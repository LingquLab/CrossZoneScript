#!/usr/bin/env python3
"""320项裸机通信测试的独立入口；只有start子命令会启动NPU测试。"""
import argparse
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE=Path(__file__).resolve().parent
DISPATCH_REVISION='589a3af5ca92d774a29097f712854b68c88f1afd'


def saved(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def controller_revision():
    release=HERE/'RELEASE.json'
    if release.is_file():
        record=saved(release)
        for name,digest in record['files_sha256'].items():
            import hashlib
            assert hashlib.sha256((HERE/name).read_bytes()).hexdigest()==digest,'RELEASE_FILE_CHANGED: '+name
        revision=record['controller_revision']
    else:
        root=HERE.parent
        p=subprocess.run(['git','rev-parse','HEAD'],cwd=root,capture_output=True,text=True,timeout=10)
        assert p.returncode==0,'USE_GIT_CHECKOUT_OR_RELEASE_ARCHIVE'
        revision=p.stdout.strip()
        p=subprocess.run(['git','status','--porcelain','--untracked-files=no'],cwd=root,capture_output=True,text=True,timeout=10)
        assert p.returncode==0 and not p.stdout.strip(),'COMMIT_LOCAL_CHANGES_BEFORE_PREPARING'
    assert re.fullmatch('[0-9a-f]{40}',revision),'INVALID_CONTROLLER_REVISION'
    return revision


def cache_settings(state):
    from burst_matrix import REVISION as burst
    settings={}
    for revision,suffix in ((DISPATCH_REVISION,''),(burst,'_burst')):
        build=saved(state/('tilexr-basic-prepare-'+revision[:12])/'summary.json')
        stage_root=state/('basic-cluster-stage-'+revision[:12]);stage=saved(stage_root/'summary.json')
        built=build.get('revision')==revision and build.get('runtime')=='host' and build.get('status')=='PASS'
        staged=stage.get('revision')==revision and stage.get('runtime')=='host' and stage.get('status')=='PASS'
        resumable=stage.get('revision')==revision and stage.get('runtime')=='host' and len(stage.get('nodes',[]))==8 and (stage_root/'cluster-bundle.tar.gz').is_file()
        if staged:settings['reuse'+suffix+'_staged']=True
        elif built:
            settings['reuse'+suffix+'_build']=True
            settings['resume_burst_failed' if suffix else 'resume_stage_failed']=resumable
    return settings


@contextlib.contextmanager
def in_directory(path):
    previous=Path.cwd();os.chdir(path)
    try:yield
    finally:os.chdir(previous)


def main(argv=None):
    parser=argparse.ArgumentParser(description='320项裸机通信测试：准备、启动、进度、停止和续跑。')
    subs=parser.add_subparsers(dest='action',required=True)
    for name in ('list','check','prepare','start','status','stop'):
        p=subs.add_parser(name)
        p.add_argument('--state-dir',type=Path,default=Path.cwd()/'.nightly-state',help='保存准备记录和结果；复用时使用相同目录')
        if name in ('check','prepare'):
            p.add_argument('--host',type=ipaddress.IPv4Address,required=True,help='环境文档中的首节点IPv4')
            p.add_argument('--credential-file',type=Path,required=True,help='绿区本地环境文档，读取八节点用户、端口和备用密码')
        if name=='prepare':p.add_argument('--fresh',action='store_true',help='忽略准备记录，重新执行构建和分发步骤')
        if name=='list':p.add_argument('--json',action='store_true',help='打印完整320项配置')
        if name=='start':
            p.add_argument('--foreground',action='store_true',help='前台运行；Linux应放在tmux中，Windows默认使用计划任务')
            p.add_argument('--resume-run-id',help='从相同state-dir中的旧run_id续跑')
    args=parser.parse_args(argv)
    state=args.state_dir.resolve();ready=state/('dispatch-nightly-ready-'+DISPATCH_REVISION[:12])
    try:
        if args.action=='list':
            manifest=saved(HERE/'nightly_cases.json')
            print(json.dumps(manifest if args.json else {k:manifest[k] for k in ('sources','expected_cases','phases')},ensure_ascii=False,indent=2))
            return 0
        if args.action=='status':
            from nightly_status import read_status
            print(json.dumps(read_status(ready),ensure_ascii=False,indent=2));return 0
        if args.action=='stop':
            run_id=saved(ready/'current-run.json').get('run_id')
            if not run_id:print(json.dumps({'status':'NOT_STARTED'}));return 0
            assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run_id),'INVALID_RUN_ID'
            work=state/('all-nightly-'+run_id);work.mkdir(exist_ok=True);(work/'stop.requested').touch()
            print(json.dumps(dict(status='STOP_REQUESTED',run_id=run_id)));return 0
        if args.action in ('check','prepare'):
            credentials=args.credential_file.resolve();assert credentials.is_file(),'CREDENTIAL_DOCUMENT_MISSING'
            state.mkdir(parents=True,exist_ok=True)
            settings=dict(host=str(args.host),credential_file=str(credentials),runtime='host',revision=DISPATCH_REVISION)
            if args.action=='check':
                from pod_host_readiness import main as check
                with in_directory(state):return check(settings)
            from pod_prepare_dispatch_nightly import main as prepare
            settings.update(controller_revision=controller_revision(),sdk_revision=None)
            if not args.fresh:settings.update(cache_settings(state))
            with in_directory(state):return prepare(settings)
        assert args.action=='start'
        record=saved(ready/'summary.json')
        assert record.get('status')=='PREPARED_PAUSED' and record.get('runtime')=='host' and record.get('expected_cases')==320,'PREPARATION_INCOMPLETE_RUN_PREPARE_FIRST'
        if args.resume_run_id:assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',args.resume_run_id),'INVALID_RESUME_RUN_ID'
        if os.name=='nt' and not args.foreground:
            code=subprocess.call([sys.executable,str(ready/'scheduler.py'),'--register'],cwd=state)
            if code:return code
            command=[sys.executable,str(ready/'scheduler.py'),'--start']
        else:
            if os.name!='nt' and not args.foreground:raise AssertionError('LINUX_USE_TMUX_AND_START_FOREGROUND')
            command=[sys.executable,str(ready/'start-nightly.py'),'--start']
        if args.resume_run_id:command+=['--resume-run-id',args.resume_run_id]
        return subprocess.call(command,cwd=state)
    except (AssertionError,OSError,ValueError,KeyError) as exc:
        print(json.dumps(dict(status='BLOCKED',reason=str(exc) or type(exc).__name__),ensure_ascii=False))
        return 2


if __name__=='__main__':
    raise SystemExit(main())
