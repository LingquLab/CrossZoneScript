"""Move an entirely unlaunched comparison to another idle pair, then run it."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import json
import sys
import uuid
import combine_deploy_ep16 as deploy
from i5_common import REVISION,PREFERRED_HOSTS,SDK_HASH,DESTINATION,MATRIX,PREPARED,prelude,remote_program
from i5_parameters import SOURCE_MANIFEST_SHA256
from i5_prepare import BUILD,probe
from i5_run import phase_path,run_phase

REPORT=Path('i5-18067c4-reselect-run.json')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION,'REQUEST_BINDING'
    assert not REPORT.exists(),'RESELECTION_ALREADY_RECORDED_INSPECT_BEFORE_RETRY'
    original=json.loads(PREPARED.read_text(encoding='utf-8'))
    assert original['status']=='PASS' and original['revision']==REVISION,'PREPARATION_BINDING'
    blocked=phase_path(0,'plain');previous=json.loads(blocked.read_text(encoding='utf-8'))
    assert previous['revision']==REVISION and previous['hosts']==original['hosts'],'PHASE_BINDING'
    assert previous['status']=='BLOCKED' and previous['launch_state']=='PRELAUNCH' and previous['npu_launched'] is False,'PRIOR_EFFECTS_UNKNOWN'
    assert previous['reason']=='JOINT_IDLE_OR_PORT_GATE_FAILED' and not previous.get('nodes') and not previous.get('attempts'),'PRIOR_PHASE_NOT_UNLAUNCHED'
    assert all(not phase_path(i5,mode).exists() for i5,mode,_ in MATRIX[1:]),'ANOTHER_PHASE_ALREADY_RECORDED'
    result={'status':'BLOCKED','revision':REVISION,'previous_hosts':original['hosts'],'hosts':[],
        'destination':DESTINATION,'stage':'ENVIRONMENT','npu_launched':False,'phases':[]}
    REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
    try:
        candidates=[h for h in PREFERRED_HOSTS if h not in original['hosts']]
        with ThreadPoolExecutor(max_workers=4) as pool:environments=list(pool.map(probe,candidates))
        result['environment']=environments
        eligible=[row['host'] for row in environments if row.get('environment_ready') and row.get('occupancy')=='idle'
            and row.get('sdk',{}).get('sha256')==SDK_HASH and row.get('cann',{}).get('path')=='/usr/local/Ascend/cann-9.2.0'
            and row.get('free_bytes',0)>1024**3]
        assert len(eligible)>=2,'FEWER_THAN_TWO_OTHER_IDLE_READY_HOSTS'
        hosts=eligible[:2];result['hosts']=hosts
        suffix='-previous-pair-'+uuid.uuid4().hex[:10]+'.json'
        prep_archive=PREPARED.with_name(PREPARED.stem+suffix)
        phase_archive=blocked.with_name(blocked.stem+suffix)
        assert not prep_archive.exists() and not phase_archive.exists(),'ARCHIVE_ALREADY_EXISTS'
        PREPARED.rename(prep_archive);blocked.rename(phase_archive)
        result['previous_pair_reports']=[str(prep_archive),str(phase_archive)]
        prepared={'status':'BLOCKED','revision':REVISION,'hosts':hosts,'matrix':MATRIX,'destination':DESTINATION,
            'npu_launched':False,'stage':'DEPLOY','environment':environments,'nodes':[],
            'previous_pair_reports':result['previous_pair_reports']}
        PREPARED.write_text(json.dumps(prepared,indent=2),encoding='utf-8')
        result['stage']='DEPLOY';REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
        deploy.HOSTS,deploy.REVISION,deploy.DESTINATION=tuple(hosts),REVISION,DESTINATION
        with Path('i5-18067c4-reselect-deploy-output.log').open('w',encoding='utf-8') as capture:
            with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):code=deploy.main()
        assert code==0,'DEPLOYMENT_FAILED'
        result['stage']=prepared['stage']='BUILD'
        REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
        PREPARED.write_text(json.dumps(prepared,indent=2),encoding='utf-8')
        def build(host):
            return remote_program(host,prelude(host=host,revision=REVISION,sdk_hash=SDK_HASH,destination=DESTINATION,
                matrix=MATRIX,source_manifest=SOURCE_MANIFEST_SHA256)+BUILD,'I5_PREPARED ',3000)
        with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(build,hosts))
        result['build_nodes']=prepared['nodes']=nodes
        assert all(n.get('status')=='PASS' for n in nodes),'REMOTE_BUILD_FAILED'
        assert [b['manifest'] for b in nodes[0]['builds']]==[b['manifest'] for b in nodes[1]['builds']],'CROSS_NODE_BINARY_MISMATCH'
        prepared.update(status='PASS',stage='COMPLETE')
        PREPARED.write_text(json.dumps(prepared,indent=2),encoding='utf-8')
        result['stage']='RUN';result['npu_launched']=None
        REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
        for i5,mode,base_port in MATRIX:
            phase=run_phase(i5,mode,base_port,prepared)
            result['phases'].append(phase)
            launches=[p['npu_launched'] for p in result['phases']]
            result['npu_launched']=True if True in launches else (None if None in launches else False)
            REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
            assert phase['status']=='PASS','PHASE_NOT_ACCEPTED'
        result.update(status='PASS',stage='COMPLETE')
    except Exception as error:
        result['error_category']=type(error).__name__
        if isinstance(error,(AssertionError,deploy.StepFailure)):result['reason']=str(error)[:160]
    REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
    compact={k:v for k,v in result.items() if k not in ('environment','build_nodes')}
    compact['environment']=[{k:row[k] for k in ('host','occupancy','environment_ready','free_bytes','ports_free','status','reason') if k in row} for row in result.get('environment',[])]
    compact['builds']=[{'host':n['host'],'status':n.get('status'),
        'builds':[{k:b[k] for k in ('i5','mode','status','manifest','binary_bytes') if k in b} for b in n.get('builds',[])]} for n in result.get('build_nodes',[])]
    text=json.dumps(compact,separators=(',',':'))
    if len(text.encode('utf-8'))>60000:
        for phase in compact['phases']:phase.pop('attempts',None)
        text=json.dumps(compact,separators=(',',':'))
    assert len(text.encode('utf-8'))<64000,'RESULT_SUMMARY_TOO_LARGE'
    print(text)
    return 0 if result['status']=='PASS' else 1


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        result={'status':'BLOCKED','revision':REVISION,'category':type(error).__name__,'stage':'INSPECT_SAVED_STATE'}
        if isinstance(error,AssertionError):result['reason']=str(error)[:120]
        print(json.dumps(result,separators=(',',':')))
        sys.exit(1)
