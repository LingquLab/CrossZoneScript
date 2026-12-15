"""Schedule complete pairs of prepared 32P groups within the original deadline."""
from datetime import datetime,timezone
import fcntl
import hashlib
import inspect
import itertools
import json
from pathlib import Path
import subprocess
import time

EMERGENCY_CLEANUP=r'''import json,os,pathlib,signal,time
root=pathlib.Path(RUNTIME_ROOT);run=RUN_ID
def own(pid):
 try:
  proc=pathlib.Path('/proc')/str(pid);args=(proc/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if run not in args or not any(str(root/name) in args for name in ['worker.py','launch.py','lease.py']):return None
  text=(proc/'stat').read_text();tail=text[text.rfind(')')+2:].split()
  return dict(pid=pid,start_ticks=int(tail[19]))
 except (OSError,ValueError):return None
items=[item for p in pathlib.Path('/proc').iterdir() if p.name.isdecimal() and (item:=own(int(p.name)))]
def send(item,sig):
 if own(item['pid'])!=item:return
 try:
  fd=os.pidfd_open(item['pid'])
  try:
   if own(item['pid'])==item:signal.pidfd_send_signal(fd,sig)
  finally:os.close(fd)
 except ProcessLookupError:pass
for item in items:send(item,signal.SIGTERM)
end=time.monotonic()+5
while time.monotonic()<end and any(own(i['pid'])==i for i in items):time.sleep(.25)
for item in items:send(item,signal.SIGKILL)
end=time.monotonic()+5
while time.monotonic()<end and any(own(i['pid'])==i for i in items):time.sleep(.25)
remaining=[item for p in pathlib.Path('/proc').iterdir() if p.name.isdecimal() and (item:=own(int(p.name)))]
print(json.dumps(dict(matched_count=len(items),active_task_processes=[i['pid'] for i in remaining])))
'''


def choose_pair(groups,status,attempt):
    pairs=[pair for pair in itertools.combinations(groups,2) if len({h for g in pair for h in groups[g]})==8]
    assert pairs and all(len(hosts)==4 for hosts in groups.values())
    available=[pair for pair in pairs if all(status.get(host,False) for g in pair for host in groups[g])]
    available.sort(key=lambda pair:len({g.split('32',1)[0] for g in pair}))
    if available:
        width=len({g.split('32',1)[0] for g in available[0]})
        available=[pair for pair in available if len({g.split('32',1)[0] for g in pair})==width]
    candidates=available or pairs
    pair=candidates[attempt%len(candidates)]
    hosts=[host for g in pair for host in groups[g]]
    assert len(hosts)==8 and len(set(hosts))==8
    return list(pair),hosts


def retry_allowed(active,hosts):
    cleanup=active.get('cleanup',[])
    if active.get('cleanup_error') or len(cleanup)!=8 or {r['host'] for r in cleanup}!=set(hosts) or any(r['active_task_processes'] for r in cleanup):return False
    if active.get('error_type')=='TimeoutError' and not active.get('test_started') and not active.get('run_signal_at_utc'):return True
    if active.get('error_type')=='ResourcePlacementChanged' and not active.get('test_started') and not active.get('run_signal_at_utc'):return True
    result=active.get('classification',{})
    return result.get('kind')=='resource_conflict' and result.get('retry') is True and not result.get('errors')


