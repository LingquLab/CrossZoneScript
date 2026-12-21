# 分别覆盖三组队列首次回绕前后，各次均使用独立通信域。
from job447a_port_measure import call, snapshot, local, json, revision
import re

def idle(stage):
    state,code=call('j447-cq-'+stage,dict(action='inspect_device_availability',timeout=45))
    assert not code and state['idle_device_count']==8 and not state['processes']

idle('wrap-start')
for n in (400,420,430,950,2400,4000):
    v,rc=call('j447-wrap-'+str(n),dict(action='run_smoke',operator_mode='hybrid',weights=[7,6,2],
        peer_bytes=134217728,checks=8,warmup=10,iterations=n,batches=1,run_seconds=240,
        chunk_kib=2048,payload_batch=4,require_device_status=True,timeout=330))
    assert v and v['revision']==revision and len(v['ranks'])==8
    print(json.dumps(dict(iterations=n,revision=revision,status=v['status'],exit_code=rc,
        validated=sum(x['validated'] for x in v['ranks']),
        phases=[[y['phase'] for y in x['records'] if 'phase' in y] for x in v['ranks']],
        rates=[y['remote_payload_GBps'] for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y],
        errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+',json.dumps(v['errors']))[:8])),flush=True)
    idle('wrap-end-'+str(n))
    if rc and not any(x['records'] for x in v['ranks']):break
