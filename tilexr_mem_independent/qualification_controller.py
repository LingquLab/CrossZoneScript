"""Perform one official AIV qualification with a fresh idle gate and ownership cleanup."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import subprocess
import time

config=__CONFIG__
root=Path(config['controller_root']);root.mkdir(exist_ok=False)

def call(index,action,master=False,timeout=45):
    node=config.get('coordinator',config['nodes'][index]) if master else config['nodes'][index]
    encoded=config['master64'] if master else config['helper64']
    wrapper='import base64;exec(base64.b64decode('+repr(encoded)+'))'
    command='python3 -c '+shlex.quote(wrapper)+' '+(action if master else str(index)+' '+action)
    p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),
       'root@'+node['host'],command],capture_output=True,text=True,timeout=timeout)
    (root/('%d-%s.stdout.log'%(index,action))).write_text(p.stdout)
    (root/('%d-%s.stderr.log'%(index,action))).write_text(p.stderr)
    try:r=json.loads(p.stdout)
    except ValueError:raise RuntimeError('No receipt for node %d %s: %s'%(index,action,p.stderr[-200:]))
    if p.returncode and not master:raise RuntimeError('Helper failed on node %d %s'%(index,action))
    return r

def pair(action):
    with ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(lambda i:call(i,action),[0,1]))

def save():
    temp=root/'status.tmp';temp.write_text(json.dumps(result));temp.replace(root/'status.json')

result=dict(run_id=config['run_id'],phase='CPU_MPI_PREFLIGHT',npu_started=False,mode='aiv_only',
 selected=[n['host'] for n in config['nodes']],containers=[n['container'] for n in config['nodes']],
 sdk=['/usr/local/Ascend/cann-9.3.0.P257']*2,devices=[list(range(8))]*2,idle_required_seconds=5)
started=False
try:
    smoke=call(0,'prepare',master=True,timeout=210);result['cpu_mpi_status']=smoke.get('status')
    assert smoke.get('status')=='PASS','MPI process launch failed before NPU admission'
    result['phase']='WAITING_IDLE';save()
    deadline=time.monotonic()+300;idle_since=None
    while time.monotonic()<deadline:
        snapshots=pair('snapshot');result['latest_devices']=snapshots
        if all(s['idle'] and s['known'] for s in snapshots):
            if idle_since is None:idle_since=time.monotonic()
            if time.monotonic()-idle_since>=5:
                snapshots=pair('snapshot');result['latest_devices']=snapshots
                if all(s['idle'] and s['known'] for s in snapshots):break
                idle_since=None
        else:idle_since=None
        save();time.sleep(1 if idle_since is not None else 5)
    else:
        result['phase']='WAITING_IDLE_WINDOW_ENDED';save();(root/'result.json').write_text(json.dumps(result))
        print(json.dumps(result));raise SystemExit(0)
    started=True;result.update(phase='RUNNING_OFFICIAL_AIV_TEST',npu_started=True);save()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(call,0,'run',True,260)
        while not future.done():
            snapshots=pair('snapshot')
            if any(not s['known'] or s['foreign'] for s in snapshots):
                result['performance_contended']=True;result['latest_interference']=snapshots
            save();time.sleep(3)
        baseline=future.result()
    result['baseline']=baseline
    result.update(phase='FINISHED',status=baseline.get('status','NOT_PASS'))
except Exception as exc:
    result.update(phase='QUALIFICATION_CONTROL_FAILED',status='NOT_PASS',error=str(exc)[:400])
finally:
    try:
        # The CPU MPI smoke uses the same ownership tags; clear its remaining proxy if setup failed.
        result['cleanup']=pair('cleanup')
        if 'coordinator' in config:
            result['coordinator_cleanup']=call(0,'cleanup',master=True,timeout=25)
            assert result['coordinator_cleanup']['owned_remaining']==0,'Coordinator cleanup remains incomplete'
        if len(result['cleanup'])!=2 or any(s['owned_remaining'] for s in result['cleanup']):
            result.update(phase='CLEANUP_FAILED',status='NOT_PASS')
    except Exception as exc:result.update(phase='CLEANUP_FAILED',status='NOT_PASS',error=str(exc)[:300])
    result['ended']=time.time();save();(root/'result.json').write_text(json.dumps(result,indent=2))
export={k:v for k,v in result.items() if k not in ('latest_devices','latest_interference','baseline')}
if 'baseline' in result:
    baseline=result['baseline']
    export['baseline']={k:v for k,v in baseline.items() if k!='ranks'}
    export['baseline']['ranks']=[dict(rank=r['rank'],exit=r['exit'],positive_count=len(r['positive']),
        positive=r['positive'][:2],errors=r['errors'][:3],checks=r['checks'][-2:]) for r in baseline.get('ranks',[])]
print(json.dumps(export))
