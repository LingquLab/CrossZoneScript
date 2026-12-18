"""Jump-host batch controller. Constants and existing supervised engine are injected by run.py."""
import concurrent.futures
import importlib.util
import json
import pathlib
import shlex
import statistics
import subprocess
import sys
import time

exec(PLAN_SOURCE)
HOSTS = ['7.248.102.' + str(57 + i) for i in range(8)]
cache = pathlib.Path('/tmp/small-bs-clean-e5b6781b-run')
cache.mkdir(exist_ok=True)
checkpoint = cache / (RUN_ID + '.json')
controller = cache / (RUN_ID + '-controller.json')
checker = cache / 'check_npu_status.py'
checker.write_text(NPU_SOURCE)
inventory = {'version': 1, 'defaults': {'user': 'root', 'port': 22, 'devices': list(range(8)),
             'connect_timeout_seconds': 5, 'probe_timeout_seconds': 12},
             'environments': [{'name': f'pod-{i}', 'host': host} for i, host in enumerate(HOSTS)]}
inv = cache / 'env_list.json'
inv.write_text(json.dumps(inventory))
spec = importlib.util.spec_from_file_location('slice_npu_status', checker)
npu = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = npu
spec.loader.exec_module(npu)
targets = npu.load_config(str(inv))


def occupancy():
    return npu.check_targets(targets, max_workers=8)


def remote(node, code, timeout=45, container=False):
    command = shlex.join(['docker', 'exec', '-i', 'deepep_test', '/usr/local/python3.12.13/bin/python3', '-B', '-']) if container else 'python3 -'
    result = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                             'root@' + HOSTS[node], command], input=code, text=True,
                            capture_output=True, timeout=timeout)
    assert result.returncode == 0, 'REMOTE_QUERY_FAILED_NODE_' + str(node)
    return json.loads(result.stdout.strip().splitlines()[-1])


report = dict(run_id=RUN_ID, revision=REV, started_npu=False, results=[], traces=[],
              completed_sessions=[], workers=[], state='WAITING_IDLE', idle_wait_budget_seconds=WAIT_BUDGET,
              stable_idle_seconds=5, monitor_policy='record_only_after_launch')


def save(state):
    report['state'] = state
    checkpoint.write_text(json.dumps(report))
    controller.write_text(json.dumps({'run_id': RUN_ID, 'state': state, 'updated_at_epoch': time.time()}))


save('WAITING_IDLE')
start = time.monotonic()
deadline = start + WAIT_BUDGET
idle_since = None
snapshot = {}
polls = 0
while time.monotonic() < deadline:
    tick = time.monotonic()
    snapshot = occupancy()
    polls += 1
    if snapshot.get('safe_to_use'):
        if idle_since is None:
            idle_since = time.monotonic()
        if time.monotonic() - idle_since >= 5:
            break
    else:
        idle_since = None
    time.sleep(min(max(0, 5-(time.monotonic()-tick)), max(0, deadline-time.monotonic())))
report.update(idle_polls=polls, idle_wait_seconds=round(time.monotonic()-start, 2),
              occupancy_checked_at=snapshot.get('checked_at'))
if idle_since is None or time.monotonic()-idle_since < 5:
    save('WAITING_IDLE_WINDOW_ENDED')
elif not occupancy().get('safe_to_use'):
    save('FRESH_GATE_NOT_IDLE')
