"""Run a pinned EP16 batch on server79; optionally collect the first-doorbell diagnostic and authorized occupancy cleanup."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout,redirect_stderr
from collections import Counter
from pathlib import Path
import hashlib
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import time
import traceback

REVISION='904079d14f44ad990b995f453849021d4f528d25'
PROFILE_REVISION='08c82ae4d05665f3e7610602670b92c57fab6cb4'


def round_records(path):
    rows=[];invalid=[]
    if path.is_file():
        for number,line in enumerate(path.read_text(errors='replace').splitlines(),1):
            try:rows.append(json.loads(line))
            except json.JSONDecodeError as error:
                invalid.append({'line':number,'characters':len(line),'error_pos':error.pos,'message':error.msg})
    return rows,invalid


def query(device):
    try:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=3)
    except (OSError,subprocess.TimeoutExpired) as error:
        return {'device':device,'valid':False,'pids':[],'error':type(error).__name__}
    pids=sorted({int(pid) for pid in re.findall(r'Process id\s*:\s*(\d+)',p.stdout,re.I)})
    valid=p.returncode==0 and bool(re.search(rf'NPU ID\s*:\s*{device}\b',p.stdout)) and bool(pids or 'No process in device' in p.stdout)
    return {'device':device,'valid':valid,'pids':pids}


def idle(root,label):
    # A calibrator may have exited while the driver still reports its context.
    # Recheck briefly; retain every observation and never release another task here.
    path=root/(label+'-idle-observations.json')
    assert not path.exists(),'idle observation log exists; inspect before replay'
    observations=[];empty=0;deadline=time.monotonic()+5
    while True:
        with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(query,range(16)))
        for row in rows:
            states=[]
            for pid in row['pids']:
                directory=Path('/proc')/str(pid)
                try:
                    stat=(directory/'stat').read_text();parts=stat.rsplit(') ',1)[1].split()
                    executable=(directory/'exe').resolve(strict=True)
                    states.append({'pid':pid,'exists':True,'name':stat.split(' (',1)[1].rsplit(') ',1)[0],
                                   'start':parts[19],'executable_basename':executable.name,
                                   'matches_this_calibrator':executable==root/'dispatch-build/ubx_clock_calibrate'})
                except OSError:states.append({'pid':pid,'exists':False})
            row['processes']=states
        observations.append({'epoch_ms':round(time.time()*1000),'devices':rows})
        path.write_text(json.dumps(observations))
        empty=empty+1 if all(row['valid'] and not row['pids'] for row in rows) else 0
        if empty>=2:return
        assert time.monotonic()<deadline,'devices occupied or unreadable after short recheck; see '+path.name
        time.sleep(.25)


def observe(case,build,phase):
    expected={};start=round(time.time()*1000)
    for directory in Path('/proc').iterdir():
        if not directory.name.isdecimal():continue
        try:
            if (directory/'exe').resolve()!=build/'ubx_dispatch_hardware_ep16':continue
            args=[s.decode() for s in (directory/'cmdline').read_bytes().split(b'\0') if s]
            if len(args)<7:continue
            rank,device=int(args[1]),int(args[2])
            if args[6]!=str(case/f'rank{rank}'):continue
            assert rank==device and 0<=rank<16 and device not in expected
            expected[device]=int(directory.name)
        except (OSError,ValueError):continue
    own=set(expected.values())
    with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(query,range(16)))
    for row in rows:
        row['foreign_pids']=sorted(set(row['pids'])-own)
        row['own_pid_present']=expected.get(row['device']) in row['pids']
        row['foreign_processes']=[]
        for pid in row['foreign_pids']:
            directory=Path('/proc')/str(pid)
            try:
                stat=(directory/'stat').read_text();parts=stat.rsplit(') ',1)[1].split()
                row['foreign_processes'].append({'pid':pid,'name':stat.split(' (',1)[1].rsplit(') ',1)[0],
                    'start':parts[19],'ppid':int(parts[1]),'executable_basename':(directory/'exe').resolve(strict=True).name})
            except OSError:row['foreign_processes'].append({'pid':pid,'exists':False})
    clean=len(expected)==16 and all(row['valid'] and not row['foreign_pids'] and row['own_pid_present'] for row in rows)
    result={'phase':phase,'clean':clean,'worker_count':len(expected),'devices':rows,
            'sample_start_epoch_ms':start,'sample_end_epoch_ms':round(time.time()*1000),
            'scope':'occupancy at batch boundaries; no exclusive hardware reservation'}
    (case/('occupancy-'+phase+'.json')).write_text(json.dumps(result))
    assert clean,'concurrent or unidentified NPU process at '+phase+'; discard measurement'
    return {key:result[key] for key in ('phase','clean','worker_count','sample_start_epoch_ms','sample_end_epoch_ms','scope')}


def clear_occupants(root,label):
    """Apply the user's cleanup authority only to revalidated occupying NPU PIDs."""
    import signal
    with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(query,range(16)))
    assert all(row['valid'] for row in rows),'unreadable device; no cleanup signals sent'
    def identity(pid):
        try:
            directory=Path('/proc')/str(pid);parts=(directory/'stat').read_text().rsplit(') ',1)[1].split()
            return (parts[19],str((directory/'exe').resolve(strict=True)))
        except FileNotFoundError:return None
    targets={pid:identity(pid) for row in rows for pid in row['pids']}
    targets={pid:value for pid,value in targets.items() if value and value[1]!=str(root/'dispatch-build/ubx_clock_calibrate')}
    if not targets:return
    journal=root/(label+'-cleanup.json')
    assert not journal.exists(),'cleanup journal exists; inspect before repeating effects'
    receipt=dict(authorization='user allowed cleanup of occupying tasks',phase='prepared',targets=targets,signals=[])
    def save():journal.write_text(json.dumps(receipt))
    def send(pid,number):
        current=identity(pid)
        if current is None:return
        assert current==targets[pid],'occupant identity changed; stop cleanup'
        try:os.kill(pid,number)
        except ProcessLookupError:return
        receipt['signals'].append(dict(pid=pid,signal=signal.Signals(number).name));save()
    save()
    try:
        for pid in targets:send(pid,signal.SIGTERM)
        deadline=time.monotonic()+5
        while any(identity(pid)==value for pid,value in targets.items()) and time.monotonic()<deadline:time.sleep(.2)
        for pid in targets:send(pid,signal.SIGKILL)
        receipt['phase']='signals_complete'
    except BaseException as error:
        receipt.update(phase='failed',error=type(error).__name__+': '+str(error));save();raise
    save()


