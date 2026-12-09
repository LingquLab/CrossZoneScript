"""按同一拓扑和QP配置连续执行多例，释放NPU后解析完整前缀并保存检查点。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import shutil
import time

from nightly_records import atomic,save_records
from pod_transport import PodTransport


def validate_control_adoption(args,previous_id):
    assert args.get('adopt_control_deployment')==previous_id,'RESUME_DEPLOYMENT_CHANGED'
    current=args['deployment_id']
    assert all(re.fullmatch('[0-9a-f]{64}',value) for value in (previous_id,current))
    directory=Path(args['root_prefix']).parent/'deployments'
    old=json.loads((directory/previous_id/'manifest.json').read_text())
    new=json.loads((directory/current/'manifest.json').read_text())
    assert old['suites']==new['suites'],'MEASUREMENT_SOURCES_SDK_OR_BINARIES_CHANGED'


def main(args):
    revision,run_id=args['revision'],args['run_id'];suite=args.get('suite','dispatch')
    assert re.fullmatch('[0-9a-f]{40}',revision) and re.fullmatch('[A-Za-z0-9_.-]{1,64}',run_id)
    assert suite in ('dispatch','burst') and args.get('start') is True
    assert 30<=args.get('case_timeout_seconds',120)<=180 and args.get('retry_failed',1) in (0,1)
    assert 120<=args.get('max_wall_seconds',28800)<=28800
    expected=312 if suite=='dispatch' else 8
    seconds=args.get('batch_window_seconds',270);cooldown=args.get('cooldown_seconds',60)
    assert 120<=seconds<=270 and cooldown>=60
    size=args.get('batch_size',36);assert 1<=size<=36
    work=Path.cwd()/('dispatch-nightly-'+run_id);work.mkdir(exist_ok=True)
    assert not (work/'summary.json').exists(),'RUN_ID_ALREADY_USED'
    deadline=time.monotonic()+args.get('max_wall_seconds',28800)
    lock=os.open(work/'active.lock',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(lock)
    report=dict(schema_version=2,runtime=args.get('runtime','host'),deployment_id=args.get('deployment_id'),
                revision=revision,controller_revision=args.get('controller_revision'),run_id=run_id,
                controller_pid=os.getpid(),expected_cases=expected,status='PREFLIGHT',cases={},attempts=[],
                npu_test_run=False,concurrent_cases=1,batch_mode=True,batch_size=size,
                batch_window_seconds=seconds,cooldown_seconds=cooldown)
    transport=PodTransport(args,work);body=Path(__file__).with_name('remote_dispatch_control.py').read_text()
    active=None;settings=None;selected=[];released=None
    def save():save_records(work,report,expected)
    def call(node,action,extra=None,budget=60):
        cfg=dict(args,node=node,suite=suite,revision=revision,run_id=run_id,action=action,seed=transport.hosts[0],adapter_sha256=args.get('burst_adapter_sha256'))
        cfg.update(extra or {})
        row=transport.call(node,'CONFIG='+repr(cfg)+'\n'+body,budget,action)
        if row.get('revision')!=revision or row.get('run_id')!=run_id:return dict(node=node,status='UNKNOWN',reason='IDENTITY_NOT_VERIFIED')
        return row
    def calls(nodes,action,extra=None,budget=60):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(lambda n:call(n,action,extra,budget),nodes))
    def stopped():
        if (work/'stop.requested').exists():raise RuntimeError('STOP_REQUESTED')
        if time.monotonic()+120>=deadline:raise RuntimeError('TOTAL_TIME_LIMIT')
    def gate(nodes):
        consecutive=0
        while True:
            stopped();tick=time.monotonic();rows=calls(nodes,'gate',budget=30)
            assert all(r.get('status')=='OBSERVED' and len(r.get('devices',[]))==8 and all(d['state'] in ('idle','busy') for d in r['devices']) for r in rows),'COMMON_ENVIRONMENT_OCCUPANCY_UNKNOWN'
            consecutive=consecutive+1 if all(r.get('all_idle') for r in rows) else 0
            report.update(status='WAITING_IDLE',consecutive_idle=consecutive);save()
            if consecutive>=2:return
            time.sleep(max(0,5-(time.monotonic()-tick)))
    def execute(names):
        nonlocal active,settings,selected,released
        selected=names;first=report['cases'][names[0]];nodes=list(range(first['nodes']))
        gate(nodes);stopped();assert shutil.disk_usage(work).free>=5*(1<<30),'LOCAL_DISK_SPACE_LOW'
        budget=min(seconds,int(deadline-time.monotonic())-30)
        active='batch'+str(len(report['attempts'])+1).zfill(4)+'-'+first['phase']
        excluded=[n for n,c in report['cases'].items() if c['phase']==first['phase'] and n not in names]
        settings=dict(grouped_batch=True,nightly_long_run=True,nightly_phase=first['phase'],nodes=first['nodes'],qps=first['qps'],
                      case_name=names[0] if suite=='burst' else None,skip_cases=excluded,attempt=active,
                      batch_timeout_seconds=budget,case_timeout_seconds=args.get('case_timeout_seconds',120),
                      port=28800+(len(report['attempts'])%1000)*8)
        for name in names:
            item=report['cases'][name];item.update(status='RUNNING',attempts=item['attempts']+1)
        report.update(status='RUNNING',active_cases=names,active_case=names[0],active_settings=settings,npu_may_be_active=True);save()
        start=time.monotonic();rows=[];sent=False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures=[pool.submit(call,n,'run',settings,budget+75) for n in nodes]
            for future in concurrent.futures.as_completed(futures):
                row=future.result();rows.append(row);report['npu_test_run']|=row.get('npu_test_run',False)
                if (row.get('reason') or row.get('status')!='PASS') and not sent:
                    calls(nodes,'stop',{'attempt':active},45);sent=True
        cleaned=calls(range(8),'cleanup',budget=45);report['cleanup']=cleaned
        released=time.monotonic();report['npu_released_at']=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
        assert all(r.get('status')=='PASS' and r.get('owned_remaining')==0 for r in cleaned),'CLEANUP_NOT_CONFIRMED'
        report.update(status='COLLECTING_AFTER_RELEASE',npu_may_be_active=False);save()
        parsed=calls(nodes,'harvest',settings,90)
        record=dict(execution=active,cases=names,phase=first['phase'],nodes=rows,harvest=parsed,
                    npu_window_seconds=released-start,results_collected_after_release=True)
        report['attempts'].append(record)
        common=any(r.get('status') in ('UNKNOWN','BUSY') or r.get('reason') in ('FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY','BATCH_INIT_TIMEOUT') for r in rows)
        common|=any(r.get('status')!='PASS' or r.get('common_environment_error') for r in parsed)
        assert not common,'COMMON_ENVIRONMENT_FAILURE'
        assert all(set(r.get('cases',[]))==set(names) for r in parsed),'BATCH_MANIFEST_MISMATCH'
        seed=next(r for r in parsed if r['node']==0);complete=0
        for name in names:
            item=report['cases'][name]
            passed=all(name in r.get('passed_cases',[]) for r in parsed)
            failed=all(name in r.get('failed_cases',[]) for r in parsed)
            metrics=seed.get('metrics',{}).get(name)
            item.update(logs={str(r['node']):r.get('output') for r in rows},last_execution=active,
                        wall_seconds=None,batch_wall_seconds=record['npu_window_seconds'])
            if passed and metrics:
                item.update(status='PASS',reason=None,metrics=metrics,measured_deployment_id=report['deployment_id'],measured_run_id=run_id);complete+=1
            elif failed:
                errors=[e for r in parsed for e in r.get('errors',[]) if 'key='+name+' ' in e.get('message','')][:16]
                item.update(status='FAIL',reason='PAYLOAD_VALIDATION_FAILED',failed_attempts=item.get('failed_attempts',0)+1,errors=errors);complete+=1
            else:item.update(status='PENDING',reason='BATCH_PREFIX_NOT_COMPLETED')
            if any(r.get('reason')=='CASE_TIMEOUT' and r.get('current_case')==name for r in rows):
                item.update(status='FAIL',reason='CASE_TIMEOUT',failed_attempts=item.get('failed_attempts',0)+1);complete+=1
        record['complete_cases']=complete;record['collection_seconds']=time.monotonic()-released
        active=None;report.pop('active_case',None);report.pop('active_cases',None);report.pop('active_settings',None);save()
        assert complete>0,'BATCH_NO_VALIDATED_PROGRESS'
        # CPU收集与让出资源的60秒重叠；下一批仍要重新确认连续两次空闲。
        while time.monotonic()<released+cooldown:
            if (work/'stop.requested').exists():raise RuntimeError('STOP_REQUESTED')
            report['status']='COOLDOWN';save();time.sleep(min(5,max(0,released+cooldown-time.monotonic())))
    try:
        save();stage=json.loads((Path.cwd()/('basic-cluster-stage-'+revision[:12])/'summary.json').read_text())
        assert stage['status']=='PASS' and stage['revision']==revision and stage.get('runtime','container')==args.get('runtime','host')
        report['artifacts']=stage['nodes'][0]['artifacts']
        rows=calls(range(8),'nightly_prepare',{'artifacts':report['artifacts']},150);report['preflight']=rows
        assert all(r.get('status')=='PASS' and r.get('nightly_cases')==expected for r in rows),'NIGHTLY_PREFLIGHT_FAILED'
        plan=call(0,'nightly_plan');assert plan.get('status')=='PASS','NIGHTLY_PLAN_FAILED'
        for phase,p in plan['phases'].items():
            for qps,names in p['groups'].items():
                for name in names:
                    assert name not in report['cases']
                    report['cases'][name]=dict(phase=phase,qps=qps,nodes=p['nodes'],status='PENDING',attempts=0,failed_attempts=0,config=p['specs'][name])
        assert len(report['cases'])==expected
        atomic(work/'config.json',dict(arguments=args,plan=plan['phases'],artifacts=report['artifacts']))
        if args.get('resume_run_id'):
            old_id=args['resume_run_id'];assert re.fullmatch('[A-Za-z0-9_.-]{1,64}',old_id) and old_id!=run_id
            oldroot=Path.cwd()/('dispatch-nightly-'+old_id);previous=json.loads((oldroot/'summary.json').read_text())
            assert previous['revision']==revision and previous['runtime']==report['runtime']
            if previous['deployment_id']!=report['deployment_id']:
                validate_control_adoption(args,previous['deployment_id'])
                before=json.loads((oldroot/'config.json').read_text())
                changed={'run_id','max_wall_seconds','controller_revision','deployment_id','resume_run_id','adopt_control_deployment'}
                assert {k:v for k,v in before['arguments'].items() if k not in changed}=={k:v for k,v in args.items() if k not in changed},'MEASUREMENT_POLICY_CHANGED'
                assert before['plan']==plan['phases'],'MEASUREMENT_MATRIX_CHANGED'
                assert previous['artifacts']==report['artifacts'],'MEASUREMENT_ARTIFACTS_CHANGED'
                report['adopted_control_deployment']=previous['deployment_id']
            if (oldroot/'active.lock').exists():
                pid=previous.get('controller_pid');assert os.name=='posix' and pid and not Path('/proc',str(pid)).exists(),'PREVIOUS_CONTROLLER_STILL_RUNNING_OR_UNKNOWN'
                def recover(node):
                    cfg=dict(args,node=node,action='cleanup',revision=revision,run_id=old_id,suite=suite,seed=transport.hosts[0])
                    return transport.call(node,'CONFIG='+repr(cfg)+'\n'+body,45,'recover-cleanup')
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:cleaned=list(pool.map(recover,range(8)))
                assert all(r.get('status')=='PASS' and r.get('run_id')==old_id and r.get('revision')==revision and r.get('owned_remaining')==0 for r in cleaned),'PREVIOUS_CLEANUP_NOT_CONFIRMED'
                previous['cleanup']=cleaned;report['resume_cleanup']=cleaned;(oldroot/'active.lock').unlink()
            assert len(previous.get('cleanup',[]))==8 and all(r.get('status')=='PASS' and r.get('owned_remaining')==0 for r in previous['cleanup'])
            assert set(previous['cases'])==set(report['cases'])
            for name,item in previous['cases'].items():
                assert item['config']==report['cases'][name]['config'],'CASE_CONFIG_CHANGED'
                if item['status']=='PASS':
                    item.setdefault('measured_deployment_id',previous['deployment_id'])
                    path=Path(item.get('logs',{}).get('0') or '')
                    source=path.parts[path.parts.index('watch')+1] if 'watch' in path.parts else old_id
                    item.setdefault('measured_run_id',source)
                report['cases'][name]=item
                if item['status'] not in ('PASS','FAIL'):item['status']='PENDING'
            report['resumed_from']=old_id
        save()
        for retry in (False,True):
            if retry and not args.get('retry_failed',1):break
            while True:
                pending=[n for n,c in report['cases'].items() if c['status']=='FAIL' and c.get('failed_attempts',0)<2] if retry else [n for n,c in report['cases'].items() if c['status']=='PENDING']
                if not pending:break
                stopped();first=report['cases'][pending[0]]
                names=[n for n in pending if all(report['cases'][n][k]==first[k] for k in ('phase','qps','nodes'))]
                execute(names[:1 if suite=='burst' else size])
        report['status']='PASS' if all(c['status']=='PASS' for c in report['cases'].values()) else 'FAIL'
    except BaseException as exc:
        reason=str(exc)[:160] if isinstance(exc,(RuntimeError,AssertionError)) else type(exc).__name__
        report.update(status='INCOMPLETE' if reason in ('TOTAL_TIME_LIMIT','STOP_REQUESTED') else 'BLOCKED',reason=reason)
        if active:
            calls(range(8),'stop',{'attempt':active},45)
            for name in selected:
                if report['cases'][name]['status']=='RUNNING':report['cases'][name].update(status='PENDING',reason=reason)
        report['cleanup']=calls(range(8),'cleanup',budget=45)
        report['npu_may_be_active']=not all(r.get('status')=='PASS' and r.get('owned_remaining')==0 for r in report['cleanup'])
    finally:
        save()
        if len(report.get('cleanup',[]))==8 and all(r.get('status')=='PASS' and r.get('owned_remaining')==0 for r in report['cleanup']):(work/'active.lock').unlink(missing_ok=True)
    print(json.dumps({k:report.get(k) for k in ('run_id','status','reason','cases_passed','cases_failed','cases_pending','npu_test_run','expected_cases')}))
    return 0 if report['status']=='PASS' else 2

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
