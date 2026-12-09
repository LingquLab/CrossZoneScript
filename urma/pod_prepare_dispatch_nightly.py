"""构建、部署并核验Dispatch312＋burst8项夜间测试；只保存启动包，不启动监控或NPU。"""
import argparse
import concurrent.futures
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import subprocess

from pod_transport import PodTransport
import pod_prepare_dispatch
import pod_stage_basic
from nightly_launch_files import write_launchers
import pod_prepare_burst_nightly
from burst_matrix import REVISION as BURST_REVISION


def main(args):
    revision=args['revision'];controller=args['controller_revision']
    assert re.fullmatch('[0-9a-f]{40}',revision) and re.fullmatch('[0-9a-f]{40}',controller)
    work=Path.cwd()/('dispatch-nightly-ready-'+revision[:12]);work.mkdir(exist_ok=True)
    if args.get('action')=='status':
        data=json.loads((work/'summary.json').read_text())
        print(json.dumps({key:value for key,value in data.items() if key not in ('runner_sha256','plan')}))
        return 0
    previous={}
    if args.get('reuse_preflight'):
        previous=json.loads((work/'summary.json').read_text())
        assert previous['revision']==revision and previous['controller_revision']==args['resume_preflight_controller'],'PREFLIGHT_SOURCE_MISMATCH'
    assert not (Path.cwd()/'nightly-suite.active.json').exists(),'NIGHTLY_ACTIVE_OR_RECOVERY_REQUIRED'
    report=dict(runtime=args.get('runtime','container'),revision=revision,controller_revision=controller,status='FAIL',npu_test_run=False,
                npu_initialized=False,monitor_started=False,automatic_launch_enabled=False,nodes=[])
    try:
        common={key:args[key] for key in ('revision','host','credential_file')}
        common['root_prefix']=args.get('root_prefix');common['full_source']=args.get('full_source',False)
        common['runtime']=args.get('runtime','container');assert common['runtime'] in ('host','container')
        if not args.get('reuse_staged',False):
            if args.get('reuse_build',False):
                built=json.loads((Path.cwd()/('tilexr-basic-prepare-'+revision[:12])/'summary.json').read_text())
                assert built.get('runtime','container')==common['runtime']
                assert built['status']=='PASS' and built['revision']==revision,'BUILD_NOT_VERIFIED'
            else:
                report['active_stage']='build'
                with (work/'build.log').open('w') as output,contextlib.redirect_stdout(output):
                    code=pod_prepare_dispatch.main(dict(common,container='deepep_test_zzy',sdk_revision=args['sdk_revision']))
                assert code==0,'BUILD_FAILED'
            report['active_stage']='stage'
            with (work/'stage.log').open('w') as output,contextlib.redirect_stdout(output):
                code=pod_stage_basic.main(dict(common,resume_failed=args.get('resume_stage_failed',args.get('reuse_build',False))))
            assert code==0,'STAGE_FAILED'
        stage=json.loads((Path.cwd()/('basic-cluster-stage-'+revision[:12])/'summary.json').read_text())
        assert stage.get('runtime','container')==common['runtime']
        assert stage['status']=='PASS' and stage['revision']==revision and len(stage['nodes'])==8
        artifacts=stage['nodes'][0]['artifacts']
        assert all(row['status']=='PASS' and row['artifacts']==artifacts for row in stage['nodes'])
        report['artifacts']=artifacts
        if previous.get('artifacts') is not None:assert previous['artifacts']==artifacts,'PREFLIGHT_ARTIFACTS_CHANGED'
        cached={row['node']:row for row in previous.get('nodes',[])
                if row.get('status')=='PASS' and row.get('runtime','container')==common['runtime'] and row.get('revision')==revision
                and row.get('nightly_cases')==312 and row.get('local_cases')==(312 if row['node']<4 else 276)}
        report['preflight_reused_nodes']=sorted(cached)
        report['active_stage']='nightly_preflight'
        transport=PodTransport(args,work)
        body=Path(__file__).with_name('remote_dispatch_control.py').read_text()
        run_id='pod94-nightly-preflight-'+revision[:12]
        def call(node,action):
            config=dict(root_prefix=common['root_prefix'],runtime=common['runtime'],revision=revision,run_id=run_id,node=node,action=action,seed=transport.hosts[0],artifacts=artifacts)
            row=transport.call(node,'CONFIG='+repr(config)+'\n'+body,150,action)
            if row.get('revision')!=revision or row.get('run_id')!=run_id:
                return dict(node=node,host=transport.hosts[node],status='UNKNOWN',reason=row.get('reason','IDENTITY_NOT_VERIFIED'))
            return row
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            report['nodes']=list(pool.map(lambda node:cached[node] if node in cached else call(node,'nightly_prepare'),range(8)))
        assert all(row.get('status')=='PASS' and row.get('nightly_cases')==312 for row in report['nodes']),'NIGHTLY_PREFLIGHT_FAILED'
        plan=call(0,'nightly_plan')
        assert plan.get('status')=='PASS'
        phases=plan['phases']
        assert {key:sum(len(names) for names in phase['groups'].values()) for key,phase in phases.items()}=={'base':72,'groups32':36,'groups64':72,'ratio':108,'tails':24}
        assert len(set().union(*(set(names) for phase in phases.values() for names in phase['groups'].values())))==312
        (work/'cases.json').write_text(json.dumps(phases,indent=2))
        report['active_stage']='burst_prepare'
        burst_args=dict(common,revision=BURST_REVISION,sdk_revision=(revision if common['runtime']=='host' and not args['sdk_revision'] else args['sdk_revision']),
                        reuse_build=args.get('reuse_burst_build',False),reuse_staged=args.get('reuse_burst_staged',False),
                        resume_failed=args.get('resume_burst_failed',False))
        with (work/'burst-prepare.log').open('w') as log,contextlib.redirect_stdout(log):
            assert pod_prepare_burst_nightly.main(burst_args)==0,'BURST_PREPARE_FAILED'
        burst=json.loads((Path.cwd()/('burst-nightly-ready-'+BURST_REVISION[:12])/'summary.json').read_text())
        assert burst['status']=='PREPARED_PAUSED'
        report['burst']=burst
        combined=dict(phases)
        combined['burst']=dict(nodes=8,source_revision=BURST_REVISION,specs=burst['cases'],groups={'16:16':list(burst['cases'])})
        (work/'cases.json').write_text(json.dumps(combined,indent=2))
        report['sources']={'dispatch':revision,'burst':BURST_REVISION}
        runner=work/'runner';runner.mkdir(exist_ok=True)
        names=('pod_run_dispatch_nightly.py','pod_run_grouped_nightly.py','nightly_records.py','pod_transport.py','native_ssh_probe.py','remote_dispatch_control.py','pod_run_all_nightly.py','burst_matrix.py','nightly_status.py','pod_ssh_auth.py')
        hashes={}
        for name in names:
            content=Path(__file__).with_name(name).read_bytes();compile(content,name,'exec')
            shutil.copyfile(Path(__file__).with_name(name),runner/name)
            hashes[name]=hashlib.sha256(content).hexdigest()
        task_name=write_launchers(work,revision,controller,dict(common,burst_revision=BURST_REVISION,burst_adapter_sha256=burst['adapter_sha256']))
        if os.name=='nt' and args.get('register_scheduler',True):
            registered=subprocess.run([sys.executable,str(work/'scheduler.py'),'--register'],capture_output=True,text=True,timeout=45)
            (work/'scheduler-registration.log').write_text(registered.stdout+registered.stderr)
            assert registered.returncode==0,'SCHEDULER_REGISTRATION_FAILED'
            report['scheduler']=json.loads(registered.stdout)
            assert report['scheduler']['state']=='Ready' and report['scheduler']['trigger_count']==0,'SCHEDULER_NOT_PAUSED_READY'
        report.update(runtime=common['runtime'],status='PREPARED_PAUSED',expected_cases=320,phase_cases={'base':72,'groups32':36,'groups64':72,'ratio':108,'tails':24,'burst':8},
                      rounds={'warmup':5,'samples':5},artifacts=artifacts,runner_sha256=hashes,
                      starter=str(work/'start-nightly.py'),command_file=str(work/'run-nightly.cmd'),
                      task_name=task_name,status_command=str(work/'status-nightly.cmd'),case_timeout_seconds=120,retry_failed=1,max_wall_seconds=28800,
                      candidate_root=((common['root_prefix'] or '/tmp/tilexr-native-86d5-') if common['runtime']=='host' else '/workspace/tilexr-dispatch-86d5-')+revision[:12])
    except Exception as exc:
        report['error_type']=type(exc).__name__
        report['reason']=str(exc)[:100] if isinstance(exc,AssertionError) else None
    (work/'summary.json').write_text(json.dumps(report,indent=2))
    result={key:value for key,value in report.items() if key not in ('runner_sha256','nodes','burst')}
    result['nodes']=[{key:row.get(key) for key in ('node','status','nightly_cases','local_cases','reason','error_type')} for row in report['nodes']]
    if 'burst' in report:result['burst']={k:report['burst'].get(k) for k in ('revision','status','expected_cases','rounds','artifacts','adapter_sha256')}
    print(json.dumps(result))
    return 0 if report['status']=='PREPARED_PAUSED' else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
