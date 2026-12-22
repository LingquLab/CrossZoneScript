"""Read-only analysis of the first failed result and queue snapshots."""
import hashlib
import importlib.util
import json
import struct

def analyze(p):
    tag='w1-b512-s1-n1-d0-r1'
    proof=json.loads((p/'execution-provenance.json').read_text())
    for n,h in proof['files'].items():
        assert hashlib.sha256((p/n).read_bytes()).hexdigest()==h,n
    spec=importlib.util.spec_from_file_location('original_report',p/'issue32/report.py')
    report=importlib.util.module_from_spec(spec);spec.loader.exec_module(report)
    raw=(p/(tag+'.all-results.raw')).read_bytes()
    assert len(raw)==8192
    row=dict(zip(report.FIELDS,struct.unpack('<32Q',raw[:256])))
    class ActiveRecord:
        def read_bytes(self): return raw[:256]
        def __str__(self): return 'retained failed active record (not a validated bin)'
    try:
        stats=report.load(ActiveRecord(),(1,512,1,1),0,1.0)
        parser=dict(passed=True,raw_tick_stats=stats)
    except Exception as e:
        parser=dict(passed=False,error=type(e).__name__+': '+str(e))
    before=(p/(tag+'.before.workspace.raw')).read_bytes()
    warm=(p/(tag+'.afterwarm.workspace.raw')).read_bytes()
    after=(p/(tag+'.aftermain.workspace.raw')).read_bytes()
    assert len(before)==len(after)==15424
    header=struct.unpack_from('<IHH5I9I',before)
    assert header[:8]==(0x41355344,1,2,48,64,192,15424,0xffffffff)
    keys='depth head tail task_id rtsq_length stream_id sq_id cq_id logical_cq_id physical_die_id generation'.split()
    queues=[]; anomalies=[]
    for i in range(32):
        offset=64+i*192
        a=dict(zip(keys,struct.unpack_from('<11I',before,offset+32)))
        b=dict(zip(keys,struct.unpack_from('<11I',after,offset+32)))
        a['outstanding']=struct.unpack_from('<I',before,offset+128)[0]
        b['outstanding']=struct.unpack_from('<I',after,offset+128)[0]
        expected=dict(head=(a['tail']+2)%a['depth'],tail=(a['tail']+2)%a['depth'],
            task_id=(a['task_id']+2)&65535,generation=((a['generation']+1)&0xffffffff) or 1,outstanding=0)
        bad={k:dict(actual=b[k],expected=v) for k,v in expected.items() if b[k]!=v}
        if before[offset:offset+32]!=after[offset:offset+32]:
            bad['queue_addresses_changed']=True
        if a['depth']!=b['depth']: bad['depth_changed']=True
        queues.append(dict(channel=i,before=a,after=b))
        if bad: anomalies.append(dict(channel=i,differences=bad))
    print(json.dumps(dict(read_only=True,no_device_work_launched=True,case=tag,
        artifact_provenance_verified=True,result=row,original_parser=parser,
        inactive_slots_unchanged=raw[256:]==b'\xff'*(8192-256),
        warm_workspace_unchanged=before==warm,queue_anomaly_count=len(anomalies),
        queue_anomalies=anomalies[:8],first_queue=queues[0],
        evidence_sha256={n:hashlib.sha256((p/(tag+'.'+n)).read_bytes()).hexdigest() for n in
            ('all-results.raw','before.workspace.raw','afterwarm.workspace.raw','aftermain.workspace.raw','exit.json','log')})),flush=True)
