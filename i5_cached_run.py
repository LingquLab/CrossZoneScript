"""Select matching already-built idle hosts and immediately run the I5 comparison."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import itertools
import json
import sys
import time
import uuid
from i5_common import REVISION,PREFERRED_HOSTS,SDK_HASH,DESTINATION,MATRIX,PREPARED,prelude,remote_program
from i5_parameters import SOURCE_MANIFEST_SHA256
from i5_run import phase_path,run_phase
from i5_wait import PROBE

REPORT=Path('i5-18067c4-cached-run.json')
VERIFY=r'''from pathlib import Path
import hashlib,json
root=Path(destination);record=json.loads((root/'.combine-deployment.json').read_text())
assert record['commit']==revision,'SOURCE_COMMIT'
assert hashlib.sha256(json.dumps(record['files'],sort_keys=True).encode()).hexdigest()==source_manifest,'SOURCE_MANIFEST'
for relative,digest in record['files'].items():
    assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==digest,'SOURCE_CONTENT'
sdk=Path('/home/cyj/combine32-compare/install/lib64/libtile-comm.so')
assert hashlib.sha256(sdk.read_bytes()).hexdigest()==sdk_hash,'SDK_CONTENT'
for item in expected:
    folder=root/'.build/pooled_combine_profile'/(item['mode']+('_i5' if item['i5'] else ''))
    assert json.loads((folder/'build.json').read_text())==item['manifest'],'BUILD_MANIFEST'
    for name,digest in item['manifest']['hashes'].items():
        assert hashlib.sha256((folder/name).read_bytes()).hexdigest()==digest,'BINARY_CONTENT'
print('I5_CACHE_VERIFIED '+json.dumps({'host':host,'status':'PASS','revision':revision,'npu_launched':False}))
'''
OCCUPANTS=r'''from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json,os,re,subprocess
def device(number):
    row={'device':number,'pids':[],'query_ok':False}
    try:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(number)],capture_output=True,text=True,timeout=6)
        row.update(query_ok=p.returncode==0,pids=sorted(set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout)))))
    except (OSError,subprocess.TimeoutExpired):pass
    return row
with ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(device,range(8)))
processes=[];uptime=float(Path('/proc/uptime').read_text().split()[0]);hz=os.sysconf('SC_CLK_TCK')
for pid in sorted({pid for d in devices for pid in d['pids']})[:32]:
    row={'pid':pid}
    try:
        proc=Path('/proc')/str(pid);fields=(proc/'stat').read_text().rsplit(')',1)[1].split()
        row.update(name=re.sub(r'[^A-Za-z0-9_.-]','_',(proc/'comm').read_text().strip())[:48],
            ppid=int(fields[1]),age_seconds=round(max(0,uptime-int(fields[19])/hz),1),
            candidate_path_present=destination.encode() in (proc/'cmdline').read_bytes())
    except (OSError,ValueError,IndexError):row['state']='EXITED_OR_UNREADABLE'
    processes.append(row)
print('I5_OCCUPANTS '+json.dumps({'host':host,'devices':devices,'processes':processes,'npu_launched':False},separators=(',',':')))
'''


def signature(node):
    return json.dumps([b['manifest'] for b in node['builds']],sort_keys=True)


def choose_pair(states,cache):
    ready={s['host'] for s in states if s.get('occupancy')=='idle' and s.get('safe_to_use') is True}
    ordered=[h for h in PREFERRED_HOSTS if h in ready and h in cache]
    return next(([a,b] for a,b in itertools.combinations(ordered,2) if signature(cache[a])==signature(cache[b])),None)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION,'REQUEST_BINDING'
    assert not REPORT.exists(),'CACHED_RUN_ALREADY_RECORDED_INSPECT_BEFORE_RETRY'
    original=json.loads(PREPARED.read_text(encoding='utf-8'))
    blocked=phase_path(0,'plain');previous=json.loads(blocked.read_text(encoding='utf-8'))
    assert original['status']=='PASS' and original['revision']==previous['revision']==REVISION,'REVISION_BINDING'
    assert previous['hosts']==original['hosts'] and previous['status']=='BLOCKED','PHASE_BINDING'
    assert previous['launch_state']=='PRELAUNCH' and previous['npu_launched'] is False,'PRIOR_EFFECTS_UNKNOWN'
    assert previous['reason']=='JOINT_IDLE_OR_PORT_GATE_FAILED' and not previous.get('nodes') and not previous.get('attempts'),'PRIOR_PHASE_NOT_UNLAUNCHED'
    assert all(not phase_path(i5,mode).exists() for i5,mode,_ in MATRIX[1:]),'ANOTHER_PHASE_ALREADY_RECORDED'
    cache={n['host']:n for n in original['nodes']}
    for filename in original.get('previous_pair_reports',[]):
        if not filename.startswith('i5-18067c4-ep16-prepared-'):continue
        older=json.loads(Path(filename).read_text(encoding='utf-8'))
        assert older['revision']==REVISION and older['status']=='PASS','CACHE_HISTORY_BINDING'
        cache.update({n['host']:n for n in older['nodes']})
    assert all(n['status']=='PASS' and n['source_manifest_sha256']==SOURCE_MANIFEST_SHA256 and
        len(n['builds'])==4 and all(b['status']=='PASS' for b in n['builds']) for n in cache.values()),'CACHE_NOT_ACCEPTED'
    report={'status':'BLOCKED','revision':REVISION,'stage':'WAIT_IDLE','cached_hosts':list(cache),'hosts':[],
        'npu_launched':False,'observations':[],'phases':[]}
    REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
    try:
        checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
        deadline=time.monotonic()+120
        while True:
            def probe(host):return remote_program(host,prelude(host=host,checker=checker)+PROBE,'I5_IDLE_PROBE ',40)
            with ThreadPoolExecutor(max_workers=4) as pool:states=list(pool.map(probe,cache))
            report['observations'].append(states);report['occupancy']=states
            REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
            hosts=choose_pair(states,cache)
            if hosts:break
            if time.monotonic()>=deadline:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    report['occupants']=list(pool.map(lambda h:remote_program(h,prelude(host=h,destination=DESTINATION)+OCCUPANTS,'I5_OCCUPANTS ',30),cache))
                raise AssertionError('NO_MATCHING_IDLE_CACHED_PAIR_WITHIN_120_SECONDS')
            time.sleep(min(5,max(0,deadline-time.monotonic())))
        report.update(hosts=hosts,stage='VERIFY_CACHE')
        REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
        def verify(host):return remote_program(host,prelude(host=host,destination=DESTINATION,revision=REVISION,
            source_manifest=SOURCE_MANIFEST_SHA256,sdk_hash=SDK_HASH,expected=cache[host]['builds'])+VERIFY,'I5_CACHE_VERIFIED ',60)
        with ThreadPoolExecutor(max_workers=2) as pool:verified=list(pool.map(verify,hosts))
        report['cache_verification']=verified
        assert all(r.get('status')=='PASS' for r in verified),'CACHE_VERIFICATION_FAILED'
        suffix='-cached-pair-'+uuid.uuid4().hex[:10]+'.json'
        prep_archive=PREPARED.with_name(PREPARED.stem+suffix);phase_archive=blocked.with_name(blocked.stem+suffix)
        assert not prep_archive.exists() and not phase_archive.exists(),'ARCHIVE_ALREADY_EXISTS'
        PREPARED.rename(prep_archive);blocked.rename(phase_archive)
        prepared={**original,'hosts':hosts,'nodes':[cache[h] for h in hosts],
            'previous_pair_reports':[str(prep_archive),str(phase_archive)],'cache_verified':verified}
        PREPARED.write_text(json.dumps(prepared,indent=2),encoding='utf-8')
        report.update(stage='RUN',npu_launched=None,previous_pair_reports=prepared['previous_pair_reports'])
        REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
        for i5,mode,base_port in MATRIX:
            phase=run_phase(i5,mode,base_port,prepared);report['phases'].append(phase)
            flags=[p['npu_launched'] for p in report['phases']]
            report['npu_launched']=True if True in flags else (None if None in flags else False)
            REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
            assert phase['status']=='PASS','PHASE_NOT_ACCEPTED'
        report.update(status='PASS',stage='COMPLETE')
    except Exception as error:
        report['error_category']=type(error).__name__
        if isinstance(error,AssertionError):report['reason']=str(error)[:160]
    REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
    compact={k:v for k,v in report.items() if k!='observations'}
    for phase in compact['phases']:phase.pop('attempts',None)
    output=json.dumps(compact,separators=(',',':'));assert len(output.encode('utf-8'))<64000,'RESULT_SUMMARY_TOO_LARGE'
    print(output)
    return 0 if report['status']=='PASS' else 1


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','revision':REVISION,'category':type(error).__name__,
            'reason':str(error)[:120] if isinstance(error,AssertionError) else 'INSPECT_SAVED_STATE'}))
        sys.exit(1)
