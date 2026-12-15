"""Continue only a clean pre-kernel resource abort, retaining its waiting budget."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path

import campaign_server as original
import global_occupancy
import run_server as runner
from constants import COMMITS, CONTAINERS

ROOT = Path(__file__).resolve().parent.parent

OWNERS = r'''import json,pathlib,shlex
root=pathlib.Path(ROOT_VALUE);run=RUN_VALUE;node=NODE_VALUE
folder=root/'results'/run
path=folder/('host-node'+str(node)+'-ownership-monitor.json')
rows=json.loads(path.read_text());assert rows,'Missing saved ownership observations'
last=rows[-1];unknown=last.get('unknown_pids',[])
assert unknown and not last.get('mapping_error'),'Mapping uncertainty needs diagnosis; do not treat it as foreign occupation'
sources=[];export=[]
for pid in unknown[:16]:
 try:
  proc=pathlib.Path('/proc')/str(pid);status=(proc/'status').read_text();parent=int(next(line.split()[1] for line in status.splitlines() if line.startswith('PPid:')))
  command=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  parent_command=(pathlib.Path('/proc')/str(parent)/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace') if parent else ''
  sources.append(dict(pid=pid,parent_pid=parent,command=command,parent_command=parent_command))
  args=shlex.split(command);export.append(dict(pid=pid,parent_pid=parent,program=pathlib.Path(args[0]).name if args else '',script=next((pathlib.Path(a).name for a in args if a.endswith('.py')),None)))
 except (OSError,ValueError,StopIteration):export.append(dict(pid=pid,process_exited_or_unreadable=True))
target=folder/('host-node'+str(node)+'-conflict-source.json')
target.write_text(json.dumps(dict(observed_at_utc=last['observed_at_utc'],saved_observation=last,processes=sources),indent=2))
print(json.dumps(dict(node=node,observed_at_utc=last['observed_at_utc'],counts=last['counts'],own_count=len(last.get('own_pids',[])),unknown_count=len(unknown),mapping_error=last.get('mapping_error'),evidence=str(target),processes=export)))
'''


def eligible(active):
    kind=active.get('classification') or {}
    cleanup=active.get('cleanup',[])
    return (kind.get('kind')=='resource_conflict' and kind.get('retry') is True
        and not kind.get('kernel_launch_requested') and kind.get('completed_kernel_rank_count')==0
        and not kind.get('errors') and not active.get('cleanup_error') and len(cleanup)==8
        and all(not n['active_task_processes'] for n in cleanup))


def main():
    with open('/tmp/podc-m128-environment-smoke-948612e9.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        ready=json.loads((ROOT/'offline-state.json').read_text())
        state=json.loads((ROOT/'benchmark-state.json').read_text())
        assert ready['pass_'] and ready['commits']==state['commits']==COMMITS
        assert state['stage']=='stopped_case_failure' and eligible(state['active_case'])
        assert state['cases']==[] and state['completed_bs']==[], 'This recovery is scoped to the first pre-kernel abort'
        assert 0<=state['resource_wait_used_seconds']<300, 'Original resource wait budget is exhausted'
        for n,h in ready['runtime_hashes'].items():assert hashlib.sha256((ROOT/'runtime'/n).read_bytes()).hexdigest()==h,n
        groups=ready['prepared_groups'];hosts=state['selected_hosts'];prior=state['active_case'];carried=state['resource_wait_used_seconds']
        runner.controller.HOSTS=hosts
        clean=runner.protocol.cleanup();assert len(clean)==8 and all(not n['active_task_processes'] for n in clean)
        def evidence(item):
            node,host=item
            code=OWNERS.replace('ROOT_VALUE',repr(str(ROOT/'runtime'))).replace('RUN_VALUE',repr(prior['run_id'])).replace('NODE_VALUE',str(node))
            return dict(host=host,**runner.controller.ssh(host,code,25))
        with ThreadPoolExecutor(max_workers=8) as pool:owners=list(pool.map(evidence,enumerate(hosts)))
        with (ROOT/'resource-retry-once.json').open('x') as f:
            json.dump(dict(prior_run=prior['run_id'],waiting_seconds_carried=carried,observed_at_utc=datetime.now(timezone.utc).isoformat()),f)
        history=ROOT/'state-history';history.mkdir(exist_ok=True)
        (history/(prior['run_id']+'-resource-abort.json')).write_text(json.dumps(state,indent=2))
        state.update(stage='ready',pass_=False,resource_attempts=[prior],initial_resource_conflict_evidence=owners)
        def save():
            state['observed_at_utc']=datetime.now(timezone.utc).isoformat()
            temp=ROOT/'benchmark-state.tmp';temp.write_text(json.dumps(state,indent=2));temp.replace(ROOT/'benchmark-state.json')
        prepared=list(dict.fromkeys(h for group in groups.values() for h in group))
        runner.controller.occupancy=lambda:global_occupancy.inspect_devices(runner.controller.HOSTS)
        acquire=runner.protocol.acquire
        def revised_acquire(clients,active,callback):
            occupancy=runner.controller.occupancy
            def inspect():
                snapshot=occupancy();pair,proposal,available=original.choose(groups,snapshot)
                if not snapshot['safe_to_use'] and available and proposal!=runner.controller.HOSTS:
                    active['placement_change_requested']=dict(groups=pair,hosts=proposal);callback()
                    raise original.ResourcePlacementChanged('Alternative prepared 64P placement is idle before RUN')
                return snapshot
            runner.controller.occupancy=inspect
            try:return acquire(clients,active,callback)
            finally:runner.controller.occupancy=occupancy
        runner.protocol.acquire=revised_acquire
        stopped=False;save()
        for bs in (256,512,1024):
            state.update(active_bs=bs,resource_wait_used_seconds=carried if bs==256 else 0)
            for branch,mode in [('faststart','baseline'),('m128','baseline'),('faststart','profile')]:
                while True:
                    runner.controller.HOSTS=prepared;snapshot=runner.controller.occupancy()
                    pair,hosts,_=original.choose(groups,snapshot);runner.controller.HOSTS=hosts
                    state.update(selected_groups=pair,selected_hosts=hosts);save()
                    passed=runner.run_case(state,branch,bs,mode,save);active=state['active_case']
                    if passed:
                        polls=json.loads((ROOT/'runtime'/(active['run_id']+'-resource-polls.json')).read_text())
                        assert polls and all(p['summary']['devices']==128 for p in polls)
                        state['cases'][-1].update(selected_groups=pair,selected_hosts=hosts,every_resource_poll_devices=128,resource_poll_count=len(polls));save();break
                    clean=active.get('cleanup',[])
                    moved=(active.get('error_type')=='ResourcePlacementChanged' and not active.get('test_started') and not active.get('run_signal_at_utc')
                        and not active.get('cleanup_error') and len(clean)==8 and all(not n['active_task_processes'] for n in clean))
                    if (moved or eligible(active)) and state['resource_wait_used_seconds']<300:
                        state['resource_attempts'].append(active);save();continue
                    stopped=True;break
                if stopped:break
            if stopped:break
            state['completed_bs'].append(bs);state['comparisons']=[runner.comparison(state['cases'],b) for b in state['completed_bs']]
            state.update(stage='group_complete',pass_=True);save()
        state.update(stage='stopped_case_failure' if stopped else 'benchmark_complete',pass_=not stopped);save()
        result={k:state[k] for k in ['stage','pass_','commits','world','completed_bs','comparisons','active_case','resource_wait_used_seconds','occupancy_scope_devices','initial_resource_conflict_evidence']}
        result['resource_attempt_count']=len(state['resource_attempts'])
        result['cases']=[runner.compact(c)|{k:c[k] for k in ['selected_groups','selected_hosts','every_resource_poll_devices','resource_poll_count']} for c in state['cases']]
        for case in result['cases']:
            for key in ['native_reference_details','family_summary']:case.pop(key,None)
        payload=json.dumps(result);assert len(payload.encode())<60000
        print(payload)
        return 0 if state['pass_'] else 1


if __name__=='__main__':raise SystemExit(main())
