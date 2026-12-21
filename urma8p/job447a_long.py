# 同一版本混合算子长测，先无采样，再独立运行端口采样。
from job447a_port_measure import call, snapshot, local, json, revision
import re

def idle(stage):
    state,code=call('j447-cq-'+stage,dict(action='inspect_device_availability',timeout=45))
    assert not code and state['idle_device_count']==8 and not state['processes']

idle('before')
v,rc=call('j447-cq-control20k',dict(action='run_smoke',operator_mode='hybrid',weights=[7,6,2],
    peer_bytes=134217728,checks=8,warmup=10,iterations=20000,batches=1,run_seconds=240,
    chunk_kib=2048,payload_batch=4,require_device_status=True,timeout=330))
assert v and v['revision']==revision and len(v['ranks'])==8
print(json.dumps(dict(case='unsampled20k',revision=revision,status=v['status'],exit_code=rc,
    validated=sum(x['validated'] for x in v['ranks']),
    phases=[[y['phase'] for y in x['records'] if 'phase' in y] for x in v['ranks']],
    rates=[y['remote_payload_GBps'] for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y],
    errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+',json.dumps(v['errors']))[:8])),flush=True)
idle('between')
tag='j447-cq-sample20k'
v,rc=call(tag,dict(action='run_port_screen',operator_mode='hybrid',screen_iterations=20000,
    screen_samples=1,screen_workers=16,screen_timeout=240,timeout=360))
assert v and v['revision']==revision and v['stage']=='port_screen'
print(json.dumps({k:v.get(k) for k in ('status','physical_endpoints','error','functional_check','active_window_samples')}),flush=True)
assert snapshot('hybrid',tag) is not None
idle('after')
