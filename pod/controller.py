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
lock=cache/'active-idle5.lock'
result=dict(run=cfg['run'],revision=cfg['sha'],root=cfg['root'],started=False,polls=0,state='CHECK',
            stable_idle_seconds=5)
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
                            input=inp,text=True,capture_output=True,timeout=430 if mode=='launch' else 35)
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

def gate():
    since=None
    end=time.monotonic()+900
    while time.monotonic()<end:
        if poll():
            if since is None:
                since=time.monotonic()
            if time.monotonic()-since>=5:
                if poll():
                    return True
                since=None
        else:
            since=None
        time.sleep(1)
    return False

def recover_cancelled_wait():
    previous='dispatch-3a04090e-r02'
    if not lock.exists() or lock.read_text()!=previous:
        return
    old=cache/previous/'status.json'
    saved=json.loads(old.read_text())
    assert saved['run']==previous and saved['root']==cfg['root'] and saved['revision']==cfg['sha']
    assert not saved['started'] and saved['state'] in ('WAITING','WAITING_IDLE_WINDOW_ENDED')
    assert time.time()-old.stat().st_mtime>90
    assert all(r.get('valid') for r in all_nodes('paused'))
    assert lock.read_text()==previous and json.loads(old.read_text())==saved
    lock.rename(work/'cancelled-r02.lock')
    result['retired_cancelled_wait']=True

def run():
    with lock.open('x') as f:
        f.write(cfg['run'])
    pre=all_nodes('check')
    if not all(row.get('valid') for row in pre):
        result.update(state='PREFLIGHT_FAILED',checks=pre)
        lock.unlink()
        return
    result.update(state='WAITING')
    if not gate():
        result.update(state='WAITING_IDLE_WINDOW_ENDED')
        lock.unlink()
        return
    result.update(state='RUNNING',started=True)
    checkpoint()
    start=time.monotonic()
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs=[pool.submit(remote,i,'launch') for i in range(8)]
        try:
            while True:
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
    result['npu_seconds']=round(time.monotonic()-start,2)
    if result['owned_remaining']!=[0]*8:
        result['state']='CLEANUP_UNCONFIRMED'
        return
    lock.unlink()
    if result['state']!='FINISHED' or not all(x.get('remaining')==0 for x in result['workers']):
        return
    start=time.monotonic()
    data=remote(0,'harvest')
    if 'relative_ns' not in data:
        result.update(state='HARVEST_FAILED',detail=data)
        return
    result.update(state='PASS',collection_seconds=round(time.monotonic()-start,2),**data)

try:
    run()
except Exception as exc:
    result.update(state='EXCEPTION',failure=type(exc).__name__,line=traceback.extract_tb(exc.__traceback__)[-1].lineno)
checkpoint()
print(json.dumps(result,separators=(',',':')))
