"""Gate, launch, bound and verify the standalone native MEM batch on the selected pair."""
from concurrent.futures import ThreadPoolExecutor
import base64
import json
from pathlib import Path
import shlex
import subprocess
import time

config=__CONFIG__
root=Path('/dev/shm')/('tilexr-native-controller-'+config['name']);root.mkdir(exist_ok=False)

def call(index,action):
    node=config['nodes'][index]
    wrapper='import base64;exec(base64.b64decode('+repr(config['helper64'])+'))'
    p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),
        'root@'+node['host'],'python3 -c '+shlex.quote(wrapper)+' '+str(index)+' '+action],
        capture_output=True,text=True,timeout=40)
    if p.returncode:raise RuntimeError('node %d action %s failed: %s'%(index,action,p.stderr[-250:]))
    return json.loads(p.stdout)

def pair(action):
    with ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(lambda i:call(i,action),[0,1]))

def save():
    p=root/'status.tmp';p.write_text(json.dumps(result));p.replace(root/'status.json')

result=dict(run_id=config['run_id'],revision=config['revision'],phase='WAITING_IDLE',npu_started=False,
            idle_required_seconds=5,selected=[n['host'] for n in config['nodes']])
started=False
try:
    assert all(r.get('ready') for r in pair('ready'))
    assert all(v=='free' for r in pair('ports') for v in r.values()),'Selected port is busy'
    deadline=time.monotonic()+900;idle_since=None
    while time.monotonic()<deadline:
        devices=pair('snapshot');result['latest_devices']=devices
        if all(r['idle'] and r['known'] for r in devices):
            if idle_since is None:idle_since=time.monotonic()
            if time.monotonic()-idle_since>=5:
                fresh=pair('snapshot');result['latest_devices']=fresh
                if all(r['idle'] and r['known'] for r in fresh):break
                idle_since=None
        else:idle_since=None
        save();time.sleep(1 if idle_since is not None else 5)
    else:
        result['phase']='WAITING_IDLE_WINDOW_ENDED';save();(root/'result.json').write_text(json.dumps(result))
        print(json.dumps(result));raise SystemExit(0)
    started=True;result['phase']='RUNNING';result['npu_started']=True
    result['launch']=pair('start');save();launch=time.monotonic()
    while time.monotonic()-launch<570:
        states=pair('status');result['states']=states
        if all(s.get('status')=='EXITED' for s in states):result['phase']='FINISHED';break
        if any(s.get('status') in ('EXITED','LAUNCH_FAILED','STATE_READ_FAILED') and s.get('exit')!=0 for s in states):
            result['phase']='WORKER_FAILED';break
        if any(s.get('status')=='NOT_STARTED' and not s.get('supervisor_alive') for s in states):
            result['phase']='SUPERVISOR_FAILED';break
        devices=pair('snapshot')
        if any(not r['known'] or r['foreign'] for r in devices):
            result['performance_contended']=True;result['latest_interference']=devices
        save();time.sleep(2)
    else:result['phase']='NPU_WINDOW_TIMEOUT'
except Exception as exc:
    result.update(phase='CONTROL_FAILED',error=str(exc)[:400])
finally:
    if started:
        try:result['cleanup']=pair('cleanup');result['states']=pair('harvest')
        except Exception as exc:result.update(phase='CLEANUP_OR_HARVEST_FAILED',error=str(exc)[:400])
        states=result.get('states',[])
        closed=[r for s in states for r in s.get('closed',[])]
        ready=[r for s in states for r in s.get('ready',[])]
        samples=[r for s in states for r in s.get('samples',[])]
        cases=[r for s in states for r in s.get('cases',[])]
        expected={(peer,buffers) for peer in range(8,16) for buffers in (1,2)}
        from statistics import median
        grouped={key:[r for r in samples if (r['peer'],r['buffers'])==key] for key in expected}
        statistics_valid=all(len(rows)==5 and {r['sample'] for r in rows}==set(range(5)) and
            all(r.get('payload_and_guards') is True and len(r.get('ticks',[]))==4 and
                r['ticks']==sorted(r['ticks']) and abs(r['total_us']-(r['ticks'][2]-r['ticks'][0])/1000)<0.0011 for r in rows)
            for rows in grouped.values())
        statistics_valid=statistics_valid and all((c['peer'],c['buffers']) in grouped and abs(median(r['total_us'] for r in grouped[(c['peer'],c['buffers'])])-c['p50_us'])<0.0011 for c in cases)
        valid=(result['phase']=='FINISHED' and len(states)==2 and all(s.get('exit')==0 and not s.get('errors') for s in states)
          and statistics_valid and len(ready)==16 and {r['rank'] for r in ready}==set(range(16))
          and all(r.get('cycles_per_second')==1000000000 for r in ready)
          and len(closed)==16 and {r['rank'] for r in closed}==set(range(16))
          and all(r.get('status')=='PASS' and r.get('rounds')==112 for r in closed)
          and len(cases)==16 and {(r['peer'],r['buffers']) for r in cases}==expected
          and all(r.get('sender')==config.get('sender_rank',0) and r.get('bytes')==61440 and r.get('samples')==5 and 0<r['min_us']<=r['p50_us']<=r['max_us'] for r in cases)
          and all(states[0].get('sample_counts',{}).get(str(peer)+':'+str(buffers))==5 for peer,buffers in expected)
          and len(result.get('cleanup',[]))==2 and all(r['owned_remaining']==0 for r in result['cleanup']))
        result['status']='PASS' if valid else 'NOT_PASS'
        result['ranks_verified']=len(closed)
        if valid:result['cases']=cases
        result.setdefault('performance_contended',False)
    save();(root/'result.json').write_text(json.dumps(result,indent=2))
export={k:v for k,v in result.items() if k not in ('latest_devices','latest_interference','states')}
export['states']=[{k:s[k] for k in ('status','exit','errors','log_sha256') if k in s} for s in result.get('states',[])]
print(json.dumps(export))