def analyze_first_doorbell(events):
    """Match raw markers and spans per owner; retain nesting instead of summing parents."""
    from collections import defaultdict
    grouped=defaultdict(list)
    for event in events:
        if event.get('ph')=='X':grouped[event['pid'],event['tid']].append(event)
    labels=('urma_entry_check','urma_context_setup','urma_source_setup','urma_source_metadata',
            'urma_metadata_handoff','urma_metadata_write_issue','urma_owner_init','urma_owner_queue_load',
            'urma_owner_scratch_init','urma_owner_peer_table','urma_source_targets_issue','urma_source_targets_wait',
            'urma_source_descriptors','urma_source_ready','urma_source_publish_prepare','urma_source_publish_ready',
            'urma_source_first_progress','urma_owner_publications','urma_owner_collect','submit_window',
            'urma_first_wqe_encode','urma_first_sq_write_issue','urma_first_sq_write_wait',
            'urma_first_sq_head_publish','urma_nda_to_urma_entry')
    owners={(rank,core) for rank in range(16) for core in range(24) if core%6<5}
    entries=[]
    for key,spans in grouped.items():
        dbs=sorted((e for e in spans if e['name']=='urma_doorbell'),key=lambda e:e['ts'])
        if not dbs:continue
        assert key in owners
        first=dbs[0];at=first['ts']
        nda=[e for e in spans if e['name']=='doorbell' and e['ts']+e['dur']<=at]
        previous=max((e['ts']+e['dur'] for e in nda),default=None)
        detail=[]
        for e in spans:
            if e['name'] not in labels or e['ts']>at:continue
            if previous is not None and e['ts']+e['dur']<previous:continue
            detail.append(dict(name=e['name'],begin_us=e['ts'],end_us=e['ts']+e['dur'],duration_us=e['dur'],
                               before_first_db_us=max(0,min(at,e['ts']+e['dur'])-max(e['ts'],previous if previous is not None else e['ts'])),
                               count=e.get('args',{}).get('token')))
        names={e['name'] for e in detail}
        required=set(labels[:16])|{'urma_first_wqe_encode','urma_first_sq_write_issue','urma_first_sq_write_wait','urma_first_sq_head_publish'}
        assert required<=names,dict(rank=key[0],core=key[1],missing=sorted(required-names))
        entries.append(dict(rank=key[0],core=key[1],first_urma_db_us=at,last_nda_db_end_us=previous,
                            nda_to_urma_gap_us=at-previous if previous is not None else None,
                            first_wqes=first['args']['token'],spans=sorted(detail,key=lambda e:e['begin_us'])))
    assert {(e['rank'],e['core']) for e in entries}==owners
    # Every raw new begin/end must have exported a matching span on its track.
    pairs={start:start+1 for start in range(1764,1804,2)}
    for begin,end in pairs.items():
        assert sum(e.get('name')=='event_'+str(begin) for e in events)==sum(e.get('name')=='event_'+str(end) for e in events)
    first=min(entries,key=lambda e:e['first_urma_db_us']);matched=[e for e in entries if e['nda_to_urma_gap_us'] is not None]
    assert matched
    longest=max(matched,key=lambda e:e['nda_to_urma_gap_us'])
    def compact(e):return {k:v for k,v in e.items() if k!='spans'}
    summary=dict(time_reference='us relative to common calibrated clock_target; issue and Scalar observations only',
                 owner_count=len(entries),owners_with_nda=len(matched),first=compact(first),
                 gap_us=dict(min=min(e['nda_to_urma_gap_us'] for e in matched),median=statistics.median(e['nda_to_urma_gap_us'] for e in matched),max=longest['nda_to_urma_gap_us']),
                 first_core_stages=first['spans'],longest_gap_owner=compact(longest))
    return dict(summary=summary,owners=entries)


