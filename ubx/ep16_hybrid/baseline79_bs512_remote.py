"""Run the unmodified ccfe746 EP16 BS512 baseline on server79 once."""
from contextlib import redirect_stdout,redirect_stderr
from pathlib import Path
import hashlib
import json
import math
import os
import re
import socket
import shutil
import statistics
import subprocess
import sys
import time
import traceback

BASE='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
MODEL_REVISION='3c7195b5fc8bc1584fcb05f891bc32d07e359dff'


def reusable_models(directory,now_ms):
    models=[]
    for rank in range(16):
        path=directory/f'local{rank}.model';words=path.read_text().split()
        assert len(words)==13 and words[:2]==['ubx-clock-v1',MODEL_REVISION]
        assert int(words[2])==rank and int(words[3])==2 and int(words[7])==1000000000
        assert int(words[8])>=20000000000 and int(words[9])>=4 and int(words[10])==20000000 and int(words[11])>0
        assert math.isfinite(float(words[5])) and math.isfinite(float(words[6])) and abs(float(words[6]))<.001
        age=now_ms-int(words[12]);assert age>=0,'saved model creation time is in the future'
        models.append((path,age))
    # Native worker Load rejects models older than 300 seconds. Leave 60 seconds
    # for initialization, retain the original model bytes and validate again there.
    return models if max(age for _,age in models)<=240000 else None


def read_rounds(path):
    valid=[];invalid=[]
    if path.is_file():
        for number,line in enumerate(path.read_text(errors='replace').splitlines(),1):
            try:valid.append(json.loads(line))
            except json.JSONDecodeError as error:
                invalid.append({'line':number,'characters':len(line),'error_pos':error.pos,'message':error.msg})
    return valid,invalid


