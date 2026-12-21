# 固定每个直连对端的发送字节数，对比混合模式的分路并发和批次。
from job447a_port_measure import call, snapshot, local, json, revision
import re

def idle(stage):
    state,code=call('j447-cq-'+stage,dict(action='inspect_device_availability',timeout=45))
    assert not code and state['idle_device_count']==8 and not state['processes']

# 等前一组释放设备。只读本次分级测试最后一档的空闲检查。
import time
prior=sorted(local.parent.glob('ports-*/j447-path-f-request.json'))[-1].parent
done=prior/'j447-cq-path-end-b8-stdout.log'
for _ in range(120):
    if done.exists() and done.stat().st_size:break
    time.sleep(5)
else:raise RuntimeError('Previous run not confirmed complete')
idle('eq-start')
n=400
mesh=33554432*7//15
size9=((mesh*9+6)//7)*4
assert size9//4*7//9==mesh
for case,w,b,size in [('small6',[7,2,0],4,size9),('small2',[7,0,2],4,size9),
                      ('only6',[0,1,0],4,134217728-4*mesh),('b1',[7,6,2],1,134217728)]:
    v,rc=call('j447-eq-'+case,dict(action='run_smoke',operator_mode='hybrid',weights=w,
        peer_bytes=size,checks=8,warmup=10,iterations=n,batches=1,run_seconds=240,
        chunk_kib=2048,payload_batch=b,require_device_status=True,timeout=330))
    assert v and v['revision']==revision and len(v['ranks'])==8
    print(json.dumps(dict(case=case,weights=w,batch=b,peer_bytes=size,iterations=n,revision=revision,status=v['status'],exit_code=rc,
        validated=sum(x['validated'] for x in v['ranks']),
        phases=[[y['phase'] for y in x['records'] if 'phase' in y] for x in v['ranks']],
        rates=[y['remote_payload_GBps'] for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y],
        errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+',json.dumps(v['errors']))[:8])),flush=True)
    idle('eq-end-'+case)
    if rc and not any(x['records'] for x in v['ranks']):break
