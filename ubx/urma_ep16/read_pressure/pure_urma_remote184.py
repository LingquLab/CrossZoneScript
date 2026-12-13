"""Run and validate a pure-URMA four-mode batch on server184; preserve bounded evidence."""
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

REVISION='810350bb2a90942367ef116f136ea47e49e39cf5'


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


def main():
    config=json.loads(sys.argv[1])
    assert config['host']=='root@90.90.93.184' and socket.gethostname()=='root-184'
    assert config['revision']==REVISION
    mode=config['mode'];assert mode in ('control','scan-only','receiver-scan','both-scan')
    trial=config['trial'];assert isinstance(trial,int) and trial>0
    label=f'bs512-pure-urma-{mode}-trial{trial}'
    root=Path('/root/ubx-ep16-urma-'+REVISION[:12]);build=root/'dispatch-build';case=root/label
    assert (root/'build-revision').read_text().strip()==REVISION
    assert (root/'build-status.txt').read_text().strip()=='complete 0'
    assert (root/'build-cq-observer-diagnostics').read_text().strip()=='ON'
    boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    assert not case.exists()
    idle(root,label+'-before-calibration')
    port=None
    for candidate in range(18000,46000,377):
        try:
            for offset in (0,23,42,64,214):
                with socket.socket() as sock:sock.bind(('0.0.0.0',candidate+offset))
            port=candidate;break
        except OSError:pass
    assert port is not None
    route=Path('/root/ubx-ep16-urma-11ef6f3eb3a9/sgl-probe-topology/same_zone_across_4p-rootinfo.json');assert route.is_file()
    clock=Path('/root/ubx-ep32-source-00ed054.iNcRKRtv/clock-install')
    assert (clock/'include/tilexr_straggler.h').is_file()
    nics=[f'hrn5_{rank//2}' for rank in range(16)]
    os.environ['TILEXR_UDMA_ROOTINFO_PATH']=str(route)
    os.environ['TILEXR_UDMA_QP_ROUTE_SPEC']=','.join((['port_count:4']*3+['local_peer_xor:1','local_peer_xor:2','local_peer_xor:3'])*4)
    os.environ['TILEXR_UDMA_USE_PEER_MEM']='0'
    os.environ.pop('UBX_EP16_CAPTURE_SOURCE_GAP',None)
    for key in ('UBX_EP16_NDA_LATE_OBSERVE','UBX_EP16_TASK_AUDIT','UBX_EP16_QP_AUDIT','UBX_EP16_QP_TIMEOUT_PROBE','UBX_EP16_FIRST_WARMUP_ONLY'):
        os.environ.pop(key,None)
    hardware=root/'source/dispatch/dispatch-release/tests/hardware';sys.path.insert(0,str(hardware))
    import run_dispatch_ep16 as runner
    observations={};original_arrive=runner.Gate.arrive
    def arrive(gate,row):
        if row['phase'] in ('initialized','completed'):
            with gate.condition:
                state=gate.pending.get(row['sequence'])
                if state and len(state['nodes'])==15:
                    observations[row['phase']]=observe(case,build,row['phase'])
        return original_arrive(gate,row)
    runner.Gate.arrive=arrive
    original_calibrate=runner.calibrate_local;phase='clock calibration'
    def calibrate(args,nics):
        nonlocal phase
        result=original_calibrate(args,nics)
        idle(root,label+'-after-calibration');phase='dispatch warmup and measured rounds'
        return result
    runner.calibrate_local=calibrate
    sys.argv=[str(hardware/'run_dispatch_ep16.py'),'--build',str(build),'--case-dir',str(root/'fixtures/ep16'),
              '--output',str(case),'--port',str(port),'--bs','512','--profile-mode','full','--warmup','10','--measured','50',
              '--clock-install',str(clock),'--rdma-two-hop-percent','0','--urma-relay-quiet-us','0',
              '--urma-receiver-quiet-us','0','--urma-cq-observer-mode',mode,'--nics',*nics]
    error=None
    with (root/(label+'-controller.log')).open('x') as log,redirect_stdout(log),redirect_stderr(log):
        try:runner.main()
        except Exception as exc:error=type(exc).__name__+': '+str(exc);traceback.print_exc()
    counts=[];errors=[];invalid=[];observer_invalid=[];scan_totals=[];scan_remaining=[];cq_gaps=[]
    for rank in range(16):
        directory=case/f'rank{rank}'
        rows,bad=round_records(directory/'rounds.jsonl')
        counts.append(sum(row.get('verified') is True for row in rows))
        if bad:invalid.append(dict(rank=rank,lines=bad[:2]))
        for row in rows:
            assert row.get('urma_early_cq_diagnostics') is False
            assert row['urma_relay_quiet_us']==0 and row['urma_receiver_quiet_us']==0
            assert row['cq_observer']['mode']==mode
            assert row['validation_scope']=='transport-diagnostic'
            assert all(q['observer_aiv']==q['queue']+24 and q['sender_aiv']==q['queue'] for q in row['cq_observer']['queues'])
        if rows:
            model=json.loads((directory/'clock.json').read_text())
            scale=(1+float(model['rate']))/float(model['frequency'])*1e6
            for row in rows[10:60]:
                cq_gaps.extend(q['max_poll_gap_cycles']*scale for q in row['cq_observer']['queues'])
                scans=row['cq_observer']['receiver_scans']
                assert len(scans)==(32 if mode in ('receiver-scan','both-scan') else 0)
                scan_totals.extend(s['total'] for s in scans)
                scan_remaining.extend(s['remaining'] for s in scans)
        rejected=[row['round'] for row in rows if not row['cq_observer']['valid']]
        if rejected:observer_invalid.append(dict(rank=rank,rounds=rejected))
        log=directory/'worker.log'
        if log.is_file():
            hits=[line.strip()[:220] for line in log.read_text(errors='replace').splitlines() if re.search('error|failed|timeout|mismatch|invalid',line,re.I)]
            if hits:errors.append(dict(rank=rank,errors=hits[-2:]))
    summary_path=case/'summary.json';summary=json.loads(summary_path.read_text()) if summary_path.is_file() else None
    passed=error is None and bool(summary and summary.get('passed')) and counts==[60]*16 and not invalid
    result=dict(host=config['host'],revision=REVISION,bs=512,rdma_percent=0,warmup=10,measured=50,
                boot_id=boot,phase=phase,test_passed=passed,error=error,relay_quiet_us=0,receiver_quiet_us=0,
                cq_observer_mode=mode,verified_rounds_per_rank=counts,worker_errors=errors,
                invalid_round_records=invalid,observer_invalid_rounds=observer_invalid,
                occupancy_observations=observations,evidence=str(case))
    if summary:
        result.update({key:summary[key] for key in ('cq_observer_valid','cq_observer_rank_GB_per_s',
                     'cq_observer_first_poll_complete_queues','round_rank_max_mean_us','round_rank_max_p95_us')})
    if cq_gaps:
        result['cq_poll_gap_us']=dict(mean=statistics.mean(cq_gaps),max=max(cq_gaps))
    if scan_totals:
        result['receiver_scan']=dict(core_round_samples=len(scan_totals),total_slots=sum(scan_totals),remaining=sum(scan_remaining))
    if passed:
        assert all(x['clean'] for x in observations.values()) and len(observations)==2
        rates=summary['cq_observer_rank_GB_per_s'];assert len(rates)==16 and all(x and x>0 for x in rates)
        result['cq_observer_bandwidth']=dict(mean=statistics.mean(rates),median=statistics.median(rates),min=min(rates),max=max(rates),unit='GB/s')
        result['trace']=str(case/'dispatch.last.trace.json')
    (root/(label+'-receipt.json')).write_text(json.dumps(result))
    wire=json.dumps(result,separators=(',',':'));assert len(wire.encode())<24000
    print(wire)
    return 0 if passed else 10

if __name__=='__main__':raise SystemExit(main())