def main():
    config=json.loads(sys.argv[1]);assert config['host']=='root@90.90.93.79'
    bs=config['bs'];percent=config.get('rdma_percent',0 if bs==32 else 32.5)
    assert (bs,percent) in ((32,0),(512,0),(512,32.5))
    diagnostic=config.get('doorbell_profile',False);assert type(diagnostic) is bool
    revision=PROFILE_REVISION if diagnostic else REVISION
    assert config['revision']==revision and socket.gethostname()=='root-79'
    if diagnostic:assert (bs,percent,config.get('attempt',1))==(512,32.5,1)
    root=Path('/root/ubx-ep16-urma-'+revision[:12]);build=root/'dispatch-build'
    assert (root/'build-revision').read_text().strip()==revision
    assert (root/'build-status.txt').read_text().strip()=='complete 0'
    # The retained full build predates the build-mode marker. Bind its completed
    # revision and required full-suite artifacts rather than rewriting metadata.
    mode=root/'build-mode'
    assert not mode.exists() or mode.read_text().strip()=='full'
    assert (root/'build-tail-diagnostics').read_text().strip()=='ON','expected the inspected retained diagnostic build'
    sq_mode=root/'build-sq-diagnostics'
    assert not sq_mode.exists() or sq_mode.read_text().strip()=='OFF','unexpected SQ diagnostics'
    for name in ('ubx_dispatch_hardware_ep16','ubx_dispatch_ep16.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o','ubx_clock_calibrate'):
        assert (build/name).is_file(),'incomplete retained full-suite build'
    attempt=config.get('attempt',1);assert type(attempt) is int and attempt in ((1,2) if bs==32 or percent==0 else (1,))
    post_reboot=config.get('post_reboot',False);assert type(post_reboot) is bool
    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    if post_reboot:
        assert (bs,percent,attempt)==(512,32.5,1)
        assert boot_id==config['expected_boot_id'],'boot ID differs from the confirmed server79 reboot'
    label='bs32-full-nda0-urma-'+str(attempt) if bs==32 else 'bs512-full-nda32p5-urma-after-bs32-'+str(attempt)
    if bs==512 and percent==0:label='bs512-full-nda0-urma-bs512-control-'+str(attempt)
    if post_reboot:label='bs512-full-nda32p5-urma-post-reboot-'+str(attempt)
    if diagnostic:label='bs512-full-nda32p5-urma-first-doorbell-profile-capture-1'
    case=root/label
    assert not case.exists(),'case exists; inspect saved evidence, do not replay'
    if bs==32 and attempt==2:
        previous=root/'bs32-full-nda0-urma-1'
        receipt=json.loads((root/(previous.name+'-receipt.json')).read_text())
        assert receipt['phase']=='clock calibration' and not receipt['test_passed']
        assert not list(previous.glob('rank*/worker.log')),'previous dispatch launched; inspect before starting another batch'
    if bs==512 and percent==0 and attempt==2:
        previous=root/'bs512-full-nda0-urma-bs512-control-1'
        receipt=json.loads((root/(previous.name+'-receipt.json')).read_text())
        ownership=json.loads((previous/'occupancy-initialized.json').read_text())
        assert not receipt['test_passed'] and receipt['verified_rounds_per_rank']==[0]*16
        assert ownership['clean'] is False,'the first control reached a clean initialized gate; inspect before retry'
    route=Path(config['rootinfo']);assert route==Path('/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json') and route.is_file()
    clock=Path(config['clock_install']);assert str(clock).startswith('/root/ubx-')
    assert (clock/'include/tilexr_straggler.h').is_file()
    nics=[f'hrn5_{rank//2}' for rank in range(16)]
    assert all((Path('/sys/class/infiniband')/nic).exists() for nic in set(nics))
    if diagnostic:clear_occupants(root,case.name+'-before-calibration')
    idle(root,case.name+'-before-calibration')
    port=None
    for candidate in range(18000,46000,377):
        try:
            for offset in (0,23,42,64,214):
                with socket.socket() as sock:sock.bind(('0.0.0.0',candidate+offset))
            port=candidate;break
        except OSError:pass
    assert port is not None
    os.environ['TILEXR_UDMA_ROOTINFO_PATH']=str(route)
    group=['port_count:4','port_count:4','local_peer_xor:1','local_peer_xor:2','local_peer_xor:3']
    os.environ['TILEXR_UDMA_QP_ROUTE_SPEC']=','.join(group*4)
    os.environ['TILEXR_UDMA_USE_PEER_MEM']='0'
    if diagnostic:os.environ['UBX_EP16_CAPTURE_SOURCE_GAP']='1'
    else:os.environ.pop('UBX_EP16_CAPTURE_SOURCE_GAP',None)
    for key in ('UBX_EP16_NDA_LATE_OBSERVE','UBX_EP16_TASK_AUDIT','UBX_EP16_QP_AUDIT','UBX_EP16_QP_TIMEOUT_PROBE','UBX_EP16_FIRST_WARMUP_ONLY'):
        os.environ.pop(key,None)
    linked=subprocess.run(['ldd',str(build/'ubx_dispatch_hardware_ep16')],capture_output=True,text=True,timeout=15)
    libraries=[line.split()[2] for line in linked.stdout.splitlines() if line.strip().startswith('libtile-comm.so =>')]
    runtime_root=Path('/root/ubx-ep16-urma-'+REVISION[:12]) if diagnostic else root
    assert linked.returncode==0 and len(libraries)==1 and (runtime_root/'runtime-install').resolve() in Path(libraries[0]).resolve().parents
    provenance={'revision':revision,'cann_home':os.environ.get('ASCEND_HOME_PATH'),
                'build_mode':mode.read_text().strip() if mode.exists() else 'retained full-suite artifacts; no mode marker',
                'tail_diagnostics':True,'sq_diagnostics':False,
                'runtime_sha256':hashlib.sha256(Path(libraries[0]).read_bytes()).hexdigest(),
                'artifacts':{name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in
                    ('ubx_dispatch_hardware_ep16','ubx_dispatch_ep16.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o','ubx_clock_calibrate')}}
    if bs==512:
        reference_root=Path('/root/ubx-ep16-urma-'+REVISION[:12]) if diagnostic else root
        reference_case='bs512-full-nda32p5-urma-post-reboot-1' if diagnostic else 'bs32-full-nda0-urma-2'
        reference=json.loads((reference_root/(reference_case+'-receipt.json')).read_text())
        assert reference['test_passed'] and reference['verified_rounds_per_rank']==[60]*16
        if diagnostic:
            for key in ('cann_home','tail_diagnostics','sq_diagnostics','runtime_sha256'):
                assert provenance[key]==reference['provenance'][key],key+' changed since the passing batch'
            for name in ('ubx_dispatch_round_barrier.o','ubx_clock_wait.o','ubx_clock_calibrate'):
                assert provenance['artifacts'][name]==reference['provenance']['artifacts'][name],name+' changed'
        else:assert provenance==reference['provenance'],'artifacts or environment changed since the passing BS32 batch'
    hardware=root/'source/dispatch/dispatch-release/tests/hardware';sys.path.insert(0,str(hardware))
    import run_dispatch_ep16 as runner
    observations={};coordinator_errors=[];original_arrive=runner.Gate.arrive
    def arrive(gate,row):
        if row['phase'] in ('initialized','completed'):
            with gate.condition:
                state=gate.pending.get(row['sequence'])
                if state and len(state['nodes'])==15:
                    assert state['phase']==row['phase'] and gate.nodes==16
                    try:observations[row['phase']]=observe(case,build,row['phase'])
                    except Exception as exception:
                        path=case/('occupancy-'+row['phase']+'.json')
                        if path.exists():observations[row['phase']]=json.loads(path.read_text())
                        coordinator_errors.append({'phase':row['phase'],'error':type(exception).__name__+': '+str(exception)})
                        raise
        return original_arrive(gate,row)
    runner.Gate.arrive=arrive
    original_calibrate=runner.calibrate_local;phase='clock calibration'
    def calibrate(args,nics):
        nonlocal phase
        result=original_calibrate(args,nics)
        if diagnostic:clear_occupants(root,case.name+'-after-calibration')
        idle(root,case.name+'-after-calibration');phase='dispatch warmup and measured rounds';return result
    runner.calibrate_local=calibrate
    sys.argv=[str(hardware/'run_dispatch_ep16.py'),'--build',str(build),'--case-dir',str(root/'fixtures/ep16'),
              '--output',str(case),'--port',str(port),'--bs',str(bs),'--profile-mode','full','--warmup','10','--measured','50',
              '--clock-install',str(clock),'--rdma-two-hop-percent',str(percent),'--nics',*nics]
    error=None
    with (root/(case.name+'-controller.log')).open('x') as log,redirect_stdout(log),redirect_stderr(log):
        try:runner.main()
        except Exception as exc:error=type(exc).__name__+': '+str(exc);traceback.print_exc()
    counts=[];nda_logs=0;errors=[];invalid_records=[]
    for rank in range(16):
        directory=case/f'rank{rank}';records=directory/'rounds.jsonl';log=directory/'worker.log'
        rows,bad=round_records(records)
        if bad:invalid_records.append({'rank':rank,'lines':bad[:2]})
        counts.append(sum(row.get('verified') is True for row in rows))
        if log.exists():
            text=log.read_text(errors='replace');nda_logs+=text.count('RDMA selected ')
            hits=[line.strip()[:200] for line in text.splitlines() if re.search(r'507046|completion:|error|failed|timeout|mismatch|unsupported|invalid',line,re.I)]
            if hits:errors.append({'rank':rank,'errors':hits[-2:]})
    summary_path=case/'summary.json';summary=json.loads(summary_path.read_text()) if summary_path.exists() else None
    passed=error is None and bool(summary and summary.get('passed')) and not invalid_records
    stage_tokens=0 if bs<128 or percent==0 else ((bs+3)//4)*int(percent*2)//200
    result={'host':config['host'],'revision':revision,'doorbell_profile':diagnostic,'bs':bs,'ep_size':16,'attempt':attempt,'test_passed':passed,
            'boot_id':boot_id,'post_reboot':post_reboot,
            'phase':phase,'error':error,'warmup':10,'measured':50,'rdma_percent':percent,'nda_stage_tokens':stage_tokens,
            'nda_provider_selection_log_count':nda_logs,
            'backend':'URMA three-SGE source payload and MEM relay'+(' plus directed three-SGE NDA' if stage_tokens else ''),
            'verified_rounds_per_rank':counts,'worker_errors':errors[:4],'occupancy_observations':observations,
            'coordinator_errors':coordinator_errors,
            'worker_error_patterns':dict(Counter(message for row in errors for message in row['errors'])),
            'invalid_round_records':invalid_records,
            'evidence':str(case),'provenance':provenance,'fixed_wait_seconds':0}
    result['idle_prechecks']={}
    for label in ('before-calibration','after-calibration'):
        path=root/(case.name+'-'+label+'-idle-observations.json')
        if not path.exists():continue
        samples=json.loads(path.read_text());devices=[d for sample in samples for d in sample['devices']]
        processes=[p for d in devices for p in d['processes']]
        result['idle_prechecks'][label]={
            'samples':len(samples),'busy_devices_observed':sorted({d['device'] for d in devices if d['pids']}),
            'unreadable_devices_observed':sorted({d['device'] for d in devices if not d['valid']}),
            'process_names_observed':sorted({p['name'] for p in processes if p.get('exists')}),
            'exited_pid_observations':sum(not p['exists'] for p in processes),
            'this_calibrator_observations':sum(p.get('matches_this_calibrator',False) for p in processes)}
    if passed:
        assert counts==[60]*16
        assert nda_logs==0 if percent==0 else nda_logs>=16
        assert summary['clock_aligned'] and summary['round_end_barrier'] and summary['stage_details_enabled']
        assert (summary['bs'],summary['warmup'],summary['measured'],summary['rdma_two_hop_percent'])==(bs,10,50,percent)
        assert set(observations)=={'initialized','completed'} and all(row['clean'] for row in observations.values())
        scale=1e6/1e9;means=[]
        for rank in range(16):
            rows=[json.loads(line) for line in (case/f'rank{rank}/rounds.jsonl').read_text().splitlines()][10:]
            means.append(statistics.mean((max(end for _,end in row['cores'])-min(start for start,_ in row['cores']))*scale for row in rows))
        result['rank_mean_us']={'median':statistics.median(means),'min':min(means),'max':max(means)}
        result['round_rank_max_mean_us']=summary['round_rank_max_mean_us']
        result['round_rank_max_p95_us']=summary['round_rank_max_p95_us']
        trace=case/'dispatch.last.trace.json';data=trace.read_bytes()
        result.update(trace=str(trace),trace_sha256=hashlib.sha256(data).hexdigest(),event_count=summary['event_count'],route_sha256=summary['route_sha256'])
        if diagnostic:
            assert summary['route_sha256']==reference['route_sha256']
            result['analysis_complete']=False
            (root/(case.name+'-receipt.json')).write_text(json.dumps(result))
            analysis=analyze_first_doorbell(json.loads(data)['traceEvents'])
            (case/'first-doorbell-breakdown.json').write_text(json.dumps(analysis,indent=2))
            result['analysis_complete']=True
            result['first_doorbell_analysis']=analysis['summary']
            result['breakdown_sha256']=hashlib.sha256((case/'first-doorbell-breakdown.json').read_bytes()).hexdigest()
    (root/(case.name+'-receipt.json')).write_text(json.dumps(result))
    print(json.dumps(result,separators=(',',':')))
    return 0 if passed else 10


if __name__=='__main__':raise SystemExit(main())
