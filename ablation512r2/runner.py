#!/usr/bin/env python3
"""Card-1-only ablation runner. Receipts forbid replay after unknown effects."""
import datetime
import fcntl
import hashlib
import importlib.util
import json
import math
import os
import pathlib
import re
import shutil
import socket
import statistics
import struct
import subprocess
import sys
import time
from gate import inventory

P = pathlib.Path(__file__).resolve().parent

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def save(p, value):
    p.write_text(json.dumps(value, indent=2, ensure_ascii=True) + '\n')

def proof():
    a = json.loads((P / 'execution-provenance.json').read_text())
    for k, v in a['files'].items():
        assert sha(P / k) == v, 'Changed execution file: ' + k
    for k, v in a['external_inputs'].items():
        assert sha(pathlib.Path(k)) == v, 'Changed external input: ' + k
    elf=json.loads((P/'FINAL_ELF_CHECK.json').read_text())
    assert elf['sha256']==sha(P/'kernel.bin')==a['files']['kernel.bin']
    assert elf['args']==[32,56,16] and elf['required_launch_dynamic_bytes']==0
    assert elf['launch_sm_desc_is_null'] is True and elf['main_mode_offset']==52
    assert elf['ub_bytes']['ablation_prepare']==0 and 65536<=elf['ub_bytes']['ablation_main']<=262144
    return a


def module():
    spec = importlib.util.spec_from_file_location('ablation_report', P / 'tests/sdma/benchmark/issue32_ablation/summarize.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

def gate(tag, stage):
    started = time.time()
    r = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=25)
    snap = 'gate-%d' % time.time_ns()
    for suffix, text in (('stdout', r.stdout), ('stderr', r.stderr)):
        (P / (snap + '.' + suffix + '.log')).write_text(text)
    g = inventory(r.stdout, r.returncode)
    g.update(query_started_epoch=started, query_completed_epoch=time.time(),
             local_time=datetime.datetime.now().astimezone().isoformat(), probe_exit_rc=r.returncode,
             pending_case=tag, stage=stage,
             stdout_file=snap + '.stdout.log', stderr_file=snap + '.stderr.log',
             stdout_sha256=sha(P / (snap + '.stdout.log')), stderr_sha256=sha(P / (snap + '.stderr.log')))
    save(P / (snap + '.json'), g)
    # Full per-card evidence remains in the immutable snapshot; bound bridge output.
    print(json.dumps(dict(gate_snapshot=snap + '.json', selected_device=1,
        selected_state=g['selected_state'], idle_devices=g['idle_devices'],
        indeterminate_devices=g['indeterminate_devices'],
        process_counts=[len(x['processes']) for x in g['cards']],
        hbm=[x['hbm'] for x in g['cards']], query_completed_epoch=g['query_completed_epoch'])), flush=True)
    if g['selected_state'] != 'idle':
        a = dict(state='WAITING_BUSY_OR_INDETERMINATE', stage=stage, pending_case=tag,
                 next_check_epoch=time.time() + 300, latest_gate_snapshot=snap + '.json',
                 no_device_work_launched_for_pending_case=True,
                 completed_cases=len(list(P.glob('*.validated.json'))))
        save(P / 'wait-state.json', a)
        print(json.dumps(a), flush=True)
        return None
    return snap + '.json'

