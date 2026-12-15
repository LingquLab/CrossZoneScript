"""Runs on the jump host with scripts and cfg injected by monitor.py."""
from concurrent.futures import ThreadPoolExecutor, wait
import io
import json
from pathlib import Path
import shlex
import subprocess
import time
import traceback

hosts=[n['host'] for n in inventory['environments']]
targets=parse_config_data(inventory)
cfg['master']=hosts[0]
cache=Path('/tmp/dispatch-3a04090e')
cache.mkdir(exist_ok=True,mode=0o700)
work=cache/cfg['run']
work.mkdir()
lock=cache/'fused-idle5.lock'
result=dict(run=cfg['run'],revision=cfg['sha'],root=cfg['root'],started=False,polls=0,state='CHECK',
            stable_idle_seconds=cfg['idle_seconds'],skipped_gaps=0,longest_skipped_s=0)
def checkpoint():
    (work/'status.json').write_text(json.dumps(result))

def remote(i,mode):
    try:
        host=mode=='occupancy'
        name=mode if mode in ('occupancy','harvest') else 'worker'
        launch_cfg=dict(cfg,node=i,mode=mode)
        if mode=='stop':
            launch_cfg['stop_reason']=result['state']
        if mode=='paused':
            launch_cfg['run']='dispatch-3a04090e-r02'
        inp='cfg='+repr(launch_cfg)+'\n'+scripts[name]
        shell='source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1 && exec /usr/local/python3.12.13/bin/python3 -B -'
        command='python3 -' if host else shlex.join(['docker','exec','-i','deepep_test','bash','-lc',shell])
        proc=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=7','root@'+hosts[i],command],
                            input=inp,text=True,capture_output=True,timeout=1500 if mode=='launch' else 35)
        (work/(mode+str(i)+'.log')).write_text(proc.stdout+'\n'+proc.stderr)
        if proc.returncode:
            return dict(error='remote',exit=proc.returncode)
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception as exc:
        return dict(error=type(exc).__name__)

def all_nodes(mode):
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(lambda i:remote(i,mode),range(8)))

def poll():
    p=check_targets(targets,8)
    result.update(polls=result['polls']+1,checked_at=p['checked_at'],occupancy=p['summary'])
    with (work/'occupancy.jsonl').open('a') as f:
        print(json.dumps(p),file=f)
    checkpoint()
    return p['safe_to_use'] and p['summary']['idle']==64

def clear_launchers():
    counts=[x.get('count') for x in all_nodes('contenders')]
    result['other_launch_nodes']=sum(x!=0 for x in counts)
    if any(x!=0 for x in counts):
        result['launch_holds']=result.get('launch_holds',0)+1
        return False
    return True

def gate(jobs):
    since=None
    end=time.monotonic()+900
    while time.monotonic()<end:
        if any(job.done() for job in jobs):
            return False
        if poll() and clear_launchers():
            if since is None:
                since=time.monotonic()
            if time.monotonic()-since>=cfg['idle_seconds']:
                if poll() and clear_launchers() and all(x==['idle']*8 for x in all_nodes('occupancy')):
                    return True
                since=None
        else:
            if since is not None:
                result['skipped_gaps']+=1
                result['longest_skipped_s']=max(result['longest_skipped_s'],round(time.monotonic()-since,1))
            since=None
        time.sleep(1)
    return False

def run():
    with lock.open('x') as f:
        f.write(cfg['run'])
    pre=all_nodes('check')
    if not all(row.get('valid') for row in pre):
        result.update(state='PREFLIGHT_FAILED',checks=pre)
        lock.unlink()
        return
    result.update(state='CPU_PRELOAD')
    checkpoint()
    start=None
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs=[pool.submit(remote,i,'launch') for i in range(8)]
        try:
            until=time.monotonic()+100
            while time.monotonic()<until and not any(j.done() for j in jobs):
                time.sleep(3)
                result['cpu_ready']=[row.get('ready') for row in all_nodes('ready')]
                checkpoint()
                if result['cpu_ready']==[8]*8:
                    break
            if result.get('cpu_ready')!=[8]*8:
                result.update(state='PRELOAD_FAILED')
            else:
                result.update(state='WAITING')
                if gate(jobs):
                    result.update(state='RUNNING',started=True)
                    start=time.monotonic()
                    checkpoint()
                    if not all(row.get('ready')==8 for row in all_nodes('go')):
                        result.update(state='RELEASE_FAILED')
                else:
                    result.update(state='PRELOAD_FAILED' if any(j.done() for j in jobs) else 'WAITING_IDLE_WINDOW_ENDED')
            while result['state']=='RUNNING':
                done,pending=wait(jobs,timeout=5)
                if any(job.result().get('rc')!=0 for job in done):
                    result['state']='WORKER_FAILED'
                    result['first_completed']=[dict(node=i,**job.result()) for i,job in enumerate(jobs) if job in done]
                    break
                if not pending:
                    result['state']='FINISHED'
                    break
                states=all_nodes('occupancy')
                result['last_device_states']=states
                checkpoint()
                if any(not isinstance(row,list) or len(row)!=8 or
                       set(row)-{'idle','owned'} for row in states):
                    result.update(state='INTERFERENCE',devices=states)
                    break
                if time.monotonic()-start>395:
                    result['state']='TIMEOUT'
                    break
        finally:
            stopped=all_nodes('stop')
            result['owned_remaining']=[row.get('remaining') for row in stopped]
            checkpoint()
        result['workers']=[job.result() for job in jobs]
    result['npu_seconds']=round(time.monotonic()-start,2) if start is not None else 0
    if result['owned_remaining']!=[0]*8:
        result['state']='CLEANUP_UNCONFIRMED'
        return
    lock.unlink()
    if result['state']=='INTERFERENCE':
        time.sleep(3)
        after=check_targets(targets,8)
        result.update(after_cleanup=after['summary'],after_time=after['checked_at'])
        result.pop('last_device_states',None)
        result['device_counts']={k:sum(x.count(k) for x in result['devices'] if isinstance(x,list))
                                 for k in ('external','owned','unknown','idle')}
        del result['devices']
    if result['state']!='FINISHED' or not all(x.get('remaining')==0 for x in result['workers']):
        return
    start=time.monotonic()
    data=all_nodes('harvest')
    if not all(x.get('valid') for x in data):
        result.update(state='HARVEST_FAILED',detail=data)
        return
    result.update(state='PASS',collection_seconds=round(time.monotonic()-start,2) if start is not None else 0,traces=data)

try:
    run()
except Exception as exc:
    result.update(state='EXCEPTION',failure=type(exc).__name__,line=traceback.extract_tb(exc.__traceback__)[-1].lineno)
checkpoint()
print(json.dumps(result,separators=(',',':')))
