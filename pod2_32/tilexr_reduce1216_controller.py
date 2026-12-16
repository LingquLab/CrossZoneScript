"""串行检查两版正确性、profiling及三次交替性能采样。"""
import json
from pathlib import Path
import shlex
import time

import controller
from node_tilexr_reduce1216 import PINS

ROOT = Path('/home/cyj/combine32-compare')
RECIPE = ROOT / 'tilexr1216/recipe'
REPORT = ROOT / 'tilexr1216/reports/run01'


def configurations():
    cases = []
    sequence = 0
    for variant in ('original', 'sentinel'):
        sequence += 1
        prefix = 'pr3' if variant == 'original' else 'sentinel'
        cases.append(dict(case=f'{prefix}-32p-bs256-tilexr1216-correctness-mte',variant=variant,
            phase='correctness',repeat=0,bs=256,backend='mte',port=63200+sequence,domain=2300+sequence))
    for variant in ('original', 'sentinel'):
        sequence += 1
        prefix = 'pr3' if variant == 'original' else 'sentinel'
        cases.append(dict(case=f'{prefix}-32p-bs256-tilexr1216-profile-mte', variant=variant,
                          phase='profile', repeat=0, bs=256, backend='mte', port=63200+sequence, domain=2300+sequence))
    for repeat in range(1,4):
        for variant in (('original', 'sentinel') if repeat % 2 else ('sentinel', 'original')):
            sequence += 1
            prefix = 'pr3' if variant == 'original' else 'sentinel'
            cases.append(dict(case=f'{prefix}-32p-bs256-tilexr1216-r{repeat}-perf-mte', variant=variant,
                              phase='perf', repeat=repeat, bs=256, backend='mte', port=63200+sequence, domain=2300+sequence))
    return cases


def main(test_script='original matrix01 benchmark; separate four-round correctness script'):
    cases = configurations()
    REPORT.mkdir(parents=True,exist_ok=True)
    start = REPORT/'start.json'
    identity = dict(revisions=PINS,cases=cases,test_script=test_script)
    if start.exists(): assert json.loads(start.read_text())==identity
    else: start.write_text(json.dumps(identity,indent=2))
    progress = REPORT/'progress.json'
    completed = json.loads(progress.read_text()) if progress.exists() else []
    assert len({row['case'] for row in completed})==len(completed)
    deadline = time.monotonic()+3300
    for config in cases:
        cached = next((row for row in completed if row['case']==config['case']),None)
        if not cached:
            remaining = deadline-time.monotonic()
            if remaining<750:
                print(json.dumps(dict(stage='TILEXR_REDUCE_BATCH_LIMIT',next_case=config['case'],completed_runs=len(completed))),flush=True)
                return 3
            states,ready = controller.wait_idle(min(120,int(remaining-700)),5,REPORT/'idle-monitor.json',15)
            if not ready:
                print(json.dumps(dict(stage='TILEXR_REDUCE_WAITING_FOR_IDLE',next_case=config['case'],nodes=states)),flush=True)
                return 3
        def one(node):
            option = '--verify-json' if cached else '--config-json'
            command = 'python3 '+str(RECIPE/'node_tilexr_reduce1216.py')+' '+option+' '+shlex.quote(json.dumps(dict(config,rank=node-65)))
            code,out,err = controller.remote(node,command)
            (REPORT/(config['case']+f'-node{node}.log')).write_text(out+'\n'+err)
            rows = [json.loads(line) for line in out.splitlines() if line.startswith('{')]
            if len(rows)!=1: return dict(exit_code=code or 1,status='INVALID_RECEIPT')
            assert rows[0].get('exit_code',1)==code
            return rows[0]
        nodes = controller.collect_parallel(one)
        (REPORT/(config['case']+'-results.json')).write_text(json.dumps(nodes,indent=2))
        if not all(row.get('status')=='PASS' and row['exit_code']==0 for row in nodes):
            print(json.dumps(dict(stage='TILEXR_REDUCE_CASE_FAILED',case=config['case'],nodes=nodes)),flush=True)
            return 1
        assert all(row['revision']==PINS[config['variant']] and row['variant']==config['variant'] for row in nodes)
        if cached:
            print(json.dumps(dict(cached,reused=True)),flush=True)
            continue
        summary = dict(config,ranks=sum(row['ranks'] for row in nodes),traces=sum(row['phase_traces'] for row in nodes),
                       revision=PINS[config['variant']],output_checked=all(row['output_checked'] for row in nodes))
        assert summary['ranks']==32
        completed.append(summary)
        temporary = progress.with_suffix('.json.part')
        temporary.write_text(json.dumps(completed,indent=2));temporary.replace(progress)
        print(json.dumps(summary),flush=True)
    assert len(completed)==len(cases)
    (REPORT/'complete.json').write_text(json.dumps(completed,indent=2))
    print(json.dumps(dict(stage='TILEXR_REDUCE_TESTS_COMPLETE',
                          cases=len(cases),performance_runs=sum(row['phase']=='perf' for row in cases),
                          profiling_cases=sum(row['phase']=='profile' for row in cases),
                          correctness_cases=sum(row['phase']=='correctness' for row in cases),revisions=PINS)),flush=True)
    return 0


if __name__=='__main__':
    try: raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='TILEXR_REDUCE_CONTROLLER_ERROR',error=type(error).__name__,detail=str(error)[:300])),flush=True)
        raise SystemExit(1)