def launch(tag, stage, argv, env=None):
    receipt = P / (tag + '.exit.json')
    if receipt.exists():
        assert json.loads(receipt.read_text())['exit_code'] == 0, 'Previous failure: stop'
        return True
    assert not (P / (tag + '.command.json')).exists(), 'Unknown prior effects; inspect before replay'
    pr = proof()
    snapshot = gate(tag, stage)
    if snapshot is None:
        return False
    save(P / (tag + '.command.json'), dict(argv=argv, stage=stage, gate=snapshot,
         execution_files=pr['files'], calibration_sha256=sha(P / 'CLOCK_CALIBRATION.json') if env else None))
    with (P / (tag + '.log')).open('w') as f:
        try:
            r = subprocess.run(argv, cwd=P, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=240)
            rc = r.returncode
        except subprocess.TimeoutExpired:
            rc = 124
    save(receipt, dict(exit_code=rc, finished_epoch=time.time()))
    if rc:
        failure = dict(stage=stage, case=tag, exit_code=rc, later_cases_stopped=True,
                       bounded_tail=(P / (tag + '.log')).read_text(errors='replace').splitlines()[-6:])
        raw=P/(tag+'.all-results.raw')
        if raw.is_file() and raw.stat().st_size==8192:
            words=struct.unpack('<32Q',raw.read_bytes()[:256])
            failure['first_timing_fields']=dict(zip('start firstEnd lastIssue end issueSpans wait markerSpans fullSpans'.split(),words[:8]))
            failure['kernel_status']=words[17]
        for tool in ('llvm-objdump','cce-objdump','objdump'):
            executable=shutil.which(tool)
            if not executable: continue
            try:
                d=subprocess.run([executable,'-d',str(P/'kernel.bin')],capture_output=True,text=True,timeout=45)
                (P/(tag+'.'+tool+'.disassembly.log')).write_text(d.stdout+d.stderr)
                if d.returncode==0:
                    lines=d.stdout.splitlines()
                    counters=[i for i,s in enumerate(lines) if re.search(r'sys.?cnt',s,re.I)]
                    failure['disassembly']=dict(tool=tool,sys_cnt_matches=len(counters),
                        file=tag+'.'+tool+'.disassembly.log',sha256=sha(P/(tag+'.'+tool+'.disassembly.log')),
                        bounded_counter_and_store_context=lines[max(0,counters[0]-1):counters[0]+7] if counters else [])
                    break
            except (OSError,subprocess.TimeoutExpired):
                continue
        save(P / 'STOP_FAILURE.json', failure)
        print(json.dumps(failure), flush=True)
        raise RuntimeError('Failed case: ' + tag)
    return True

def calibrate():
    observations = []
    for rep in (1, 2):
        for target in (1000000, 16000000, 64000000):
            tag = 'clock-t%d-r%d' % (target, rep)
            argv = [str(P / 'host'), '--calibrate', str(P / 'kernel.bin'), str(target), str(P / tag)]
            if not launch(tag, 'CAL', argv):
                return
            a = json.loads((P / (tag + '.result.json')).read_text())
            raw = (P / (tag + '.clock.raw')).read_bytes()
            assert len(raw) == 64 and raw[32:] == b'\xff' * 32
            start, end, got, status = struct.unpack('<4Q', raw[:32])
            assert 0 < start < end and got == target and status == 0
            assert a['correct'] and a['device'] == 1 and a['target_ticks'] == target
            assert a['raw_ticks'] == end - start >= target and math.isfinite(a['event_ms']) and a['event_ms'] > 0
            a.update(case=tag, repetition=rep,
                evidence_sha256={s:sha(P / (tag + '.' + s)) for s in ('clock.raw', 'result.json', 'command.json', 'exit.json', 'log')})
            observations.append(a)
    xs = [x['raw_ticks'] for x in observations]
    ys = [x['event_ms'] * 1e6 for x in observations]
    mx, my = statistics.mean(xs), statistics.mean(ys)
    slope = sum((x-mx)*(y-my) for x,y in zip(xs,ys)) / sum((x-mx)**2 for x in xs)
    intercept = my - slope * mx
    residuals = [y - (intercept + slope*x) for x,y in zip(xs,ys)]
    r2 = 1 - sum(x*x for x in residuals) / sum((y-my)**2 for y in ys)
    assert math.isfinite(slope) and 0.1 < slope < 10 and r2 >= 0.999
    assert max(abs(x) for x in residuals) <= max(100000, (max(ys)-min(ys))*0.005), 'Unstable calibration'
    a = dict(complete=True, hostname=socket.gethostname(), port=31537, device=1,
             method='device-event ns against SYS_CNT ticks; least squares with intercept',
             empirical_ns_per_tick=slope, event_intercept_ns=intercept, fit_residual_ns=residuals,
             r_squared=r2, official_frequency_contract_confirmed=False, observations=observations,
             execution_provenance_sha256=sha(P / 'execution-provenance.json'))
    save(P / 'CLOCK_CALIBRATION.json', a)
    print(json.dumps(dict(calibration_complete=True, ns_per_tick=slope, intercept_ns=intercept,
         residual_ns=residuals, r_squared=r2, sha256=sha(P / 'CLOCK_CALIBRATION.json'))), flush=True)

