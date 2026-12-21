# 固定每个直连对端的发送字节数，对比混合模式的分路并发和批次。
from job447a_port_measure import call, snapshot, local, json, revision
import re

def idle(stage):
    state,code=call('j447-cq-'+stage,dict(action='inspect_device_availability',timeout=45))
    assert not code and state['idle_device_count']==8 and not state['processes']

# 等前一组释放设备。只读本次分级测试最后一档的空闲检查。
import time
prior=sorted(local.parent.glob('ports-*/j447-wrap-400-request.json'))[-1].parent
done=prior/'j447-cq-wrap-end-4000-stdout.log'
for _ in range(120):
    if done.exists() and done.stat().st_size:break
    time.sleep(5)
else:raise RuntimeError('Previous run not confirmed complete')
idle('path-start')
n=400
for case,w,b,size in [('f',[1,0,0],4,(33554432*7//15)*4),('f6',[7,8,0],4,134217728),('f2',[7,0,8],4,134217728),('b8',[7,6,2],8,134217728)]:
    v,rc=call('j447-path-'+case,dict(action='run_smoke',operator_mode='hybrid',weights=w,
        peer_bytes=size,checks=8,warmup=10,iterations=n,batches=1,run_seconds=240,
        chunk_kib=2048,payload_batch=b,require_device_status=True,timeout=330))
    assert v and v['revision']==revision and len(v['ranks'])==8
    print(json.dumps(dict(case=case,weights=w,batch=b,peer_bytes=size,iterations=n,revision=revision,status=v['status'],exit_code=rc,
        validated=sum(x['validated'] for x in v['ranks']),
        phases=[[y['phase'] for y in x['records'] if 'phase' in y] for x in v['ranks']],
        rates=[y['remote_payload_GBps'] for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y],
        errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+',json.dumps(v['errors']))[:8])),flush=True)
    idle('path-end-'+case)
    if rc and not any(x['records'] for x in v['ranks']):break
