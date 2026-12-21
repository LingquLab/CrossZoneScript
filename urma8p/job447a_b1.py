# 三路并发，每批一个数据块，覆盖全部端点。
from job447a_port_measure import call, snapshot, local, json, revision
import re

def idle(stage):
    state,code=call('j447-cq-'+stage,dict(action='inspect_device_availability',timeout=45))
    assert not code and state['idle_device_count']==8 and not state['processes']

idle('b1-before')
tag='j447-hybrid-b1-20k'
v,rc=call(tag,dict(action='run_port_screen',operator_mode='hybrid',screen_iterations=20000,
    screen_samples=1,screen_workers=16,screen_timeout=240,timeout=360))
assert v and v['revision']==revision and v['stage']=='port_screen'
print(json.dumps({k:v.get(k) for k in ('status','physical_endpoints','error','functional_check','active_window_samples')}),flush=True)
report=snapshot('hybrid',tag)
assert report is not None
print(json.dumps(dict(revision=revision,batch=report.get('payload_batch'),iterations=report.get('iterations'),weights=report.get('weights'),collected=v['status']=='COLLECTION_VERIFIED')),flush=True)
idle('b1-after')
