"""逐例启动指定套件，保存检查点并在末尾有限重试；公共环境异常停止，只清理本任务进程。"""
import argparse
import concurrent.futures
import csv
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from pod_transport import PodTransport


def compact(report):
    keys=('revision','controller_revision','run_id','schema_version','status','expected_cases',
          'cases_passed','cases_failed','cases_pending','npu_test_run','active_case','updated_at','reason')
    return {key:report[key] for key in keys if key in report}


def main(args):
    revision,run_id=args['revision'],args['run_id']
    suite=args.get('suite','dispatch');assert suite in ('dispatch','burst')
    expected=8 if suite=='burst' else 312
    assert re.fullmatch('[0-9a-f]{40}',revision) and re.fullmatch('[A-Za-z0-9_.-]{1,64}',run_id)
    work=Path.cwd()/('dispatch-nightly-'+run_id)
    if args.get('action')=='status':
        print(json.dumps(compact(json.loads((work/'summary.json').read_text()))) if (work/'summary.json').is_file() else '{"status":"NOT_FOUND"}')
        return 0
    assert args.get('start') is True,'PREPARED_PAUSED_USE_EXPLICIT_START'
    work.mkdir(exist_ok=True)
    assert not (work/'summary.json').exists(),'RUN_ID_ALREADY_USED'
    timeout=args.get('case_timeout_seconds',120);retries=args.get('retry_failed',1)
    assert 30<=timeout<=180 and retries in (0,1)
    wall_limit=args.get('max_wall_seconds',28800);assert 60<=wall_limit<=28800
    deadline=time.monotonic()+wall_limit
    lock=os.open(work/'active.lock',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(lock)
    report=dict(deployment_id=args.get('deployment_id'),runtime=args.get('runtime','container'),revision=revision,controller_revision=args.get('controller_revision'),run_id=run_id,schema_version=2,
                status='PREFLIGHT',expected_cases=expected,cases_passed=0,cases_failed=0,cases_pending=expected,
                npu_test_run=False,case_timeout_seconds=timeout,retry_failed=retries,max_wall_seconds=wall_limit,
                concurrent_cases=1,controller_pid=os.getpid(),cases={},attempts=[])
    transport=PodTransport(args,work)
    body=Path(__file__).with_name('remote_dispatch_control.py').read_text()
    active=None
    accepted_nodes=set()

    def atomic(path,value):
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,indent=2));temp.replace(path)

    def save():
        records=report['cases']
        passed=[name for name,row in records.items() if row['status']=='PASS']
        failed=[name for name,row in records.items() if row['status']=='FAIL']
        report.update(passed_cases=passed,failed_cases=failed,cases_passed=len(passed),cases_failed=len(failed),
                      cases_pending=expected-len(passed)-len(failed),updated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
        atomic(work/'summary.json',report)
        atomic(work/'failures.json',[dict(name=name,**row) for name,row in records.items() if row['status'] in ('FAIL','BLOCKED')])
        with (work/'results-csv.tmp').open('w',newline='',encoding='utf-8') as f:
            writer=csv.writer(f)
            writer.writerow(['case','phase','world','bs','row_bytes','jetty','group_mode','transport','target_mte_pct',
                             'actual_mte_pct','hidden','pack','pause_us','warmup','samples','mean_us','status','attempts','p50_us','clos_gb_s_per_card','fullmesh_gb_s_per_card',
                             'total_gb_s_per_card','burst_mean_total_gb_s_per_card','burst_active_total_gb_s_per_card','burst_tail_us','burst_doorbells_per_rank','payload_bytes','urma_bytes','mte_bytes','wall_seconds','reason'])
            for name,row in records.items():
                metrics=row.get('metrics',{});bw=metrics.get('bandwidth_gb_s_per_rank',{});config=row.get('config',{})
                path=config.get('mesh_transport','');target=0 if path=='all_urma' else 100 if path=='all_mem' else int(path[9:]) if path.startswith('all_mixed') else None
                payload=metrics.get('payload_bytes',{}).get('total')
                mem=sum(metrics.get(key,{}).get('mem',0) for key in ('clos_transport_bytes','mesh_transport_bytes'))
                urma=sum(metrics.get(key,{}).get('urma',0) for key in ('clos_transport_bytes','mesh_transport_bytes'))
                writer.writerow([name,row['phase'],row['nodes']*8,config.get('bs'),config.get('row_bytes'),row['qps'],
                                 config.get('group_mode'),path,target,100*mem/payload if payload else None,
                                 config.get('hidden'),config.get('pack'),config.get('pause_us',0),config.get('warmup',5),config.get('samples',5),metrics.get('mean_us'),row['status'],row['attempts'],metrics.get('p50_us'),
                                 *[bw.get(plane,{}).get('p50') for plane in ('clos','fullmesh','total')],
                                 *[metrics.get('stage_summary',{}).get(key) for key in ('eff_total_bw_gbs','active_total_bw_gbs','tail_us','doorbells_per_rank')],
                                 payload,urma,mem,row.get('wall_seconds'),row.get('reason')])
        (work/'results-csv.tmp').replace(work/'results.csv')


    def call(node,action,extra=None,budget=60):
        config=dict(root_prefix=args.get('root_prefix'),runtime=args.get('runtime','container'),suite=suite,revision=revision,run_id=run_id,node=node,action=action,seed=transport.hosts[0],adapter_sha256=args.get('burst_adapter_sha256'),sdk_artifacts=args.get('sdk_artifacts',{}));config.update(extra or {})
        row=transport.call(node,'CONFIG='+repr(config)+'\n'+body,budget,action)
        if row.get('revision')!=revision or row.get('run_id')!=run_id:
            return dict(node=node,status='UNKNOWN',reason=row.get('reason','IDENTITY_NOT_VERIFIED'))
        return row

    def calls(nodes,action,extra=None,budget=60):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda node:call(node,action,extra,budget),nodes))

    def idle(nodes):
        nonlocal accepted_nodes
        consecutive=0
        needed=1 if set(nodes)<=accepted_nodes else 2
        while time.monotonic()+timeout+45<deadline:
            if (work/'stop.requested').exists():raise RuntimeError('STOP_REQUESTED')
            started=time.monotonic();rows=calls(nodes,'gate',budget=30)
            if any(row.get('status')=='UNKNOWN' for row in rows):raise RuntimeError('COMMON_ENVIRONMENT_OCCUPANCY_UNKNOWN')
            all_idle=all(row.get('all_idle') for row in rows)
            consecutive=consecutive+1 if all_idle else 0
            if not all_idle:accepted_nodes=set();needed=2
            report.update(status='WAITING_IDLE',consecutive_idle=consecutive);save()
            if consecutive>=needed:
                accepted_nodes=set(nodes)
                return
            time.sleep(max(0,5-(time.monotonic()-started)))
        raise RuntimeError('TOTAL_TIME_LIMIT')

    def execute(name):
        nonlocal active
        item=report['cases'][name];nodes=list(range(item['nodes']))
        idle(nodes)
        assert shutil.disk_usage(work).free>=5*(1<<30),'LOCAL_DISK_SPACE_LOW'
        index=len(report['attempts'])+1
        active='case'+str(index).zfill(4)+'-'+item['phase']
        attempt_started=time.monotonic()
        item.update(status='RUNNING',attempts=item['attempts']+1)
        report.update(status='RUNNING',active_case=name);save()
        settings=dict(nightly_phase=item['phase'],nightly_long_run=True,nodes=item['nodes'],qps=item['qps'],
                      case_name=name,attempt=active,skip_cases=[],port=28800+(index%1000)*8,batch_timeout_seconds=timeout)
        rows=[];stopped=False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures=[pool.submit(call,node,'run',settings,timeout+75) for node in nodes]
            for future in concurrent.futures.as_completed(futures):
                row=future.result();rows.append(row);report['npu_test_run']|=row.get('npu_test_run',False)
                if not row.get('batch_complete',False) and not stopped:
                    calls(nodes,'stop',{'attempt':active},45);stopped=True
        cleaned=calls(range(8),'cleanup',budget=45);report['cleanup']=cleaned
        record=dict(case=name,attempt=item['attempts'],execution=active,phase=item['phase'],nodes=rows)
        report['attempts'].append(record)
        def finish():
            item['wall_seconds']=time.monotonic()-attempt_started
            record.update(status=item['status'],reason=item.get('reason'),wall_seconds=item['wall_seconds'])
            with (work/'attempts.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(record)+'\n')
            save()
        common=any(row.get('status') in ('UNKNOWN','BUSY') or row.get('common_environment_error') or
                   row.get('reason')=='FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY' for row in rows)
        if not all(row.get('status')=='PASS' and row.get('owned_remaining')==0 for row in cleaned):
            item.update(status='BLOCKED',reason='CLEANUP_NOT_CONFIRMED');finish();raise RuntimeError('CLEANUP_NOT_CONFIRMED')
        active=None;report.pop('active_case',None)
        confirmed=all(row.get('status')=='PASS' and row.get('batch_complete') and not row.get('reason') and name in row.get('passed_cases',[]) and row.get('cases')==[name] for row in rows)
        metrics=next((row.get('metrics',{}).get(name) for row in rows if row['node']==0),None)
        if common:
            item.update(status='BLOCKED',reason='COMMON_ENVIRONMENT_FAILURE');finish();raise RuntimeError('COMMON_ENVIRONMENT_FAILURE')
        if confirmed and metrics:
            item.update(status='PASS',reason=None,metrics=metrics)
        else:
            timed_out=any(row.get('reason')=='PHASE_TIMEOUT' or row.get('inner_timeout') for row in rows)
            validation=any(name in row.get('failed_cases',[]) for row in rows)
            reason='CASE_TIMEOUT' if timed_out else 'PAYLOAD_VALIDATION_FAILED' if validation else 'CASE_ERROR_OR_INCOMPLETE_RESULT'
            item.update(status='FAIL',failed_attempts=item.get('failed_attempts',0)+1,reason=reason,errors=[e for row in rows for e in row.get('errors',[])])
        item['logs']={str(row['node']):row.get('output') for row in rows}
        item['last_execution']=record['execution'];finish()

    try:
        save();assert shutil.disk_usage(work).free>=5*(1<<30),'LOCAL_DISK_SPACE_LOW'
        stage=json.loads((Path.cwd()/('basic-cluster-stage-'+revision[:12])/'summary.json').read_text())
        assert stage.get('runtime','container')==args.get('runtime','container')
        assert stage['status']=='PASS' and stage['revision']==revision
        report['artifacts']=stage['nodes'][0]['artifacts']
        ready=calls(range(8),'nightly_prepare',{'artifacts':report['artifacts']},150);report['preflight']=ready
        if not all(row.get('status')=='PASS' and row.get('nightly_cases')==expected for row in ready):raise RuntimeError('NIGHTLY_PREFLIGHT_FAILED')
        plan=call(0,'nightly_plan')
        if plan.get('status')!='PASS':raise RuntimeError('NIGHTLY_PLAN_FAILED')
        for phase_name in (('burst',) if suite=='burst' else ('base','groups32','groups64','ratio','tails')):
            phase=plan['phases'][phase_name]
            for qps,names in phase['groups'].items():
                for name in names:
                    assert name not in report['cases'],'DUPLICATE_CASE'
                    report['cases'][name]=dict(phase=phase_name,qps=qps,nodes=phase['nodes'],status='PENDING',attempts=0,failed_attempts=0,
                                              config=phase.get('specs',{}).get(name,{}))
        assert len(report['cases'])==expected,'INCOMPLETE_MATRIX'
        atomic(work/'config.json',dict(arguments=args,plan=plan['phases'],artifacts=report['artifacts']))
        resume=args.get('resume_run_id')
        if resume:
            report['resumed_from']=resume
            assert re.fullmatch('[A-Za-z0-9_.-]{1,64}',resume) and resume!=run_id
            previous_root=Path.cwd()/('dispatch-nightly-'+resume);previous=json.loads((previous_root/'summary.json').read_text())
            assert previous['schema_version']==2 and previous['revision']==revision
            assert previous.get('runtime','container')==args.get('runtime','container')
            assert previous.get('deployment_id')==args.get('deployment_id'),'RESUME_DEPLOYMENT_CHANGED'
            old_pid=previous.get('controller_pid')
            if (previous_root/'active.lock').exists():
                if os.name=='nt':
                    probe=subprocess.run(['tasklist.exe','/FI','PID eq '+str(old_pid),'/FO','CSV','/NH'],capture_output=True,text=True,timeout=10)
                    alive=bool(re.search(r'"'+str(old_pid)+r'"',probe.stdout))
                else:alive=bool(old_pid and Path('/proc',str(old_pid)).exists())
                assert not alive,'PREVIOUS_CONTROLLER_STILL_RUNNING'
                def recover(node):
                    config=dict(root_prefix=args.get('root_prefix'),runtime=args.get('runtime','container'),suite=suite,revision=revision,run_id=resume,node=node,action='cleanup',seed=transport.hosts[0])
                    return transport.call(node,'CONFIG='+repr(config)+'\n'+body,45,'resume-cleanup')
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:cleaned=list(pool.map(recover,range(8)))
                assert all(r.get('run_id')==resume and r.get('revision')==revision and r.get('status')=='PASS' and r.get('owned_remaining')==0 for r in cleaned),'PREVIOUS_CLEANUP_NOT_CONFIRMED'
                report['resume_cleanup']=cleaned
                (previous_root/'active.lock').unlink()
            else:
                assert len(previous.get('cleanup',[]))==8 and all(row.get('owned_remaining')==0 for row in previous['cleanup'])
            assert set(previous['cases'])==set(report['cases'])
            for name,old in previous['cases'].items():
                report['cases'][name]=old
                if old['status'] not in ('PASS','FAIL'):report['cases'][name]['status']='PENDING'
        save()
        for name,item in report['cases'].items():
            if item['status'] not in ('PASS','FAIL'):execute(name)
        # 每个已失败用例最多额外一次，保留原始尝试，成功用例不重复。
        if retries:
            retry_queue=[name for name,item in report['cases'].items() if item['status']=='FAIL' and item.get('failed_attempts',0)<2]
            report['retry_queue']=retry_queue;save()
            for name in retry_queue:execute(name)
        report['status']='PASS' if all(row['status']=='PASS' for row in report['cases'].values()) else 'FAIL'
    except BaseException as exc:
        reason=str(exc)[:100] if isinstance(exc,(RuntimeError,AssertionError)) else type(exc).__name__
        report.update(status='INCOMPLETE' if reason in ('TOTAL_TIME_LIMIT','STOP_REQUESTED') else 'BLOCKED',reason=reason)
        if active:
            calls(range(8),'stop',{'attempt':active},45)
            current=report.get('active_case')
            if current and report['cases'][current]['status']=='RUNNING':report['cases'][current].update(status='PENDING',reason=reason)
        report['cleanup']=calls(range(8),'cleanup',budget=45)
    finally:
        save()
        if len(report.get('cleanup',[]))==8 and all(row.get('owned_remaining')==0 for row in report['cleanup']):(work/'active.lock').unlink(missing_ok=True)
    print(json.dumps(compact(report)))
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
