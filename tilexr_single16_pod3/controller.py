"""只有显式授权后才准入并运行单机或两机批次，结束后校验 20+80 计时记录。"""
from concurrent.futures import ThreadPoolExecutor
import base64
import json
from pathlib import Path
import shlex
import subprocess
import time

config=__CONFIG__
assert config.get('execution_authorized') is True, 'CPU preparation must never start NPU execution'
active=Path(config['root']+'-active.lock')
cooldown=Path(config['root']+'-last-release.json')
if cooldown.exists():
    elapsed=time.time()-json.loads(cooldown.read_text())['released_at']
    if elapsed<config['cooldown_seconds']:time.sleep(config['cooldown_seconds']-elapsed)
with active.open('x') as receipt:
    receipt.write(json.dumps(dict(run_id=config['run_id'],created=time.time())))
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
    with ThreadPoolExecutor(max_workers=len(config['nodes'])) as pool:return list(pool.map(lambda i:call(i,action),range(len(config['nodes']))))

def save():
    p=root/'status.tmp';p.write_text(json.dumps(result));p.replace(root/'status.json')

result=dict(run_id=config['run_id'],revision=config['revision'],phase='WAITING_IDLE',npu_started=False,
            idle_required_seconds=config['idle_required_seconds'],selected=[n['host'] for n in config['nodes']])
started=False
try:
    assert all(r.get('ready') for r in pair('ready'))
    assert all(v=='free' for r in pair('ports') for v in r.values()),'Selected port is busy'
    deadline=time.monotonic()+config['monitoring_seconds'];idle_since=None
    while time.monotonic()<deadline:
        devices=pair('snapshot');result['latest_devices']=devices
        if all(r['idle'] and r['known'] for r in devices):
            if idle_since is None:idle_since=time.monotonic()
            if time.monotonic()-idle_since>=config['idle_required_seconds']:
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
    while time.monotonic()-launch<config['batch_window_seconds']:
        states=pair('status');result['states']=states
        if all(s.get('status')=='EXITED' for s in states):result['phase']='FINISHED';break
        if any(s.get('status') in ('EXITED','LAUNCH_FAILED','STATE_READ_FAILED') and s.get('exit')!=0 for s in states):
            result['phase']='WORKER_FAILED';break
        if any(s.get('status')=='NOT_STARTED' and not s.get('supervisor_alive') for s in states):
            result['phase']='SUPERVISOR_FAILED';break
        devices=pair('snapshot')
        if any(not r['known'] or r['foreign'] for r in devices):
            result['performance_contended']=True;result['latest_interference']=devices
            result['phase']='EXTERNAL_OCCUPANCY_OR_UNKNOWN';break
        save();time.sleep(2)
    else:result['phase']='NPU_WINDOW_TIMEOUT'
except Exception as exc:
    result.update(phase='CONTROL_FAILED',error=str(exc)[:400])
finally:
    if started:
        try:result['cleanup']=pair('cleanup');result['states']=pair('harvest')
        except Exception as exc:result.update(phase='CLEANUP_OR_HARVEST_FAILED',error=str(exc)[:400])
        try:
            result.update(validate(config,result))
        except Exception as exc:
            result.update(status='NOT_PASS',validation_errors=['validator_exception:'+type(exc).__name__])
        result.setdefault('performance_contended',False)
    save();(root/'result.json').write_text(json.dumps(result,indent=2))
    cleaned=(not started or len(result.get('cleanup',[]))==len(config['nodes']) and all(r.get('owned_remaining')==0 for r in result['cleanup']))
    if cleaned:
        if started:cooldown.write_text(json.dumps(dict(released_at=time.time(),run_id=config['run_id'])))
        if json.loads(active.read_text()).get('run_id')==config['run_id']:active.unlink()
export={k:v for k,v in result.items() if k not in ('latest_devices','latest_interference','states')}
export['states']=[{k:s[k] for k in ('status','exit','errors','log_sha256') if k in s} for s in result.get('states',[])]
print(json.dumps(export))