def validate(tag, cfg, diag, rep, ns, report, mode):
    assert json.loads((P / (tag + '.exit.json')).read_text())['exit_code'] == 0
    a = json.loads((P / (tag + '.result.json')).read_text())
    w,size,sqes,count = cfg
    assert all(a[k] == v for k,v in dict(workers=w,size=size,sqes=sqes,count=count,diag=diag,mode=mode,total_requests=32*count,arena_bytes=3313664).items())
    assert all(a[k] is True for k in ('correct','all_checks_passed','first_packet_retained','physical_core_ids_not_sampled',
        'cleanup_passed','frozen_suffix_unchanged','prepare_gate_passed_before_main'))
    assert a['prepared'] == (mode in (3,6))
    assert a['mismatches'] == 0 and math.isclose(a['calibrated_ns_per_tick'], ns, rel_tol=1e-12)
    raw = (P / (tag + '.all-results.raw')).read_bytes()
    active = (P / (tag + '.bin')).read_bytes()
    assert len(raw) == 8192 and active == raw[:w*256] and raw[w*256:] == b'\xff'*(8192-w*256)
    stats = report.sample(P / (tag + '.bin'), cfg, mode, diag, ns)
    rows = [dict(zip(report.base.FIELDS, r)) for r in report.base.RECORD.iter_unpack(active)]
    assert a['first_wave_ticks'] == max(r['firstEnd'] for r in rows) - min(r['start'] for r in rows)
    assert a['e2e_ticks'] == max(r['end'] for r in rows) - min(r['start'] for r in rows)
    warm = (P / (tag + '.warm.raw')).read_bytes()
    assert len(warm) == 2048 and warm[64:] == b'\xff'*1984
    wr = dict(zip('start end filled drain status begin count worker posted retired peak reserved'.split(), struct.unpack('<4Q8I',warm[:64])))
    assert 0 < wr['start'] < wr['end'] and wr['count'] == 32
    assert all(wr[k] == 0 for k in ('filled','drain','status','begin','worker','posted','retired','peak','reserved'))
    assert a['prewarm_ticks'] == wr['end'] - wr['start']
    assert (P / (tag + '.before.workspace.raw')).read_bytes() == (P / (tag + '.afterwarm.workspace.raw')).read_bytes()
    frozen=(P/(tag+'.frozen-arena.raw')).read_bytes();final=(P/(tag+'.final-arena.raw')).read_bytes()
    assert len(frozen)==len(final)==3313664 and frozen[8192:]==final[8192:]
    if mode in (3,6):
        assert (P/(tag+'.before.workspace.raw')).read_bytes()==(P/(tag+'.afterprep.workspace.raw')).read_bytes()
        assert a['prepare_event_ms']>0
    else:assert frozen==bytes(3313664) and a['prepare_event_ms']==0
    for key in ('warm_event_ms','main_event_ms','inclusive_event_ms','first_use_wall_ms_including_validation_cleanup'):
        assert math.isfinite(a[key]) and a[key]>0
    rounds = (count + max(sqes-1,1)-1)//max(sqes-1,1)
    queues = json.loads((P / (tag + '.queues.json')).read_text())
    assert len(queues) == 32
    for i,q in enumerate(queues):
        assert q['channel'] == i and q['depth'] > 256 and q['outstanding'] == 0
        assert q['final_head'] == q['final_tail'] == (q['initial_tail']+count+rounds)%q['depth']
        assert q['final_task_id'] == (q['initial_task_id']+count+rounds)&65535
        gen = q['initial_generation']
        for _ in range(rounds):
            gen = ((gen+1)&0xffffffff) or 1
        assert q['final_generation'] == gen
    cmd = json.loads((P / (tag + '.command.json')).read_text())
    assert cmd['execution_files'] == proof()['files'] and cmd['calibration_sha256'] == sha(P / 'CLOCK_CALIBRATION.json')
    suffixes = ('bin','all-results.raw','warm.raw','warm.json','before.workspace.raw','afterwarm.workspace.raw',
                'aftermain.workspace.raw','frozen-arena.raw','final-arena.raw','queues.json','result.json','command.json','exit.json','log')
    if mode in (3,6):suffixes+=('afterprep.workspace.raw',)
    a.update(case=tag,repetition=rep,stats=stats,raw_rows=rows,warm_sample=wr,queues=queues,
             evidence_sha256={s:sha(P / (tag+'.'+s)) for s in suffixes},
             gate_sha256=sha(P / cmd['gate']))
    save(P / (tag+'.validated.json'),a)
    dest=P/'validated'/ (tag+'.bin')
    dest.parent.mkdir(exist_ok=True)
    if dest.exists():
        assert dest.read_bytes()==active
    else:
        dest.write_bytes(active)
    return a


