"""构建、部署并核验完整258项夜间测试；只保存启动包，不启动监控或NPU。"""
import argparse
import concurrent.futures
import contextlib
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

from pod_transport import PodTransport
import pod_prepare_dispatch
import pod_stage_basic


def main(args):
    revision=args['revision'];controller=args['controller_revision']
    assert re.fullmatch('[0-9a-f]{40}',revision) and re.fullmatch('[0-9a-f]{40}',controller)
    work=Path.cwd()/('dispatch-nightly-ready-'+revision[:12]);work.mkdir(exist_ok=True)
    if args.get('action')=='status':
        data=json.loads((work/'summary.json').read_text())
        print(json.dumps({key:value for key,value in data.items() if key not in ('runner_sha256','plan')}))
        return 0
    report=dict(revision=revision,controller_revision=controller,status='FAIL',npu_test_run=False,
                npu_initialized=False,monitor_started=False,automatic_launch_enabled=False,nodes=[])
    try:
        common={key:args[key] for key in ('revision','host','credential_file')}
        if not args.get('reuse_staged',False):
            if args.get('reuse_build',False):
                built=json.loads((Path.cwd()/('tilexr-basic-prepare-'+revision[:12])/'summary.json').read_text())
                assert built['status']=='PASS' and built['revision']==revision,'BUILD_NOT_VERIFIED'
            else:
                report['active_stage']='build'
                with (work/'build.log').open('w') as output,contextlib.redirect_stdout(output):
                    code=pod_prepare_dispatch.main(dict(common,container='deepep_test_zzy',sdk_revision=args['sdk_revision']))
                assert code==0,'BUILD_FAILED'
            report['active_stage']='stage'
            with (work/'stage.log').open('w') as output,contextlib.redirect_stdout(output):
                code=pod_stage_basic.main(dict(common,resume_failed=args.get('reuse_build',False)))
            assert code==0,'STAGE_FAILED'
        stage=json.loads((Path.cwd()/('basic-cluster-stage-'+revision[:12])/'summary.json').read_text())
        assert stage['status']=='PASS' and stage['revision']==revision and len(stage['nodes'])==8
        artifacts=stage['nodes'][0]['artifacts']
        assert all(row['status']=='PASS' and row['artifacts']==artifacts for row in stage['nodes'])
        report['active_stage']='nightly_preflight'
        transport=PodTransport(args,work)
        body=Path(__file__).with_name('remote_dispatch_control.py').read_text()
        run_id='pod94-nightly-preflight-'+revision[:12]
        def call(node,action):
            config=dict(revision=revision,run_id=run_id,node=node,action=action,seed=transport.hosts[0],artifacts=artifacts)
            row=transport.call(node,'CONFIG='+repr(config)+'\n'+body,150,action)
            if row.get('revision')!=revision or row.get('run_id')!=run_id:
                return dict(node=node,status='UNKNOWN',reason=row.get('reason','IDENTITY_NOT_VERIFIED'))
            return row
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            report['nodes']=list(pool.map(lambda node:call(node,'nightly_prepare'),range(8)))
        assert all(row.get('status')=='PASS' and row.get('nightly_cases')==258 for row in report['nodes'])
        plan=call(0,'nightly_plan')
        assert plan.get('status')=='PASS'
        phases=plan['phases']
        assert {key:sum(len(names) for names in phase['groups'].values()) for key,phase in phases.items()}=={'base':72,'groups32':36,'groups64':72,'ratio':54,'tails':24}
        assert len(set().union(*(set(names) for phase in phases.values() for names in phase['groups'].values())))==258
        (work/'cases.json').write_text(json.dumps(phases,indent=2))
        runner=work/'runner';runner.mkdir(exist_ok=True)
        names=('pod_run_dispatch_nightly.py','pod_transport.py','native_ssh_probe.py','remote_dispatch_control.py')
        hashes={}
        for name in names:
            content=Path(__file__).with_name(name).read_bytes();compile(content,name,'exec')
            shutil.copyfile(Path(__file__).with_name(name),runner/name)
            hashes[name]=hashlib.sha256(content).hexdigest()
        settings=dict(common,start=True,idle_wait_seconds=28800,batch_timeout_seconds=1800)
        (work/'start-args.json').write_text(json.dumps(settings,indent=2))
        starter='''import argparse,hashlib,json,pathlib,subprocess,sys,time
p=argparse.ArgumentParser();p.add_argument('--start',action='store_true');p.add_argument('--resume-run-id');args=p.parse_args()
root=pathlib.Path(__file__).resolve().parent
state=json.loads((root/'summary.json').read_text());assert state['status']=='PREPARED_PAUSED'
for name,sha in state['runner_sha256'].items():assert hashlib.sha256((root/'runner'/name).read_bytes()).hexdigest()==sha
if not args.start:print('PREPARED_PAUSED: 258 cases; no NPU or monitor started');raise SystemExit(0)
settings=json.loads((root/'start-args.json').read_text());settings['run_id']='pod94-nightly-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())
if args.resume_run_id:settings['resume_run_id']=args.resume_run_id
config=root/(settings['run_id']+'.json');config.write_text(json.dumps(settings,indent=2))
raise SystemExit(subprocess.call([sys.executable,str(root/'runner/pod_run_dispatch_nightly.py'),'--args-file',str(config)],cwd=root.parent))
'''
        compile(starter,'start-nightly.py','exec');(work/'start-nightly.py').write_text(starter)
        (work/'run-nightly.cmd').write_text('@echo off\r\n"'+str(sys.executable)+'" "'+str(work/'start-nightly.py')+'" --start\r\n')
        report.update(status='PREPARED_PAUSED',expected_cases=258,phase_cases={'base':72,'groups32':36,'groups64':72,'ratio':54,'tails':24},
                      rounds={'warmup':5,'samples':5},artifacts=artifacts,runner_sha256=hashes,
                      starter=str(work/'start-nightly.py'),command_file=str(work/'run-nightly.cmd'),
                      candidate_root='/workspace/tilexr-dispatch-86d5-'+revision[:12])
    except Exception as exc:
        report['error_type']=type(exc).__name__
        report['reason']=str(exc)[:100] if isinstance(exc,AssertionError) else None
    (work/'summary.json').write_text(json.dumps(report,indent=2))
    result={key:value for key,value in report.items() if key not in ('runner_sha256','nodes')}
    result['nodes']=[{key:row.get(key) for key in ('node','status','nightly_cases','local_cases','reason','error_type')} for row in report['nodes']]
    print(json.dumps(result))
    return 0 if report['status']=='PREPARED_PAUSED' else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
