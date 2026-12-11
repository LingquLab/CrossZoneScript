"""Run exactly one retained BS512 baseline batch, preserving its code and artifacts."""
from contextlib import redirect_stdout, redirect_stderr
from concurrent.futures import ThreadPoolExecutor
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import traceback

REVISION='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'


def occupants(device):
    import subprocess
    result=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
    assert result.returncode==0 and re.search(rf'NPU ID\s*:\s*{device}\b',result.stdout)
    pids={int(pid) for pid in re.findall(r'Process id\s*:\s*(\d+)',result.stdout,re.I)}
    assert pids or 'No process in device' in result.stdout,'unrecognized occupancy'
    return pids


def idle():
    deadline=time.monotonic()+30;empty=0
    while empty<2:
        with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(occupants,range(16)))
        if any(rows):
            empty=0
            assert time.monotonic()<deadline,'devices occupied; baseline was not launched'
            time.sleep(2)
        else:empty+=1;time.sleep(.5)


def nic_counters(case,label,nics):
    def read(nic):
        root=Path('/sys/class/infiniband')/nic
        names={p.name for p in (root/'device/net').glob('*')}
        for path in (root/'ports/1/gid_attrs/ndevs').glob('*'):
            try:name=path.read_text().strip()
            except OSError:continue
            if name:names.add(name)
        assert len(names)==1,'expected one netdev per requested NIC'
        netdev=names.pop();assert re.fullmatch('[A-Za-z0-9_.:-]{1,64}',netdev)
        result=subprocess.run(['ethtool','-S',netdev],capture_output=True,text=True,timeout=15)
        assert result.returncode==0,'NIC statistics query failed: '+nic
        values={}
        for line in result.stdout.splitlines():
            match=re.fullmatch(r'\s*([^:]+):\s*(\d+)\s*',line)
            if match:values[match[1].strip()]=int(match[2])
        assert values,'NIC statistics returned no counters'
        return nic,{'netdev':netdev,'values':values}
    with ThreadPoolExecutor(max_workers=8) as pool:rows=dict(pool.map(read,sorted(set(nics))))
    (case/('nic-'+label+'.json')).write_text(json.dumps(rows))
    return rows


