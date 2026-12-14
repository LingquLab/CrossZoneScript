"""Run prepared small-BS cases with 30-minute waits and one two-hour deadline."""
from datetime import datetime, timezone
import fcntl
import inspect
import json
from pathlib import Path
import subprocess
import time

PLAN=(32,64,128)
WAIT_SECONDS=1800
TOTAL_SECONDS=7200


def retry_allowed(active, hosts):
    cleanup=active.get('cleanup',[])
    if active.get('cleanup_error') or len(cleanup)!=len(hosts) or {r['host'] for r in cleanup}!=set(hosts) or any(r['active_task_processes'] for r in cleanup):
        return False
    if (active.get('error_type')=='TimeoutError' and not active.get('test_started')
            and not active.get('run_signal_at_utc')):
        return True
    result=active.get('classification',{})
    return (result.get('kind')=='resource_conflict' and result.get('retry') is True
            and not result.get('errors') and not active.get('cleanup_error'))


def drive(state, run_case, save, now, deadline, pause, hosts):
    for bs in PLAN:
        if bs in state['completed_bs']:
            continue
        while now()<deadline:
            state.update(stage='campaign_running',active_bs=bs,resource_wait_used_seconds=0,
                         resource_wait_timeout_seconds=WAIT_SECONDS,resource_poll_interval_seconds=10)
            save()
            if run_case(state,'m128',bs,'baseline',save):
                state['completed_bs'].append(bs)
                save()
                break
            active=state['active_case']
            state['campaign_attempts'].append(dict(run_id=active['run_id'],bs=bs,
                error_type=active.get('error_type'),classification=active.get('classification'),
                retryable=retry_allowed(active,hosts)))
            save()
            if now()>=deadline:
                state.update(stage='campaign_deadline_reached',pass_=False)
                save()
                return
            if not retry_allowed(active,hosts):
                state.update(stage='stopped_non_resource_failure',pass_=False)
                save()
                return
            state['stage']='retry_delay'
            save()
            pause(min(10,max(0,deadline-now())))
        else:
            state.update(stage='campaign_deadline_reached',pass_=False)
            save()
            return
    state.update(stage='benchmark_complete',pass_=True)
    save()


def main():
    import run_server as runner
    from constants import COMMITS
    root=Path(__file__).parent;assets=root.parent
    with open('/tmp/podc-m128-environment-smoke-948612e9.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        path=assets/'benchmark-state.json';state=json.loads(path.read_text())
        prior=state['active_case'];hosts=runner.controller.HOSTS
        assert state['commits']==COMMITS and state['stage']=='stopped_case_failure'
        assert not state['cases'] and not state['completed_bs']
        assert prior['run_id']=='20261214T155617391815Z-m128-bs32-baseline-prestarted'
        assert prior.get('error_type')=='TimeoutError' and not prior.get('test_started') and not prior.get('run_signal_at_utc')
        assert retry_allowed(prior,hosts)
        runner.protocol.cleanup()
        receipt=json.loads((assets/'two-hour-campaign-once.json').read_text())
        assert receipt['previous_run']==prior['run_id']
        utc_deadline=datetime.fromisoformat(receipt['deadline_utc'])
        remaining=(utc_deadline-datetime.now(timezone.utc)).total_seconds()
        assert 0<remaining<=TOTAL_SECONDS,'Campaign deadline already reached or invalid'
        deadline=time.monotonic()+remaining
        with (root/'two-hour-campaign-started-once.json').open('x') as stream:
            json.dump(receipt,stream)
        history=assets/'state-history';history.mkdir(exist_ok=True)
        (history/(prior['run_id']+'-before-campaign.json')).write_bytes(path.read_bytes())
        state.setdefault('resource_conflict_history',[]).append(prior)
        state.update(campaign_started_at_utc=receipt['started_at_utc'],campaign_deadline_utc=receipt['deadline_utc'],
                     campaign_total_seconds=TOTAL_SECONDS,campaign_attempts=[],pass_=False)

        # Retain the established run/cleanup path, changing only the wait budget.
        source=inspect.getsource(runner.run_case)
        before="remaining = 300 - state['resource_wait_used_seconds']"
        assert source.count(before)==1
        source=source.replace(before,'remaining = min(1800, max(0, campaign_time_left()))')
        runner.campaign_time_left=lambda:deadline-time.monotonic()
        exec(compile(source,'<bounded_campaign_run_case>','exec'),runner.__dict__)
        original_line=runner.protocol.line
        def line(proc, timeout):
            left=deadline-time.monotonic()
            if left<=0:raise TimeoutError('Two-hour campaign deadline reached')
            return original_line(proc,min(timeout,left))
        runner.protocol.line=line
        original_send=runner.protocol.send
        def send(proc,message):
            if message in ('RUN','TRY') and time.monotonic()>=deadline:
                raise TimeoutError('Two-hour campaign deadline reached before resource grant')
            return original_send(proc,message)
        runner.protocol.send=send
        def wait_lease(proc):
            left=deadline-time.monotonic()
            if left<=0:raise TimeoutError('Two-hour campaign deadline reached')
            try:proc.wait(timeout=min(675,left))
            except subprocess.TimeoutExpired:
                if time.monotonic()>=deadline:raise TimeoutError('Two-hour campaign deadline reached')
                raise
            stdout,stderr=proc.communicate(timeout=10)
            return dict(exit_code=proc.returncode,stdout_tail=stdout[-200:],stderr_tail=stderr[-500:])
        runner.protocol.wait_lease=wait_lease
        def save():
            state['observed_at_utc']=datetime.now(timezone.utc).isoformat()
            tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(state,indent=2));tmp.replace(path)
            active=state.get('active_case',{})
            if active.get('stage') in ('complete','failed_or_incomplete'):
                (history/(active['run_id']+'-campaign-state.json')).write_text(json.dumps(state,indent=2))
        drive(state,runner.run_case,save,time.monotonic,deadline,time.sleep,hosts)
        result={key:state.get(key) for key in ['stage','pass_','commits','world','completed_bs',
            'campaign_started_at_utc','campaign_deadline_utc','campaign_total_seconds','campaign_attempts']}
        result['cases']=[runner.compact(case) for case in state['cases']]
        result['active_case']=state.get('active_case')
        result['campaign_attempt_count']=len(state['campaign_attempts'])
        result['campaign_attempts']=state['campaign_attempts'][-8:]
        payload=json.dumps(result);assert len(payload.encode())<60000
        print(payload)
        return 0 if state['pass_'] else 1


if __name__=='__main__':
    raise SystemExit(main())
