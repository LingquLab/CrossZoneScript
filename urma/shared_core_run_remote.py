"""只在64卡连续空闲60秒后运行共核单例，保留与分核留存结果的逐条件对照。"""
import concurrent.futures
import contextlib
import json
import os
from pathlib import Path
import sys
import time
import uuid


def main():
    base=Path('/opt/tilexr-comm-nightly-86d5');home=base/'shared-core-canary';state=home/'state'
    assert not (base/'state/nightly-suite.active.json').exists(),'BASE_CONTROLLER_ACTIVE'
    assert not (base/'short-watch/active.lock').exists(),'BASE_WATCHER_ACTIVE'
    assert not list((base/'mem32-bulk/state').glob('dispatch-nightly-*/active.lock')),'SPLIT_CONTROLLER_ACTIVE'
    prepared=json.loads((home/'prepare.json').read_text())
    assert prepared['status']=='CANARY_PREPARED_PAUSED' and prepared['shared_workers']==31
    assert not (home/'canary-run.json').exists(),'READ_EXISTING_SHARED_CANARY_BEFORE_REPLAY'
    cfg=json.loads((home/'cluster.json').read_text())
    assert cfg['implementation']=='shared-urma-mem-ring8' and len(cfg['selected_case_names'])==1
    sys.path.insert(0,str(home/'controller'))
    from pod_transport import PodTransport
    from pod_run_grouped_nightly import main as execute
    transport=PodTransport(cfg,home/'transport');body=(home/'controller/remote_dispatch_control.py').read_text()
    end=time.monotonic()+900;idle_since=None
    probe='shared-idle-'+uuid.uuid4().hex[:12]
    while time.monotonic()<end:
        if (home/'stop.requested').exists():
            print(json.dumps(dict(status='STOP_REQUESTED',npu_test_run=False)));return 0
        def gate(node):
            fields=dict(cfg,node=node,suite='dispatch',revision=cfg['revision'],run_id=probe,action='gate',seed=cfg['host'])
            return transport.call(node,'CONFIG='+repr(fields)+'\n'+body,30,'shared-idle')
        tick=time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(gate,range(8)))
        assert all(r.get('status')=='OBSERVED' and len(r.get('devices',[]))==8 and all(d.get('state') in ('idle','busy') for d in r['devices']) for r in rows),'OCCUPANCY_UNKNOWN'
        observed=time.monotonic();idle=all(r.get('all_idle') for r in rows)
        idle_since=(idle_since if idle_since is not None else observed) if idle else None
        (home/'admission.json').write_text(json.dumps(dict(status='WAITING_STABLE_IDLE',idle_seconds=0 if idle_since is None else observed-idle_since,
                    required_idle_seconds=60,nodes=[dict(node=r['node'],states=[d['state'] for d in r['devices']]) for r in rows]),indent=2))
        if idle_since is not None and observed-idle_since>=60:break
        time.sleep(max(0,5-(time.monotonic()-tick)))
    else:
        print(json.dumps(dict(status='WAITING_IDLE_WINDOW_ENDED',npu_test_run=False,shared_workers=31,dedicated_mem_workers=0,monitor_seconds=900)))
        return 0
    run='pod94-shared-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:6]
    settings=dict(cfg,run_id=run,suite='dispatch',start=True,max_wall_seconds=780,case_timeout_seconds=120,retry_failed=0)
    (home/'canary-run.json').write_text(json.dumps(dict(status='LAUNCHING',run_id=run),indent=2))
    previous=Path.cwd();os.chdir(state)
    try:
        with (home/'logs/canary.log').open('w') as log,contextlib.redirect_stdout(log):code=execute(settings)
    finally:os.chdir(previous)
    data=json.loads((state/('dispatch-nightly-'+run)/'summary.json').read_text());clean=data.get('cleanup',[])
    result={k:data.get(k) for k in ('status','reason','run_id','cases_passed','cases_failed','cases_pending','npu_test_run')}
    result.update(implementation='shared-urma-mem-ring8',shared_workers=31,dedicated_mem_workers=0,executable_name='python3',
                  deployment_id=cfg['deployment_id'],cleanup_confirmed=len(clean)==8 and all(r.get('status')=='PASS' and r.get('owned_remaining')==0 for r in clean))
    assert len(data['cases'])==1
    name=cfg['selected_case_names'][0];current=data['cases'][name];old=json.loads((home/'baseline-case.json').read_text())
    if current['status']=='PASS':
        assert current['config']==old['config'] and current['metrics']['payload_bytes']==old['metrics']['payload_bytes'],'CASE_OR_PAYLOAD_CHANGED'
        a=old['metrics'];b=current['metrics']
        result['comparison']=dict(case=name,mem_pct=40,payload_validation='PASS',payload_bytes=b['payload_bytes'],
                    split_source='saved_accepted_mem32_bulk_case',split_measured_run_id=old['measured_run_id'],
                    split_p50_us=a['p50_us'],shared_p50_us=b['p50_us'],bandwidth_gb_s_per_rank={
                    plane:dict(split=a['bandwidth_gb_s_per_rank'][plane]['p50'],shared=b['bandwidth_gb_s_per_rank'][plane]['p50'],
                    shared_over_split=b['bandwidth_gb_s_per_rank'][plane]['p50']/a['bandwidth_gb_s_per_rank'][plane]['p50']) for plane in ('clos','fullmesh','total')})
    result['batches']=[{k:b.get(k) for k in ('execution','complete_cases','npu_window_seconds','collection_seconds')} for b in data.get('attempts',[])]
    (home/'canary-run.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
    return 0 if code==0 and result['cleanup_confirmed'] and result['cases_passed']==1 else 2


if __name__=='__main__':
    lock=Path('/opt/tilexr-comm-nightly-86d5/shared-core-canary/watch.lock')
    handle=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    os.write(handle,str(os.getpid()).encode());os.close(handle)
    try:code=main()
    finally:lock.unlink(missing_ok=True)
    raise SystemExit(code)