def execute(stage):
    assert socket.gethostname()=='notebook-33892208-cbd5-4420-bc87-7701f7e87bdb'
    lock=(P/'run.lock').open('a+');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert not (P/'STOP_FAILURE.json').exists(),'Failure latched; inspect before continuing'
    proof()
    if stage=='CAL':calibrate();return
    assert stage in ('FIRST','MATRIX')
    cal=json.loads((P/'CLOCK_CALIBRATION.json').read_text());assert cal['complete'] and cal['device']==1
    ns=cal['empirical_ns_per_tick'];report=module();results=[]
    if stage=='FIRST':
        cfg=(32,512,1,1);tag='m0-w32-b512-s1-n1-d0-r1'
        env=dict(os.environ,ISSUE32_NS_PER_TICK=str(ns))
        argv=[str(P/'host'),str(P/'warm.bin'),str(P/'kernel.bin'),'32','512','1','1','0','0',str(P/tag)]
        if not launch(tag,stage,argv,env):return
        a=validate(tag,cfg,0,1,ns,report,0)
        save(P/'FIRST_RESULTS.json',dict(complete=True,case=tag,validated_sha256=sha(P/(tag+'.validated.json')),
            kernel_sha256=sha(P/'kernel.bin'),first_case_counted_once=True))
        print(json.dumps(dict(case_complete=tag,first_B0_complete=True,all_checks_passed=True,
            first_wave_us=a['first_wave_us'],e2e_us=a['e2e_us'],cleanup_passed=a['cleanup_passed'])),flush=True)
        return
    first=json.loads((P/'FIRST_RESULTS.json').read_text())
    assert first['complete'] and first['first_case_counted_once']
    assert first['kernel_sha256']==sha(P/'kernel.bin')
    assert first['validated_sha256']==sha(P/(first['case']+'.validated.json'))
    for rep in (1,2):
        cases=list(report.cases())
        if rep==2:cases.reverse()
        for mode,cfg in cases:
            for diag in ((0,1) if rep==1 else (1,0)):
                w,size,sqes,count=cfg
                tag='m%d-w%d-b%d-s%d-n%d-d%d-r%d'%(mode,*cfg,diag,rep)
                env=dict(os.environ,ISSUE32_NS_PER_TICK=str(ns))
                argv=[str(P/'host'),str(P/'warm.bin'),str(P/'kernel.bin'),*map(str,(*cfg,diag,mode)),str(P/tag)]
                if not launch(tag,stage,argv,env):return
                a=validate(tag,cfg,diag,rep,ns,report,mode);results.append(a)
                print(json.dumps(dict(case_complete=tag,correct=True,first_wave_us=a['first_wave_us'],e2e_us=a['e2e_us'])),flush=True)
    assert len(results)==40 and len(list((P/'validated').glob('*.bin')))==40
    summary=report.summarize(P/'validated',ns,2)
    summary.update(complete=True,unique_cases=40,calibration=cal,
        events={a['case']:{k:a[k] for k in ('warm_event_ms','prepare_event_ms','main_event_ms',
            'inclusive_event_ms','first_use_wall_ms_including_validation_cleanup')} for a in results},
        A3_scope='Doorbell software publication interval only; hardware acceptance time not measured',
        M2_build_scope='GM preconstructed image load into UB and synchronization; preparation cost reported separately')
    save(P/'FINAL_ABLATION_RESULTS.json',summary)
    files={str(f.relative_to(P)):sha(f) for f in sorted(P.rglob('*')) if f.is_file() and
        f.name not in ('run.lock','FINAL_ABLATION_PROVENANCE.json')}
    save(P/'FINAL_ABLATION_PROVENANCE.json',dict(execution=proof(),artifacts=files))
    print(json.dumps(dict(ablation_complete=True,unique_cases=40,ratio8to32=summary['ratio8to32'],
        off={key:{k:v['off'][k] for k in ('wave','e2e','core_first_us','core_e2e_us','per_data','mpps')}
             for key,v in summary['runs'].items()},
        archive_directory=str(P),archive_sha256={n:sha(P/n) for n in
            ('FINAL_ABLATION_RESULTS.json','FINAL_ABLATION_PROVENANCE.json','CLOCK_CALIBRATION.json')})),flush=True)


if __name__=='__main__':
    try:execute(sys.argv[1])
    except Exception as e:
        if not (P/'STOP_FAILURE.json').exists():
            save(P/'STOP_FAILURE.json',dict(error=type(e).__name__+': '+str(e),stage=sys.argv[1],later_cases_stopped=True))
        print(json.dumps(dict(state='STOP_FAILURE',error=type(e).__name__+': '+str(e))),flush=True)
        sys.exit(1)
