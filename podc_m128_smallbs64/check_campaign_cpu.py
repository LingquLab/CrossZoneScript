"""Exercise the real retry orchestration with deterministic fake time and cases."""
import ast
import copy
from pathlib import Path

import bounded_campaign_server as campaign
import run_bounded_campaign

HOSTS=[str(i) for i in range(8)]
CLEAN=[dict(host=h,active_task_processes=[]) for h in HOSTS]


def conflict(launched=False):
    return dict(run_id='conflict',cleanup=copy.deepcopy(CLEAN),test_started=True,
        classification=dict(kind='resource_conflict',retry=True,errors=[],kernel_launch_requested=launched))


def run(events,deadline=7200,completed=()):
    clock=[0];seen=[]
    state=dict(completed_bs=list(completed),campaign_attempts=[],cases=[],pass_=False)
    def one(state,branch,bs,mode,save):
        seen.append(bs);event=events.pop(0);clock[0]+=min(event.get('elapsed',1),max(0,deadline-clock[0]))
        if event.get('success'):
            state['cases'].append(dict(bs=bs));return True
        state['active_case']=event['active'];return False
    campaign.drive(state,one,lambda:None,lambda:clock[0],deadline,
                   lambda seconds:clock.__setitem__(0,clock[0]+seconds),HOSTS)
    return state,seen,clock[0]


def main():
    for launched in (False,True):assert campaign.retry_allowed(conflict(launched),HOSTS)
    for kind in ['kernel_correctness_failure','kernel_execution_failure_suspected','offline_cache_failure','failure_after_kernel_launch_unclassified']:
        item=conflict(True);item['classification']['kind']=kind
        assert not campaign.retry_allowed(item,HOSTS)
    item=conflict();item['cleanup'][0]['active_task_processes']=[123]
    assert not campaign.retry_allowed(item,HOSTS)
    item=conflict();item['classification']['errors']=[dict(error_type='RuntimeError')]
    assert not campaign.retry_allowed(item,HOSTS)
    timeout=dict(run_id='wait',error_type='TimeoutError',cleanup=CLEAN)
    assert campaign.retry_allowed(timeout,HOSTS)
    assert not campaign.retry_allowed({**timeout,'cleanup_error':'unknown'},HOSTS)
    state,seen,_=run([dict(active=conflict(True)),dict(success=True),dict(success=True),dict(success=True)])
    assert seen==[32,32,64,128] and state['stage']=='benchmark_complete'
    state,seen,_=run([dict(success=True),dict(success=True)],completed=[32])
    assert seen==[64,128] and state['completed_bs']==[32,64,128]
    fatal=conflict(True);fatal['classification']['kind']='kernel_execution_failure_suspected'
    state,seen,_=run([dict(active=fatal)])
    assert seen==[32] and state['stage']=='stopped_non_resource_failure'
    state,seen,elapsed=run([dict(active=timeout,elapsed=1800)]*4)
    assert state['stage']=='campaign_deadline_reached' and len(seen)==4 and elapsed==7200
    state,seen,_=run([dict(active=conflict(),elapsed=7200)])
    assert len(seen)==1 and state['stage']=='campaign_deadline_reached'
    ast.parse(run_bounded_campaign.source())
    runner=Path(__file__).with_name('run_server.py').read_text()
    assert runner.count("remaining = 300 - state['resource_wait_used_seconds']")==1
    assert campaign.WAIT_SECONDS==1800 and campaign.TOTAL_SECONDS==7200
    print('PASS: pre/post-launch conflict retry; timeout retry; fatal errors stop; completed BS skipped; fixed total deadline; generated syntax')


if __name__=='__main__':
    main()
