#!/usr/bin/env python3
"""Card-1-only issue32 runner. Receipts forbid replay after unknown effects."""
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
    return a

def module():
    spec = importlib.util.spec_from_file_location('issue_report', P / 'issue32/report.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

def configs(stage):
    if stage == 'S1':
        return [(w, 512, s, n) for w in (1, 4, 8, 16, 32) for s, n in ((1, 1), (128, 1600))]
    if stage == 'S2':
        return [(32, 512, s, 1600) for s in (1, 16, 32, 64, 128)]
    if stage == 'S3':
        return [(32, 1024, 128, 1600)]
    raise ValueError(stage)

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

def validate(tag, cfg, diag, rep, ns, report):
    assert json.loads((P / (tag + '.exit.json')).read_text())['exit_code'] == 0
    a = json.loads((P / (tag + '.result.json')).read_text())
    w,size,sqes,count = cfg
    assert all(a[k] == v for k,v in dict(workers=w,size=size,sqes=sqes,count=count,diag=diag,total_requests=32*count).items())
    assert all(a[k] is True for k in ('correct','all_checks_passed','first_packet_retained','physical_core_ids_not_sampled'))
    assert a['mismatches'] == 0 and math.isclose(a['calibrated_ns_per_tick'], ns, rel_tol=1e-12)
    raw = (P / (tag + '.all-results.raw')).read_bytes()
    active = (P / (tag + '.bin')).read_bytes()
    assert len(raw) == 8192 and active == raw[:w*256] and raw[w*256:] == b'\xff'*(8192-w*256)
    stats = report.load(P / (tag + '.bin'), cfg, diag, ns)
    rows = [dict(zip(report.FIELDS, r)) for r in report.RECORD.iter_unpack(active)]
    assert a['first_wave_ticks'] == max(r['firstEnd'] for r in rows) - min(r['start'] for r in rows)
    assert a['e2e_ticks'] == max(r['end'] for r in rows) - min(r['start'] for r in rows)
    warm = (P / (tag + '.warm.raw')).read_bytes()
    assert len(warm) == 2048 and warm[64:] == b'\xff'*1984
    wr = dict(zip('start end filled drain status begin count worker posted retired peak reserved'.split(), struct.unpack('<4Q8I',warm[:64])))
    assert 0 < wr['start'] < wr['end'] and wr['count'] == 32
    assert all(wr[k] == 0 for k in ('filled','drain','status','begin','worker','posted','retired','peak','reserved'))
    assert a['prewarm_ticks'] == wr['end'] - wr['start']
    assert (P / (tag + '.before.workspace.raw')).read_bytes() == (P / (tag + '.afterwarm.workspace.raw')).read_bytes()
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
                'aftermain.workspace.raw','queues.json','result.json','command.json','exit.json','log')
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
    assert socket.gethostname() == 'notebook-33892208-cbd5-4420-bc87-7701f7e87bdb'
    lock = (P/'run.lock').open('a+')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert not (P/'STOP_FAILURE.json').exists(), 'Failure latched: later work stopped'
    proof()
    if stage=='CAL':
        calibrate()
        return
    cal=json.loads((P/'CLOCK_CALIBRATION.json').read_text())
    assert cal['complete'] and cal['hostname']==socket.gethostname() and cal['device']==1
    ns=cal['empirical_ns_per_tick']; report=module()
    if stage=='FIRST':
        cfg=(1,512,1,1); tag='w1-b512-s1-n1-d0-r1'
        env=dict(os.environ,ISSUE32_NS_PER_TICK=str(ns))
        argv=[str(P/'host'),str(P/'warm.bin'),str(P/'kernel.bin'),'1','512','1','1','0',str(P/tag)]
        if not launch(tag,stage,argv,env): return
        a=validate(tag,cfg,0,1,ns,report)
        save(P/'FIRST_RESULTS.json',dict(complete=True,case=a,first_case_counted_once=True))
        print(json.dumps(dict(first_case_complete=True,case=tag,correct=True,
            first_wave_us=a['first_wave_us'],e2e_us=a['e2e_us'],
            first_timing_fields={k:a['raw_rows'][0][k] for k in report.FIELDS[:8]},
            status=a['raw_rows'][0]['status'],evidence_sha256=a['evidence_sha256'])),flush=True)
        return
    assert json.loads((P/'FIRST_RESULTS.json').read_text())['complete'], 'First case must pass full validation before matrix'
    if stage in ('S2','S3'):
        prior='S1' if stage=='S2' else 'S2'
        assert json.loads((P/(prior+'_RESULTS.json')).read_text())['complete']
    results=[]
    for cfg in configs(stage):
        for rep in (1,2):
            for diag in ((0,1) if rep==1 else (1,0)):
                w,size,sqes,count=cfg
                tag='w%d-b%d-s%d-n%d-d%d-r%d'%(*cfg,diag,rep)
                env=dict(os.environ,ISSUE32_NS_PER_TICK=str(ns))
                argv=[str(P/'host'),str(P/'warm.bin'),str(P/'kernel.bin'),*map(str,(*cfg,diag)),str(P/tag)]
                if not launch(tag,stage,argv,env):
                    return
                a=validate(tag,cfg,diag,rep,ns,report); results.append(a)
                print(json.dumps({k:a[k] for k in ('case','correct','first_wave_us','e2e_us')}),flush=True)
    save(P/(stage+'_RESULTS.json'),dict(complete=True,stage=stage,cases=results,calibration=cal))
    print(json.dumps(dict(stage_complete=stage,cases=len(results),sha256=sha(P/(stage+'_RESULTS.json')))),flush=True)
    if stage=='S3':
        all_results=[]
        for cfg in report.cases():
            for rep in (1,2):
                for diag in (0,1):
                    tag='w%d-b%d-s%d-n%d-d%d-r%d'%(*cfg,diag,rep)
                    all_results.append(validate(tag,cfg,diag,rep,ns,report))
        assert len(all_results)==60 and len(list((P/'validated').glob('*.bin')))==60
        text=report.report(P/'validated',ns,2)
        (P/'FINAL_ISSUE32_RESULTS.md').write_text(text+'\n',encoding='utf-8')
        save(P/'FINAL_ISSUE32_RESULTS.json',dict(complete=True,unique_cases=60,cases=all_results,
             calibration=cal,plan=json.loads((P/'PLAN.json').read_text())))
        save(P/'FINAL_ISSUE32_PROVENANCE.json',dict(execution=proof(),
             artifacts={f.name:sha(f) for f in sorted(P.iterdir()) if f.is_file() and
                 (f.name.startswith('FINAL_ISSUE32_RESULTS.') or f.name=='CLOCK_CALIBRATION.json' or
                  f.name.endswith('.validated.json') or f.name.startswith('gate-'))}))
        names=['FINAL_ISSUE32_RESULTS.md','FINAL_ISSUE32_RESULTS.json','FINAL_ISSUE32_PROVENANCE.json','CLOCK_CALIBRATION.json']
        print(json.dumps(dict(issue32_complete=True,unique_cases=60,archive_sha256={str(P/n):sha(P/n) for n in names})),flush=True)

if __name__=='__main__':
    try:
        execute(sys.argv[1])
    except Exception as e:
        if not (P/'STOP_FAILURE.json').exists():
            save(P/'STOP_FAILURE.json',dict(error=type(e).__name__+': '+str(e),stage=sys.argv[1],later_cases_stopped=True))
        print(json.dumps(dict(state='STOP_FAILURE',error=type(e).__name__+': '+str(e))),flush=True)
        sys.exit(1)