def main():
    config=json.loads(sys.argv[1]);host=config['host']
    assert host in ('root@90.90.93.188','root@90.90.93.184')
    ROOT=Path(config['root']);CLOCK=Path(config['clock_install'])
    BUILD=Path(config.get('build',str(ROOT/'dispatch-build')))
    attempt=int(config['attempt']);assert 1<=attempt<=99
    assert ROOT.name in ('ubx-ep16-hybrid-ccfe74629aad','ubx-ep16-urma-ccfe74629aad')
    CASE=ROOT/f'bs512-full-rdma31.5-{attempt}'
    assert (ROOT/'build-revision').read_text().strip()==REVISION
    assert (ROOT/'build-status.txt').read_text().strip()=='complete 0'
    provenance=None
    if config.get('private_provider_revision'):
        assert host=='root@90.90.93.188' and attempt in (13,14)
        assert BUILD==Path('/root/ubx-ep16-urma-3cd06b0f40d2/baseline-host-build')
        provenance=json.loads((BUILD/'baseline-host-provenance.json').read_text())
        assert provenance['private_provider_revision']==config['private_provider_revision']
        assert provenance['baseline_revision']==REVISION
    elif config.get('task_audit_revision'):
        assert host=='root@90.90.93.184'
        assert (config['task_audit_revision'],attempt) in (
            ('b299cc8a9e0bb0a1ac936e504794dab22f64adbd',2),
            ('5577b76027980fce523ee868e2221e62aed6a1be',3),
            ('44fd4add3bed52f91c7ef5206e0ea8efbccb60db',4),
            ('44fd4add3bed52f91c7ef5206e0ea8efbccb60db',5),
            ('f74342cefbf62a21b4585dac83630189da4028d6',6),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',7),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',8),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',9),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',10),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',11),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',12),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',13),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',14))
        if attempt in (13,14):
            assert config.get('occupancy_guard') is True and 'path_warmup' in config
        assert BUILD==Path('/root/ubx-ep16-task-audit-'+config['task_audit_revision'][:12]+'/host-build')
        provenance=json.loads((BUILD/'baseline-host-provenance.json').read_text())
        assert provenance['task_audit_revision']==config['task_audit_revision']
        assert provenance['baseline_revision']==REVISION
    if provenance:
        for name,digest in provenance['retained_artifacts'].items():
            assert hashlib.sha256((BUILD/name).read_bytes()).hexdigest()==digest
            assert hashlib.sha256((ROOT/'dispatch-build'/name).read_bytes()).hexdigest()==digest
        assert hashlib.sha256((BUILD/'ubx_dispatch_hardware_ep16').read_bytes()).hexdigest()==provenance['host_sha256']
        assert os.access(BUILD/'ubx_clock_calibrate',os.X_OK),'copied clock calibrator is not executable'
    else:assert BUILD==ROOT/'dispatch-build'
    runtime_revision=config.get('runtime_revision')
    if runtime_revision:
        import subprocess
        runtime_root=Path(config['runtime_root'])
        assert runtime_root.name=='ubx-ep16-urma-'+runtime_revision[:12]
        assert (runtime_root/'build-revision').read_text().strip()==runtime_revision
        assert (runtime_root/'build-status.txt').read_text().strip()=='complete 0'
        assert (runtime_root/'build-mode').read_text().strip()=='runtime'
        linked=subprocess.run(['ldd',str(ROOT/'dispatch-build/ubx_dispatch_hardware_ep16')],
                              capture_output=True,text=True,timeout=15)
        assert linked.returncode==0,'cannot resolve baseline worker libraries'
        libraries=[line.split()[2] for line in linked.stdout.splitlines()
                   if line.strip().startswith('libtile-comm.so =>') and len(line.split())>=3]
        assert (len(libraries)==1 and runtime_root.resolve() in Path(libraries[0]).resolve().parents), \
            'baseline worker did not resolve the compatible runtime'
    assert not CASE.exists(),'result directory already exists; do not replay'
    idle()
    cooldown=None
    if 'path_warmup' in config:
        assert (attempt,config['path_warmup']) in ((11,True),(12,False),(13,True),(14,False))
        previous=ROOT/('bs512-full-rdma31.5-'+str(attempt-1)+'-receipt.json')
        if attempt==13:
            previous=ROOT/'bs512-path-control-cleanup.json'
            cleanup=json.loads(previous.read_text())
            assert cleanup['cleanup_completed'] and cleanup['phase']=='complete' and cleanup['ready']
        assert previous.is_file(),'missing preceding-run completion evidence'
        reference_time=previous.stat().st_mtime;waiting_started=time.monotonic()
        while time.time()-reference_time<360:
            remaining=360-(time.time()-reference_time)
            assert time.monotonic()-waiting_started<370,'cooldown clock did not advance as expected'
            time.sleep(max(0,min(30,remaining)))
        idle()
        cooldown={'minimum_seconds_since_previous_receipt':360,'reference_attempt':attempt-1 if attempt!=13 else None,
                  'reference':'authorized cleanup' if attempt==13 else 'previous case receipt',
                  'waited_seconds':round(time.monotonic()-waiting_started,3),
                  'age_before_calibration_seconds':round(time.time()-reference_time,3)}
    pci_order=['0000:05:00.0','0000:35:00.0','0000:a5:00.0','0000:d5:00.0',
               '0001:05:00.0','0001:35:00.0','0001:a5:00.0','0001:d5:00.0']
    by_pci={(p/'device').resolve().name.lower():p.name for p in Path('/sys/class/infiniband').iterdir()}
    nics=[by_pci[pci_order[rank//2]] for rank in range(16)]
    port=None
    for candidate in range(18000,46000,377):
        try:
            for offset in (0,23,42,64,214):
                with socket.socket() as sock:sock.bind(('0.0.0.0',candidate+offset))
            port=candidate;break
        except OSError:pass
    assert port is not None
    hardware=ROOT/'source/dispatch/dispatch-release/tests/hardware'
    sys.path.insert(0,str(hardware))
    import run_dispatch_ep16 as runner
    if 'path_warmup' in config:
        original_arrive=runner.Gate.arrive
        def arrive_with_path_warmup(gate,row):
            if row['phase'] in ('initialized','round0_snapshot_captured'):
                with gate.condition:
                    state=gate.pending.get(row['sequence'])
                    if state and len(state['nodes'])==15:
                        assert state['phase']==row['phase'] and gate.nodes==16
                        if config.get('occupancy_guard'):
                            observe_ep16_occupancy(CASE,row['phase'])
                        if row['phase']!='initialized':
                            return original_arrive(gate,row)
                        if config['path_warmup']:
                            warm_ep16_paths(CASE,nics)
                        else:
                            reference_attempt=attempt-1
                            reference=json.loads((ROOT/('bs512-full-rdma31.5-'+str(reference_attempt))/'path-warmup.json').read_text())
                            assert reference['successful_paths']==24 and 0<reference['elapsed_ms']<30000
                            started=time.monotonic();time.sleep(reference['elapsed_ms']/1000)
                            (CASE/'path-warmup.json').write_text(json.dumps({'enabled':False,
                                'control_delay_ms':reference['elapsed_ms'],
                                'actual_delay_ms':round((time.monotonic()-started)*1000,3),
                                'reference_attempt':reference_attempt,'scope':'same Host delay without sending warmup probes'}))
            return original_arrive(gate,row)
        runner.Gate.arrive=arrive_with_path_warmup
    original=runner.calibrate_local
    phase='clock calibration'
    before_counters=None
    def calibrate(args,nics):
        nonlocal phase,before_counters
        result=original(args,nics)
        idle()
        if config.get('capture_nic_counters'):
            assert host=='root@90.90.93.184' and attempt in (5,6,7,8,9,10,11,12,13,14)
            before_counters=nic_counters(CASE,'before-dispatch',nics)
        phase='dispatch warmup and measured rounds'
        return result
    runner.calibrate_local=calibrate
    os.environ.pop('UBX_EP16_NDA_LATE_OBSERVE',None)
    if config.get('task_audit_revision'):os.environ['UBX_EP16_TASK_AUDIT']='1'
    else:os.environ.pop('UBX_EP16_TASK_AUDIT',None)
    if config.get('query_qp_attributes'):
        assert host=='root@90.90.93.184' and attempt in (6,7,8,9,10,11,12,13,14)
        os.environ['UBX_EP16_QP_AUDIT']='1'
    else:os.environ.pop('UBX_EP16_QP_AUDIT',None)
    for name in ('UBX_EP16_QP_TIMEOUT_PROBE','UBX_EP16_FIRST_WARMUP_ONLY'):
        os.environ.pop(name,None)
    if 'qp_timeout_probe' in config:
        assert (attempt,config['qp_timeout_probe']) in ((7,18),(8,19),(9,19),(10,18),(11,18),(12,18),(13,18),(14,18))
        assert config.get('query_qp_attributes') and config.get('task_audit_revision')=='66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47'
        os.environ['UBX_EP16_QP_TIMEOUT_PROBE']=str(config['qp_timeout_probe'])
        os.environ['UBX_EP16_FIRST_WARMUP_ONLY']='1'
    sys.argv=[str(hardware/'run_dispatch_ep16.py'),'--build',str(BUILD),
              '--case-dir',str(ROOT/'fixtures/ep16'),'--output',str(CASE),'--port',str(port),
              '--bs','512','--profile-mode','full','--warmup','10','--measured','50',
              '--clock-install',str(CLOCK),'--rdma-two-hop-percent','31.5','--nics',*nics]
    log=ROOT/(CASE.name+'-controller.log');error=None
    with log.open('x') as stream,redirect_stdout(stream),redirect_stderr(stream):
        try:runner.main()
        except Exception as exc:error=type(exc).__name__+': '+str(exc);traceback.print_exc()
    patterns=collections.Counter();verified=[]
    for rank in range(16):
        directory=CASE/f'rank{rank}';worker=directory/'worker.log';records=directory/'rounds.jsonl'
        if worker.exists():
            hits=[line.strip()[:240] for line in worker.read_text(errors='replace').splitlines()
                  if re.search(r'error|failed|timeout|mismatch|unsupported|invalid|open EP16 NDA provider',line,re.I)]
            patterns.update(hits[-2:])
        verified.append(sum(bool(json.loads(line).get('verified')) for line in records.read_text().splitlines()) if records.exists() else 0)
    summary_path=CASE/'summary.json';summary=json.loads(summary_path.read_text()) if summary_path.exists() else None
    passed=error is None and bool(summary and summary.get('passed'))
    if passed:
        assert summary['clock_aligned'] and summary['round_end_barrier'] and summary['stage_details_enabled']
        assert (summary['bs'],summary['warmup'],summary['measured'],summary['rdma_two_hop_percent'])==(512,10,50,31.5)
        assert verified==[60]*16
    result={'revision':REVISION,'host':host,'bs':512,'rdma_percent':31.5,
            'compat_runtime_revision':runtime_revision,
            'warmup':10,'measured':50,'test_passed':passed,'phase':phase,'error':error,
            'verified_rounds_per_rank':verified,'worker_error_patterns':list(patterns)[:5],
            'clock_models':len(list((CASE/'clock-calibration').glob('local*.model'))),'evidence':str(CASE),
            'kernel_sha256':hashlib.sha256((BUILD/'ubx_dispatch_ep16.o').read_bytes()).hexdigest()}
    result['host_sha256']=hashlib.sha256((BUILD/'ubx_dispatch_hardware_ep16').read_bytes()).hexdigest()
    if 'qp_timeout_probe' in config:
        result.update(diagnostic_only=True,qp_timeout_probe=config['qp_timeout_probe'],first_warmup_only=True)
    if cooldown is not None:
        result['cooldown']=cooldown;result['path_warmup_enabled']=config['path_warmup']
    if config.get('occupancy_guard'):result['occupancy_guard_enabled']=True
    if provenance:result['task_audit_provenance' if config.get('task_audit_revision') else 'private_provider_provenance']=provenance
    if before_counters is not None:
        after=nic_counters(CASE,'after-dispatch',nics)
        deltas={}
        for nic,row in before_counters.items():
            for name,value in row['values'].items():
                current=after[nic]['values'].get(name)
                if current is not None and current!=value:deltas[nic+'/'+name]=current-value
        relevant=re.compile(r'rdma|roce|retry|retrans|nack|timeout|doorbell|drop|discard|rnr|ecn|cnp|pfc|pause|error|cq_|qp_',re.I)
        selected={key:value for key,value in deltas.items() if relevant.search(key)}
        (CASE/'nic-counter-deltas.json').write_text(json.dumps(deltas))
        result['nic_counter_delta_count']=len(deltas)
        result['nic_relevant_delta_count']=len(selected)
        result['nic_relevant_deltas']=dict(list(selected.items())[:24])
        result['nic_other_delta_examples']=dict([(key,value) for key,value in deltas.items() if key not in selected][:12])
        result['nic_readable_counter_count']=sum(len(row['values']) for row in before_counters.values())
    if runtime_revision:
        result['runtime_loader_resolution']=libraries[0]
        result['runtime_sha256']=hashlib.sha256(Path(libraries[0]).read_bytes()).hexdigest()
    if summary:
        result['timing']={k:summary.get(k) for k in ('rank_mean_us','round_rank_max_mean_us','round_rank_max_p95_us')}
    (ROOT/(CASE.name+'-receipt.json')).write_text(json.dumps(result))
    print(json.dumps(result,separators=(',',':')))
    return 0 if passed else 10


if __name__=='__main__':raise SystemExit(main())
