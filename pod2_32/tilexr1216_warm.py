"""取回两版原 warmup 配置结果，明确保留 Sentinel 冷启动失败。"""
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys

import rank_bins
import tilexr_reduce1216 as suite
from preload_build import base


def main():
    suite.OUTPUT.mkdir(parents=True,exist_ok=True)
    receipt = json.loads((suite.OUTPUT/'build-receipt.json').read_text())
    assert len(receipt['nodes'])==4 and all(row['exit_code']==0 for row in receipt['nodes'])
    files = {name:Path(__file__).with_name(name).read_text() for name in
             ('tilexr_reduce1216_controller.py','tilexr1216_warm_controller.py')}
    program = 'import pathlib\nroot=pathlib.Path('+repr(str(suite.REMOTE))+')\nfiles='+repr(files)+'\n'
    program += 'for name,source in files.items():\n compile(source,name,"exec")\n (root/name).write_text(source)\n'
    result = sp.run([*base(),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=program,capture_output=True,text=True,timeout=35)
    assert result.returncode==0,'WARM_CONTROLLER_TRANSFER_FAILED'
    for attempt in range(5):
        log = next(suite.OUTPUT/f'warm-benchmark-{i:02d}.log' for i in range(1,1000)
                   if not (suite.OUTPUT/f'warm-benchmark-{i:02d}.log').exists())
        code, rows = suite.relay('python3 '+str(suite.REMOTE/'tilexr1216_warm_controller.py'),log,3750)
        assert code in (0,1,3),'WARM_CONTROLLER_EXECUTION_UNCERTAIN'
        if code!=3 or any(row.get('ranks')==32 and not row.get('reused',False) for row in rows):break
    controller_errors = [row for row in rows if row.get('stage')=='TILEXR_REDUCE_CONTROLLER_ERROR']
    if code==1 and controller_errors:
        print('WARM_CONTROLLER_FAILED '+json.dumps(controller_errors,separators=(',',':'))[:1800],file=sys.stderr)
        return code
    reader = 'import json,pathlib\nroot=pathlib.Path("/home/cyj/combine32-compare/tilexr1216/reports/warm-run01")\n'
    reader += 'path=root/"progress.json"\nprint(json.dumps(dict(completed=json.loads(path.read_text()) if path.exists() else [],cold=json.loads((root/"cold-validation-status.json").read_text()))))\n'
    result = sp.run([*base(),'python3 -c '+shlex.quote(reader)],capture_output=True,text=True,timeout=35)
    assert result.returncode==0,'WARM_PROGRESS_READ_FAILED'
    saved = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(saved)==1
    saved = saved[0]
    progress = suite.OUTPUT/'warm-progress.json'
    previous = json.loads(progress.read_text(encoding='utf-8')) if progress.exists() else None
    progress.write_text(json.dumps(saved,indent=2),encoding='utf-8')
    summary_path = suite.OUTPUT/'summary.json'
    if previous==saved and summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding='utf-8'))
        assert summary['revisions']==suite.PINS and summary['cold_validation']==saved['cold']
    else:
        summary = suite.export(saved['completed'],cold_validation=saved['cold'])
    if code==3:
        print(json.dumps(dict(stage='WARM_BENCHMARK_WAITING_OR_BATCH_LIMIT',completed_runs=len(saved['completed']),
                             root=str(suite.OUTPUT),sentinel_cold_correctness='FAIL')),flush=True)
        return 0
    if code:
        errors = [row for row in rows if row.get('stage') in ('TILEXR_REDUCE_CASE_FAILED','TILEXR_REDUCE_CONTROLLER_ERROR')]
        print('WARM_BENCHMARK_FAILED '+json.dumps(errors,separators=(',',':'))[:2400],file=sys.stderr)
        return code
    assert len(saved['completed'])==8 and summary and len(summary['profiling'])==2
    assert len(summary['performance'])==2 and all(row['runs']==3 and row['samples']==90 for row in summary['performance'])
    assert summary['candidate_acceptance'].startswith('FAIL')
    rank_bins.ROOT = rank_bins.OUTPUT = suite.OUTPUT
    from reparse_core_tracks import check_edge
    check_edge(expected_cases=2)
    print(json.dumps(dict(stage='WARM_BENCHMARK_ARTIFACTS_COMPLETE',root=str(suite.OUTPUT),revisions=suite.PINS,
        performance_runs=6,profiling_cases=2,bin_files=64,json_files=64,aic_threads=32,aiv_threads=64,numeric_order=True,
        sentinel_cold_correctness='FAIL',candidate_acceptance='FAIL: unresolved cold-start correctness')),flush=True)
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print('WARM_BENCHMARK_ERROR '+type(error).__name__+': '+str(error)[:400],file=sys.stderr)
        raise SystemExit(1)
