"""只执行已准备的新MEM32用例；旧值读取留存数据，完成后核验清理并保存比较。"""
import contextlib
import json
import os
from pathlib import Path
import sys
import time
import uuid


def main():
    base=Path('/opt/tilexr-comm-nightly-86d5');home=base/'mem32-canary';state=home/'state'
    prepared=json.loads((home/'prepare.json').read_text())
    assert prepared['status']=='CANARY_PREPARED_PAUSED','MEM32_NOT_PREPARED'
    assert not (home/'canary-run.json').exists(),'READ_PREVIOUS_CANARY_BEFORE_REPLAY'
    assert not (base/'state/nightly-suite.active.json').exists(),'BASE_CONTROLLER_ACTIVE'
    assert not (base/'short-watch/active.lock').exists(),'BASE_WATCHER_ACTIVE'
    cfg=json.loads((home/'cluster.json').read_text())
    assert cfg['implementation']=='mem32-ring8' and len(cfg['selected_case_names'])==1
    sys.path.insert(0,str(home/'controller'))
    from pod_run_grouped_nightly import main as run
    run_id='pod94-mem32-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:6]
    settings=dict(cfg,run_id=run_id,suite='dispatch',start=True,max_wall_seconds=480,
                  case_timeout_seconds=120,retry_failed=0)
    (home/'canary-run.json').write_text(json.dumps(dict(run_id=run_id,selected_case_names=cfg['selected_case_names'],
                                         status='LAUNCHING',baseline_rerun=False),indent=2))
    previous=Path.cwd();os.chdir(state)
    try:
        with (home/'logs/canary.log').open('w') as log,contextlib.redirect_stdout(log):
            code=run(settings)
    finally:
        os.chdir(previous)
    summary=json.loads((state/('dispatch-nightly-'+run_id)/'summary.json').read_text())
    clean=summary.get('cleanup',[])
    result={k:summary.get(k) for k in ('status','reason','run_id','cases_passed','cases_failed','cases_pending','npu_test_run','expected_cases')}
    result.update(implementation='mem32-ring8',mem_workers=32,ub_slots=8,baseline_rerun=False,
                  deployment_id=cfg['deployment_id'],cleanup_confirmed=len(clean)==8 and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in clean))
    assert len(summary['cases'])==1,'UNEXPECTED_CASE_EXECUTED'
    name=cfg['selected_case_names'][0];current=summary['cases'][name]
    before=json.loads((home/'baseline-case.json').read_text())
    if current['status']=='PASS':
        old=before['metrics'];new=current['metrics']
        assert old['payload_bytes']==new['payload_bytes'],'CANARY_PAYLOAD_CHANGED'
        assert before['config']==current['config'],'CANARY_CONFIGURATION_CHANGED'
        result['comparison']=dict(name=name,old_source='saved_accepted_case',
                    old_measured_run_id=before.get('measured_run_id'),old_p50_us=old['p50_us'],new_p50_us=new['p50_us'],
                    payload_bytes=new['payload_bytes'],bandwidth_gb_s_per_card={
                    plane:dict(old=old['bandwidth_gb_s_per_rank'][plane]['p50'],new=new['bandwidth_gb_s_per_rank'][plane]['p50'],
                    new_over_old=new['bandwidth_gb_s_per_rank'][plane]['p50']/old['bandwidth_gb_s_per_rank'][plane]['p50'])
                    for plane in ('clos','fullmesh','total')},payload_validation='PASS')
    result['batches']=[{k:batch.get(k) for k in ('execution','complete_cases','npu_window_seconds','collection_seconds')}
                       for batch in summary.get('attempts',[])]
    (home/'canary-run.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
    return 0 if code==0 and result['cleanup_confirmed'] and result['cases_passed']==1 else 2


if __name__=='__main__':
    raise SystemExit(main())