def main():
    import run_server as runner
    from constants import COMMITS,CONTAINERS,GROUPS,HOSTS
    root=Path(__file__).parent;assets=root.parent
    with open('/tmp/podc-m128-environment-smoke-948612e9.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        ready=json.loads((assets/'offline-state.json').read_text())
        assert ready['pass_'] and ready['commits']==COMMITS and ready['world']==64
        for name,digest in ready['runtime_hashes'].items():assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest,name
        groups=ready['prepared_groups']
        assert len(groups)>=2 and all(hosts==GROUPS[g] for g,hosts in groups.items())
        deadline_utc=datetime.fromisoformat(ready['deadline_utc'])
        remaining=(deadline_utc-datetime.now(timezone.utc)).total_seconds()
        assert 0<remaining<=7200,'Original campaign deadline reached; no new budget'
        deadline=time.monotonic()+remaining
        with (assets/'mixed-campaign-once.json').open('x') as stream:
            json.dump(dict(deadline_utc=deadline_utc.isoformat(),started_at_utc=datetime.now(timezone.utc).isoformat()),stream)
        path=assets/'benchmark-state.json';assert not path.exists(),'Inspect previous mixed campaign before replay'
        history=assets/'state-history';history.mkdir(exist_ok=True)
        state=dict(stage='ready',pass_=False,commits=COMMITS,world=64,batch_sizes=[32,64,128],cases=[],completed_bs=[],
            prepared_groups=groups,campaign_deadline_utc=deadline_utc.isoformat(),resource_wait_timeout_seconds=1800,
            resource_poll_interval_seconds=10,source_modified=False,runtime_jit_compilation=False,campaign_attempts=[])
        seed_path=assets/'continuation-seed.json'
        if seed_path.is_file():
            seed=json.loads(seed_path.read_text())
            assert seed['commits']==COMMITS and seed['world']==64 and seed['campaign_deadline_utc']==deadline_utc.isoformat()
            completed=seed.get('completed_bs',[])
            cases=[c for c in seed.get('cases',[]) if c['bs'] in completed]
            assert all(c['commit']==COMMITS['m128'] and c['validated_rank_count']==64 for c in cases)
            assert {c['bs'] for c in cases}==set(completed)
            state.update(cases=cases,completed_bs=completed,continued_from=seed.get('continued_from'))
        def save():
            state['observed_at_utc']=datetime.now(timezone.utc).isoformat()
            temp=path.with_suffix('.tmp');temp.write_text(json.dumps(state,indent=2));temp.replace(path)
            active=state.get('active_case',{})
            if active.get('stage') in ('complete','failed_or_incomplete'):
                (history/(active['run_id']+'-state.json')).write_text(json.dumps(state,indent=2))

        code=inspect.getsource(runner.run_case)
        before="remaining = 300 - state['resource_wait_used_seconds']"
        assert code.count(before)==1
        code=code.replace(before,'remaining = min(1800,max(0,campaign_time_left()))')
        runner.campaign_time_left=lambda:deadline-time.monotonic()
        exec(compile(code,'<mixed_campaign_case>','exec'),runner.__dict__)
        original_line=runner.protocol.line
        def line(proc,timeout):
            left=deadline-time.monotonic()
            if left<=0:raise TimeoutError('Original two-hour deadline reached')
            return original_line(proc,min(timeout,left))
        runner.protocol.line=line
        original_send=runner.protocol.send
        def send(proc,message):
            if message in ('RUN','TRY') and time.monotonic()>=deadline:raise TimeoutError('Original two-hour deadline reached')
            return original_send(proc,message)
        runner.protocol.send=send
        def wait_lease(proc):
            left=deadline-time.monotonic()
            if left<=0:raise TimeoutError('Original two-hour deadline reached')
            proc.wait(timeout=min(675,left));stdout,stderr=proc.communicate(timeout=10)
            return dict(exit_code=proc.returncode,stdout_tail=stdout[-200:],stderr_tail=stderr[-600:])
        runner.protocol.wait_lease=wait_lease

        if (root/'global_occupancy.py').is_file():
            import global_occupancy
            runner.controller.occupancy=lambda:global_occupancy.inspect_devices(runner.controller.HOSTS)
            state['occupancy_scope_devices']=128
            class ResourcePlacementChanged(RuntimeError):pass
            runner.protocol.ResourcePlacementChanged=ResourcePlacementChanged
            def alternate(snapshot):
                status={n['host']:n['all_idle'] for n in snapshot['environments']}
                pair,hosts=choose_pair(groups,status,0)
                return dict(groups=pair,hosts=hosts) if all(status.get(h,False) for h in hosts) else None
            runner.protocol.alternate=alternate
            acquire=inspect.getsource(runner.protocol.acquire)
            before="        if snapshot['safe_to_use']:"
            assert acquire.count(before)==1
            acquire=acquire.replace(before,"""        proposal=alternate(snapshot)
        if not snapshot['safe_to_use'] and proposal and proposal['hosts']!=controller.HOSTS:
            state['placement_change_requested']=proposal
            save()
            raise ResourcePlacementChanged('Another complete prepared 64P placement became idle before RUN')
"""+before)
            exec(compile(acquire,'<global128_acquire>','exec'),runner.protocol.__dict__)

        prepared=list(dict.fromkeys(h for group in groups.values() for h in group))
        runner.controller.HOSTS=prepared
        runner.protocol.cleanup()
        save()
        attempt=0;stopped=False
        for bs in [32,64,128]:
            if bs in state['completed_bs']:continue
            while time.monotonic()<deadline:
                # This is only placement selection. Real locks/grant happen after CPU readiness.
                runner.controller.HOSTS=prepared
                snap=runner.controller.occupancy()
                status={row['host']:row['all_idle'] for row in snap['environments']}
                pair,hosts=choose_pair(groups,status,attempt);attempt+=1
                if time.monotonic()>=deadline:break
                runner.controller.HOSTS=hosts
                state.update(active_bs=bs,selected_groups=pair,selected_hosts=hosts,resource_wait_used_seconds=0)
                save()
                succeeded=runner.run_case(state,'m128',bs,'baseline',save)
                active=state['active_case']
                if active.get('cleanup_error'):
                    original_error=active['cleanup_error']
                    recovery=EMERGENCY_CLEANUP.replace('RUNTIME_ROOT',repr(str(root))).replace('RUN_ID',repr(active['run_id']))
                    from concurrent.futures import ThreadPoolExecutor
                    with ThreadPoolExecutor(max_workers=8) as pool:
                        cleaned=list(pool.map(lambda host:dict(host=host,**runner.controller.ssh(host,recovery,30)),hosts))
                    active['cleanup_recovery']=dict(original_error=original_error,nodes=cleaned)
                    if all(not n['active_task_processes'] for n in cleaned):
                        active['cleanup']=cleaned;active.pop('cleanup_error',None)
                        succeeded=bool(active.get('pass_') and any(c['run_id']==active['run_id'] for c in state['cases']))
                    save()
                if succeeded:
                    state['cases'][-1].update(selected_groups=pair,selected_hosts=hosts,containers={h:CONTAINERS[h] for h in hosts})
                    state['completed_bs'].append(bs);save();break
                allowed=retry_allowed(active,hosts)
                active.update(selected_groups=pair,selected_hosts=hosts)
                state['campaign_attempts'].append(dict(run_id=active['run_id'],bs=bs,selected_groups=pair,
                    retryable=allowed,error_type=active.get('error_type'),classification=active.get('classification')))
                save()
                if time.monotonic()>=deadline:break
                if not allowed:
                    state.update(stage='stopped_non_resource_failure',pass_=False);stopped=True;save();break
                delay=0 if active.get('error_type')=='ResourcePlacementChanged' else 10
                state['stage']='retry_delay';save();time.sleep(min(delay,max(0,deadline-time.monotonic())))
            if stopped or bs not in state['completed_bs']:break
        if len(state['completed_bs'])==3:state.update(stage='benchmark_complete',pass_=True)
        elif not stopped:state.update(stage='campaign_deadline_reached',pass_=False)
        save()
        result={k:state.get(k) for k in ['stage','pass_','commits','world','completed_bs','campaign_deadline_utc','selected_groups','selected_hosts']}
        result['cases']=state['cases'];result['active_case']=state.get('active_case')
        result['attempt_count']=len(state['campaign_attempts']);result['campaign_attempts']=state['campaign_attempts'][-5:]
        payload=json.dumps(result);assert len(payload.encode())<60000
        print(payload)
        return 0 if state['pass_'] else 1


if __name__=='__main__':
    raise SystemExit(main())