def main():
    config=json.loads(sys.argv[1]);assert config['host']=='root@90.90.93.79' and config['bs']==512
    assert config['revision']==BASE and socket.gethostname()=='root-79'
    root=Path('/root/ubx-ep16-urma-'+BASE[:12]);build=root/'dispatch-build'
    attempt=config.get('attempt',1);assert type(attempt) is int and attempt in (1,2,3)
    case=root/('bs512-full-rdma31.5-server79-'+str(attempt))
    assert (root/'build-revision').read_text().strip()==BASE
    assert (root/'build-status.txt').read_text().strip()=='complete 0'
    assert not case.exists(),'case already exists; inspect saved results before replay'
    if attempt in (2,3):
        previous=root/('bs512-full-rdma31.5-server79-'+str(attempt-1))
        receipt=json.loads((root/(previous.name+'-receipt.json')).read_text())
        assert receipt['phase']=='clock calibration' and not receipt['test_passed']
        assert not list(previous.glob('rank*/worker.log')),'previous dispatch launched; inspect before another batch'
    clock=Path(config['clock_install']);assert str(clock).startswith('/root/ubx-')
    assert (clock/'include/tilexr_straggler.h').is_file()
    idle(root,case.name+'-before-calibration')
    linked=subprocess.run(['ldd',str(build/'ubx_dispatch_hardware_ep16')],capture_output=True,text=True,timeout=15)
    libraries=[line.split()[2] for line in linked.stdout.splitlines() if line.strip().startswith('libtile-comm.so =>')]
    assert linked.returncode==0 and len(libraries)==1 and (root/'runtime-install').resolve() in Path(libraries[0]).resolve().parents
    provenance={'revision':BASE,'cann_home':os.environ.get('ASCEND_HOME_PATH'),
        'runtime_sha256':hashlib.sha256(Path(libraries[0]).read_bytes()).hexdigest(),
        'artifacts':{name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in
            ('ubx_dispatch_hardware_ep16','ubx_dispatch_ep16.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o','ubx_clock_calibrate')}}
    nics=[f'hrn5_{rank//2}' for rank in range(16)]
    assert all((Path('/sys/class/infiniband')/nic).exists() for nic in set(nics))
    port=None
    for candidate in range(18000,46000,377):
        try:
            for offset in (0,23,42,64,214):
                with socket.socket() as probe:probe.bind(('0.0.0.0',candidate+offset))
            port=candidate;break
        except OSError:pass
    assert port is not None
    for key in ('UBX_EP16_NDA_LATE_OBSERVE','UBX_EP16_TASK_AUDIT','UBX_EP16_QP_AUDIT','UBX_EP16_QP_TIMEOUT_PROBE',
                'UBX_EP16_FIRST_WARMUP_ONLY','TILEXR_UDMA_ROOTINFO_PATH','TILEXR_UDMA_QP_ROUTE_SPEC','TILEXR_UDMA_USE_PEER_MEM'):
        os.environ.pop(key,None)
    hardware=root/'source/dispatch/dispatch-release/tests/hardware';sys.path.insert(0,str(hardware))
    import run_dispatch_ep16 as runner
    observations={};original_arrive=runner.Gate.arrive
    def arrive(gate,row):
        if row['phase'] in ('initialized','completed'):
            with gate.condition:
                state=gate.pending.get(row['sequence'])
                if state and len(state['nodes'])==15:
                    assert state['phase']==row['phase'] and gate.nodes==16
                    observations[row['phase']]=observe(case,build,row['phase'])
        return original_arrive(gate,row)
    runner.Gate.arrive=arrive
    original_calibrate=runner.calibrate_local;phase='clock calibration';calibration={'mode':'fresh'}
    def calibrate(args,nics):
        nonlocal phase
        models=reusable_models(previous/'clock-calibration',round(time.time()*1000)) if attempt==3 else None
        if models is not None:
            directory=case/'clock-calibration';directory.mkdir()
            hashes={}
            for source,age in models:
                target=directory/source.name;shutil.copy2(source,target)
                hashes[source.name]=hashlib.sha256(source.read_bytes()).hexdigest()
                assert hashlib.sha256(target.read_bytes()).hexdigest()==hashes[source.name]
            args.clock_models=directory;args.clock_kernel=build/'ubx_clock_wait.o';result=None
            calibration.update(mode='reused_saved_models',reference_case=previous.name,
                               maximum_age_ms_at_copy=max(age for _,age in models),sha256=hashes,
                               reference_run_had_external_occupancy=True)
        else:
            if attempt==3:calibration['mode']='fresh_after_saved_models_expired'
            result=original_calibrate(args,nics)
        idle(root,case.name+'-after-calibration')
        phase='dispatch warmup and measured rounds';return result
    runner.calibrate_local=calibrate
    sys.argv=[str(hardware/'run_dispatch_ep16.py'),'--build',str(build),'--case-dir',str(root/'fixtures/ep16'),
        '--output',str(case),'--port',str(port),'--bs','512','--profile-mode','full','--warmup','10','--measured','50',
        '--clock-install',str(clock),'--rdma-two-hop-percent','31.5','--nics',*nics]
    error=None
    with (root/(case.name+'-controller.log')).open('x') as log,redirect_stdout(log),redirect_stderr(log):
        try:runner.main()
        except Exception as exception:error=type(exception).__name__+': '+str(exception);traceback.print_exc()
    counts=[];invalid=[];worker_errors=[];nda_selections=0;rank_rows=[]
    for rank in range(16):
        directory=case/f'rank{rank}';rows,bad=read_rounds(directory/'rounds.jsonl');rank_rows.append(rows)
        counts.append(sum(row.get('verified') is True for row in rows))
        if bad:invalid.append({'rank':rank,'lines':bad[:2]})
        log=directory/'worker.log'
        if log.exists():
            text=log.read_text(errors='replace');nda_selections+=text.count('RDMA selected ')
            hits=[line.strip()[:220] for line in text.splitlines() if re.search(r'error|failed|timeout|mismatch|unsupported|invalid',line,re.I)]
            if hits:worker_errors.append({'rank':rank,'errors':hits[-2:]})
    summary_path=case/'summary.json';summary=json.loads(summary_path.read_text()) if summary_path.exists() else None
    passed=error is None and bool(summary and summary.get('passed')) and not invalid
    result={'host':config['host'],'revision':BASE,'bs':512,'ep_size':16,'attempt':attempt,'test_passed':passed,'phase':phase,'error':error,
        'warmup':10,'measured':50,'rdma_percent':31.5,'rdma_sge_count':1,'rdma_packet_bytes':4096,
        'backend':'baseline MEM forwarding and directed RDMA/NDA','verified_rounds_per_rank':counts,
        'invalid_round_records':invalid,'worker_errors':worker_errors[:4],'nda_provider_selection_log_count':nda_selections,
        'clock_models':len(list((case/'clock-calibration').glob('local*.model'))),
        'occupancy_observations':observations,'provenance':provenance,'calibration':calibration,'evidence':str(case),'fixed_wait_seconds':0}
    if passed:
        assert counts==[60]*16 and nda_selections>=16
        assert summary['clock_aligned'] and summary['round_end_barrier'] and summary['stage_details_enabled']
        assert (summary['bs'],summary['warmup'],summary['measured'],summary['rdma_two_hop_percent'])==(512,10,50,31.5)
        assert set(observations)=={'initialized','completed'} and all(row['clean'] for row in observations.values())
        means=[statistics.mean((max(end for _,end in row['cores'])-min(start for start,_ in row['cores']))/1000 for row in rows[10:]) for rows in rank_rows]
        result['rank_mean_us']={'median':statistics.median(means),'min':min(means),'max':max(means)}
        result['round_rank_max_mean_us']=summary['round_rank_max_mean_us'];result['round_rank_max_p95_us']=summary['round_rank_max_p95_us']
        trace=case/'dispatch.last.trace.json';result.update(trace=str(trace),trace_sha256=hashlib.sha256(trace.read_bytes()).hexdigest(),route_sha256=summary['route_sha256'])
    (root/(case.name+'-receipt.json')).write_text(json.dumps(result))
    print(json.dumps(result,separators=(',',':')))
    return 0 if passed else 10


if __name__=='__main__':raise SystemExit(main())
