"""Resume bounded wait windows and launch each EP16 phase exactly once."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import contextlib
import io
import json
import sys
import time
import uuid
import combine_ep16_correctness as runner
import combine_pod3_61_62_perf as perf
import combine_pod3_61_62_preflight as preflight
from combine_pod3_61_62_config import HOSTS,REVISION,SESSION,PORTS,SDK_SHA256,PREFLIGHT_FILE

STATE=Path('combine-pod3-61-62-run-state.json')
SUMMARY=Path('combine-pod3-61-62-performance-summary.json')
OCCUPANCY=r'''import json, subprocess, sys, time
config={'version':1,'defaults':{'devices':list(range(8)),'probe_timeout_seconds':12},
        'environments':[{'name':'ep16-local','ssh':'local'}]}
p=subprocess.run([sys.executable,'-c',checker,'-'],input=json.dumps(config),
                 capture_output=True,text=True,timeout=25)
d=json.loads(p.stdout)
print('CZD_SYNC_OCCUPANCY '+json.dumps({'host':host,'status':d.get('status'),
      'safe_to_use':p.returncode==0 and d.get('safe_to_use') is True,
      'devices':d.get('environments',[{}])[0].get('devices',[]),'checked_at_unix':time.time()},sort_keys=True))
'''

def save(result):
    temporary=STATE.with_suffix('.tmp')
    temporary.write_text(json.dumps(result,indent=2),encoding='utf-8')
    temporary.replace(STATE)
    SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')

def emit(result):
    save(result)
    compact=json.loads(json.dumps(result))
    for phase in ['correctness','profile']:
        for node in compact.get(phase,[]):
            for item in node.get('profiles',[]):
                item.pop('samples_us',None)
    compact.pop('occupancy_before_phase',None)
    ok=result['status'] in ['PASS','WAITING']
    if not ok:
        compact={key:compact[key] for key in ['status','phase','reason','run_name','hosts','source_commit'] if key in compact}
        compact['evidence_file']=str(STATE)
    print(json.dumps(compact,sort_keys=True),file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1

def fresh_preflight():
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        code=preflight.main()
    record=json.loads(Path(PREFLIGHT_FILE).read_text(encoding='utf-8'))
    if code or record.get('ready') is not True:
        raise RuntimeError('ENVIRONMENT_PREFLIGHT_FAILED')
    if (record.get('session')!=SESSION or record.get('source_commit')!=REVISION
            or [item.get('host') for item in record.get('hosts',[])]!=list(HOSTS)):
        raise RuntimeError('PREFLIGHT_IDENTITY_MISMATCH')
    return record

def wait_idle():
    checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    deadline=time.monotonic()+120
    attempts=0
    def probe(host):
        code='host='+repr(host)+'\nchecker='+repr(checker)+'\n'+OCCUPANCY
        return runner.remote_program(host,code,'CZD_SYNC_OCCUPANCY ',45)
    while True:
        with ThreadPoolExecutor(max_workers=2) as pool:
            reports=list(pool.map(probe,HOSTS))
        attempts+=1
        known=all(item.get('status') in ['idle','busy'] for item in reports)
        idle=known and all(item.get('safe_to_use') is True and len(item.get('devices',[]))==8
                          and all(device.get('state')=='idle' for device in item['devices']) for item in reports)
        if idle or not known or time.monotonic()>=deadline:
            return {'all_idle':idle,'known':known,'attempts':attempts,'hosts':reports}
        time.sleep(5)

def run_phase(phase,run_name):
    analyzer=Path(__file__).with_name('combine_ep16_perf_analyze.py').read_text(encoding='utf-8')
    def run(item):
        node,host=item
        code=('host='+repr(host)+'\nnode='+repr(node)+'\nphase='+repr(phase)
              +'\nrun_name='+repr(run_name)+'\nsdk_sha256='+repr(SDK_SHA256)+'\n'+analyzer+'\n'+perf.TARGET)
        return runner.remote_program(host,code,'CZD_EP16_PERF_NODE ',1050)
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(run,enumerate(HOSTS)))

def initial():
    return {'status':'WAITING','phase':'correctness','hosts':list(HOSTS),'session':SESSION,
            'source_commit':REVISION,'world':16,'tokens_per_rank':256,'hidden':5120,'topk':6,
            'dtype':'BF16','aivs':16,'shared':0,'rms':False,'warmup':10,'measured':50,
            'correctness_port':PORTS[0],'profile_port':PORTS[1],
            'metric':'msprof Task Duration(us), per-iteration maximum over 16 ranks',
            'run_name':'combine-ep16-bs256-rerun-79d46ef6-'+uuid.uuid4().hex[:12],
            'occupancy_before_phase':{},'npu_launched':False}

def main():
    result=json.loads(STATE.read_text(encoding='utf-8')) if STATE.is_file() else initial()
    if (result.get('session')!=SESSION or result.get('source_commit')!=REVISION
            or result.get('hosts')!=list(HOSTS)):
        raise RuntimeError('RUN_STATE_IDENTITY_MISMATCH')
    if result['status']=='PASS':
        return emit(result)
    if result['status']!='WAITING':
        # An interrupted RUNNING phase has unknown effects; inspect receipts first.
        raise RuntimeError('PREVIOUS_PHASE_REQUIRES_EVIDENCE_BEFORE_RESUME')
    fresh_preflight()
    for phase in ['correctness','profile']:
        if phase in result:
            if not all(item.get('status')=='PASS' for item in result[phase]):
                raise RuntimeError('PREVIOUS_PHASE_FAILED')
            continue
        result['phase']=phase
        result['status']='WAITING'
        save(result)
        occupancy=wait_idle()
        result['last_occupancy']=occupancy
        if not occupancy['known']:
            result.update(status='BLOCKED',reason='OCCUPANCY_INDETERMINATE')
            return emit(result)
        if not occupancy['all_idle']:
            result.update(status='WAITING',reason='DEVICES_BUSY_CONTINUE_NEXT_WINDOW')
            return emit(result)
        result['occupancy_before_phase'][phase]=occupancy
        result.pop('reason',None)
        result.update(status='RUNNING',npu_launched=True)
        save(result)
        result[phase]=run_phase(phase,result['run_name'])
        if len(result[phase])!=2 or not all(item.get('status')=='PASS' for item in result[phase]):
            result.update(status='FAIL',reason=phase.upper()+'_FAILED')
            return emit(result)
        result['status']='WAITING'
        save(result)
    ranks=[item for node in result['profile'] for item in node['profiles']]
    if sorted(item['rank'] for item in ranks)!=list(range(16)) or not all(len(item['samples_us'])==50 for item in ranks):
        raise RuntimeError('PROFILE_SAMPLE_IDENTITY_MISMATCH')
    critical=[max(item['samples_us'][iteration] for item in ranks) for iteration in range(50)]
    result['critical_rank_statistics']=perf.summarize(critical)
    result['all_rank_statistics']=perf.summarize([value for item in ranks for value in item['samples_us']])
    result['rank_median_range_us']=[min(item['statistics']['median_us'] for item in ranks),
                                    max(item['statistics']['median_us'] for item in ranks)]
    result.update(status='PASS',phase='complete')
    result.pop('last_occupancy',None)
    return emit(result)

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,
                          'reason':str(error)[:120] if isinstance(error,RuntimeError) else type(error).__name__,
                          'evidence_file':str(STATE)}),file=sys.stderr)
        sys.exit(1)
