"""顺序执行Dispatch312和独立burst8，共享墙钟预算并逐套保留断点与结果。"""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def main(args):
    run_id=args['run_id'];assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run_id)
    work=Path.cwd()/('all-nightly-'+run_id);work.mkdir(exist_ok=True)
    limit=args.get('max_wall_seconds',28800);assert 300<=limit<=28800
    end=time.monotonic()+limit
    state=dict(deployment_id=args.get('deployment_id'),run_id=run_id,status='RUNNING',expected_cases=320,suites=[],npu_test_run=False)
    def save():
        state['updated_at']=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
        path=work/'summary.tmp';path.write_text(json.dumps(state,indent=2));path.replace(work/'summary.json')
    def merge():
        rows=[]
        visible=list(state['suites'])
        if state.get('active_run_id') and not any(item['run_id']==state['active_run_id'] for item in visible):
            live=Path.cwd()/('dispatch-nightly-'+state['active_run_id'])/'summary.json'
            if live.is_file():
                data=json.loads(live.read_text());visible.append(dict(suite=state['active_suite'],revision=data['revision'],run_id=data['run_id'],cases_passed=data['cases_passed'],cases_failed=data['cases_failed']))
                state['active_progress']={key:data.get(key) for key in ('status','active_case','cases_passed','cases_failed','cases_pending')}
                state['npu_test_run']|=data.get('npu_test_run',False)
        for suite in visible:
            path=Path.cwd()/('dispatch-nightly-'+suite['run_id'])/'results.csv'
            if path.is_file():
                with path.open(newline='',encoding='utf-8') as f:
                    rows.extend(dict(deployment_id=args.get('deployment_id'),suite=suite['suite'],source_revision=suite['revision'],**row) for row in csv.DictReader(f))
        if rows:
            with (work/'results.tmp').open('w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
            (work/'results.tmp').replace(work/'results.csv')
        (work/'failures.json').write_text(json.dumps([row for row in rows if row['status'] in ('FAIL','BLOCKED')],indent=2))
        state['cases_passed']=sum(int(s.get('cases_passed',0)) for s in visible)
        state['cases_failed']=sum(int(s.get('cases_failed',0)) for s in visible)
        state['cases_carried']=sum(row['status']=='PASS' and bool(row.get('measured_deployment_id')) and row['measured_deployment_id']!=args.get('deployment_id') for row in rows)
        state['cases_pending']=320-state['cases_passed']-state['cases_failed']
        save()
    lock=Path.cwd()/'nightly-suite.active.json'
    def alive(pid):
        if not pid:return False
        if os.name=='nt':
            p=subprocess.run(['tasklist.exe','/FI','PID eq '+str(pid),'/FO','CSV','/NH'],capture_output=True,text=True,timeout=10)
            assert p.returncode==0,'CONTROLLER_STATE_UNKNOWN'
            return bool(re.search(r'"'+str(pid)+r'"',p.stdout))
        return Path('/proc',str(pid)).exists()
    if lock.exists():
        previous=json.loads(lock.read_text());assert not alive(previous['pid']),'ANOTHER_NIGHTLY_CONTROLLER_RUNNING'
        assert args.get('resume_run_id')==previous['run_id'],'STALE_JOB_REQUIRES_RESUME'
        for suffix in ('-d','-b'):
            old=Path.cwd()/('dispatch-nightly-'+previous['run_id']+suffix)/'summary.json'
            if old.is_file():assert not alive(json.loads(old.read_text()).get('controller_pid')),'PREVIOUS_CHILD_STILL_RUNNING'
        lock.unlink()
    fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,'w') as f:json.dump(dict(pid=os.getpid(),run_id=run_id),f)
    process=None
    try:
        assert args.get('start') is True,'PREPARED_PAUSED_USE_EXPLICIT_START'
        for suite,revision,suffix in [('dispatch',args['revision'],'-d'),('burst',args['burst_revision'],'-b')]:
            if (work/'stop.requested').exists():state.update(status='INCOMPLETE',reason='STOP_REQUESTED');break
            left=int(end-time.monotonic())
            if left<(120 if args.get('batch_mode') else 300):state.update(status='INCOMPLETE',reason='TOTAL_TIME_LIMIT');break
            child=dict(args,suite=suite,revision=revision,run_id=run_id+suffix,max_wall_seconds=left)
            child.pop('resume_run_id',None)
            if args.get('resume_run_id'):
                old=args['resume_run_id']+suffix
                if (Path.cwd()/('dispatch-nightly-'+old)/'summary.json').is_file():child['resume_run_id']=old
            cfg=work/(suite+'-args.json');cfg.write_text(json.dumps(child,indent=2))
            state['active_run_id']=child['run_id'];state['active_suite']=suite;save()
            with (work/(suite+'-console.log')).open('ab') as log:
                process=subprocess.Popen([sys.executable,str(Path(__file__).with_name('pod_run_dispatch_nightly.py')),'--args-file',str(cfg)],stdout=log,stderr=subprocess.STDOUT)
                state['active_controller_pid']=process.pid;save()
                while process.poll() is None:
                    if (work/'stop.requested').exists():
                        target=Path.cwd()/('dispatch-nightly-'+child['run_id']);target.mkdir(exist_ok=True);(target/'stop.requested').touch()
                    live=Path.cwd()/('dispatch-nightly-'+child['run_id'])/'summary.json'
                    running=json.loads(live.read_text()) if args.get('batch_mode') and live.is_file() else {}
                    if running.get('status')=='RUNNING':
                        state['active_progress']={k:running.get(k) for k in ('status','active_case','active_cases','cases_passed','cases_failed','cases_pending')}
                        save()
                    else:merge()
                    time.sleep(5)
            result_path=Path.cwd()/('dispatch-nightly-'+child['run_id'])/'summary.json'
            assert result_path.is_file(),'CHILD_RESULT_MISSING'
            result=json.loads(result_path.read_text())
            assert result['revision']==revision and result['run_id']==child['run_id']
            state['suites'].append(dict(suite=suite,revision=revision,run_id=child['run_id'],
                **{k:result.get(k) for k in ('status','cases_passed','cases_failed','cases_pending','reason')}))
            state['npu_test_run']|=result.get('npu_test_run',False);merge()
            if result['status'] not in ('PASS','FAIL'):
                state.update(status=result['status'],reason=result.get('reason'));break
        else:state['status']='PASS' if all(s['status']=='PASS' for s in state['suites']) else 'FAIL'
    except Exception as exc:
        state.update(status='BLOCKED',reason=type(exc).__name__+':'+str(exc)[:100])
        if process is not None and process.poll() is None:
            target=Path.cwd()/('dispatch-nightly-'+state['active_run_id']);target.mkdir(exist_ok=True);(target/'stop.requested').touch()
            try:process.wait(timeout=90)
            except subprocess.TimeoutExpired:state['reason']='CHILD_STOP_NOT_CONFIRMED'
    finally:
        merge()
        cleaned=process is None or process.poll() is not None
        for suffix in ('-d','-b'):
            path=Path.cwd()/('dispatch-nightly-'+run_id+suffix)/'summary.json'
            if path.is_file():
                data=json.loads(path.read_text());cleaned &= len(data.get('cleanup',[]))==8 and all(row.get('status')=='PASS' and row.get('owned_remaining')==0 for row in data['cleanup'])
        if cleaned:lock.unlink(missing_ok=True)
    print(json.dumps({k:v for k,v in state.items() if k not in ('active_controller_pid',)}))
    return 0 if state['status']=='PASS' else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