else:
    report.update(started_npu=True,job=JOB,execution_mode='one_config_same_capacity_scan')
    window_start=time.monotonic()
    label=JOB['id']+'_a'+str(ATTEMPT)
    save('ACQUIRING_LOCKS')

    lock_rows=[];states=[];lock_state=None

    import select
    holders={}
    def receive(proc,seconds):
     ready,_,_=select.select([proc.stdout],[],[],seconds)
     if not ready:raise TimeoutError('LOCK_PROTOCOL_TIMEOUT')
     line=proc.stdout.readline()
     if not line:raise RuntimeError('LOCK_PROTOCOL_CLOSED')
     return json.loads(line)
    try:
     def acquire(node):
      root='/dev/shm/small-bs-clean-e5b6781b-node'+str(node)
      cfg=dict(node=node,root=root,source=root+'/'+JOB['kind']+'-'+JOB['revision'][:7]+'/src',data='/dev/shm/'+RUN_ID+'-node'+str(node),label=label,revision=JOB['revision'],run_id=RUN_ID,kind=JOB['kind'],bs=JOB['sizes'][0],sizes=JOB['sizes'],capacity=JOB['capacity'],variants=JOB['variants'],experiment_env={},port=PORT_BASE+ATTEMPT,timeout=480,capture_timer1=False)
      script='CFG='+repr(cfg)+'\nSUPERVISOR='+repr(SUPERVISOR)+'\nHOST='+repr(HOST)+'\n'+LOCK_HOLDER
      proc=subprocess.Popen(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+HOSTS[node],shlex.join(['python3','-u','-c',script])],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,bufsize=1)
      holders[node]=proc
      return receive(proc,15)
     with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
      futures={pool.submit(acquire,n):n for n in range(8)}
      for future in concurrent.futures.as_completed(futures):
       node=futures[future]
       try:lock_rows.append(future.result())
       except Exception as error:lock_rows.append(dict(node=node,lock_ready=False,reason=type(error).__name__))
     if len(lock_rows)!=8 or not all(n['lock_ready'] for n in lock_rows):
      lock_state='LOCK_NOT_ACQUIRED'
     elif not occupancy().get('safe_to_use'):
      lock_state='FRESH_GATE_NOT_IDLE'
     else:
      lock_state='LAUNCHED'
      report['started_npu']=True;report['lock_acquisition']=sorted(lock_rows,key=lambda n:n['node']);save('NPU_RUNNING_'+JOB['id'])
      for proc in holders.values():proc.stdin.write('RUN\n');proc.stdin.flush()
      def finish(node):
       try:return receive(holders[node],525)
       except Exception as error:return dict(node=node,error_type=type(error).__name__,owned_remaining=None)
      with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:states=list(pool.map(finish,range(8)))
    finally:
     for proc in holders.values():
      try:proc.stdin.write('RELEASE\n');proc.stdin.flush();proc.stdin.close()
      except (BrokenPipeError,OSError,ValueError):pass
     for proc in holders.values():
      try:proc.wait(timeout=12)
      except subprocess.TimeoutExpired:proc.terminate();proc.wait(timeout=8)
    report['workers']=[dict(label=label,nodes=states)]
    if lock_state!='LAUNCHED':
        report['lock_acquisition']=lock_rows;save(lock_state)
    elif not all(n.get('owned_remaining')==0 for n in states):
        save('CLEANUP_UNCONFIRMED')
    else:
        def collect(node):
            code='RUN='+repr(RUN_ID)+'\nLABEL='+repr(label)+'\nNODE='+str(node)+'\n'+COLLECT
            return remote(node,code,timeout=40,container=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:collected=list(pool.map(collect,range(8)))
        records=sum([r['records'] for r in collected],[])
        report['progress']=[{k:v for k,v in node.items() if k!='records'} for node in collected]
        contaminated=any(n.get('interference') or n.get('interference_events') for n in states)
        if sorted(r['rank'] for r in records)==list(range(64)):
            assert all(r['revision']==JOB['revision'] and r['sizes']==JOB['sizes'] and r['capacity']==JOB['capacity'] and r['moe_roots']==1 for r in records)
            for variant in JOB['variants']:
                for bs in JOB['sizes']:
                    name=variant['group']
                    if all(any(c['group']==name and c['bs']==bs for c in r['cases']) for r in records):
                        row=aggregate(records,name,bs)
                        row.update(revision=JOB['revision'],env=variant['env'],interference_detected=contaminated,
                                   execution_mode='one_config_same_capacity_scan',capacity=JOB['capacity'],
                                   clock_align_lead_us=max(next(c for c in r['cases'] if c['group']==name and c['bs']==bs)['clock_align_lead_us'] for r in records),
                                   aligned_warmups=True,source_run_id=RUN_ID)
                        report['results'].append(row)
            report['all_ranks_complete']=all(r['complete'] for r in records)
            report['timing_retry_count']=sum(len(r.get('timing_retries',[])) for r in records)
        passed=all(n.get('rc')==0 for n in states) and report.get('all_ranks_complete',False) and len(report['results'])==len(JOB['variants'])*len(JOB['sizes'])
        save('JOB_COMPLETE' if passed else 'JOB_FAILED')
    report['npu_window_seconds']=round(time.monotonic()-window_start,2)
    save(report['state'])
    time.sleep(60)
print(json.dumps(report,separators=(',',':')))
