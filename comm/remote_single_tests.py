"""Run F01/F02/F05 sequentially, only after fresh eight-device idle checks."""
import concurrent.futures
import json
from pathlib import Path
import re
import shlex
import subprocess
import time


def main():
    root = Path(CONFIG['root'])
    container = CONFIG['container']
    saved = json.loads((root / 'state.json').read_text())
    assert saved['revision'] == CONFIG['revision'] and saved['status'] == 'PASS'
    prefix = Path(saved['compiler_prefix'])
    results = root / 'functional-single'
    results.mkdir(exist_ok=True)
    report = dict(revision=CONFIG['revision'], status='FAIL', root=str(root),
                  npu_test_run=False, cases=[], container=container)
    stage = 'idle_gate'

    def device_state(device):
        p = subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],
                           capture_output=True, text=True, timeout=8)
        if p.returncode != 0:
            return 'indeterminate'
        if re.search(r'Process id\s*:', p.stdout):
            return 'busy'
        return 'idle' if re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout) else 'indeterminate'

    def idle():
        deadline = time.monotonic()+120
        while True:
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                states = list(pool.map(device_state, range(8)))
            if all(s == 'idle' for s in states):
                return states
            if 'indeterminate' in states or time.monotonic() >= deadline:
                raise RuntimeError('DEVICES_NOT_IDLE')
            time.sleep(5)

    setup = ('set -eo pipefail; '
             'if test -f /usr/local/Ascend/cann-9.3.0/set_env.sh; then source /usr/local/Ascend/cann-9.3.0/set_env.sh; '
             'else source /usr/local/Ascend/ascend-toolkit/set_env.sh; fi; '
             'export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0; '
             'export PYTHONPATH=' + shlex.quote(str(root/'source')) + '; '
             'export LD_LIBRARY_PATH=' + shlex.quote(str(prefix/'lib')) + ':"${LD_LIBRARY_PATH:-}"; '
             'export DG_JIT_CACHE_DIR=' + shlex.quote(str(root/'jit-cache')) + '; '
             'export OMP_NUM_THREADS=1; '
             'cd ' + shlex.quote(str(root/'source')) + '; ')
    cases = [
        ('F01',['--suite','bandwidth','--plane','fullmesh_only','--bs','32','--direction','write','--dtype','bf16','--builder','single','--pack','1']),
        ('F02',['--suite','bandwidth','--plane','fullmesh_only','--bs','32','--direction','read','--dtype','fp8_scale','--builder','single','--pack','1']),
        ('F05',['--suite','probe','--plane','fullmesh_only','--bs','32','--direction','write','--dtype','bf16','--builder','simt','--pack','4','--probe','normal','--jetties','native']),
    ]
    try:
        for case_id, options in cases:
            stage = case_id+':idle_gate'
            states = idle()
            row = dict(case=case_id, idle_before_launch=states)
            report['cases'].append(row)
            (root/'single-test-state.json').write_text(json.dumps(report))
            stage = case_id+':run'
            result = root / 'source/results' / (case_id+'.jsonl')
            # No replay: a result from a prior launch needs explicit evidence review.
            check = subprocess.run(['docker','exec',container,'test','!','-e',str(result)], capture_output=True,timeout=10)
            assert check.returncode == 0, 'CASE_ALREADY_HAS_RECEIPT'
            cmd = ['torchrun','--standalone','--nproc-per-node=8','tests/comm_scenarios/run.py',
                   '--run','--world','8','--hidden','512','--warmup','1','--samples','1','--output',str(result),*options]
            log = results/(case_id+'.log')
            report['npu_test_run'] = True
            with log.open('wb') as stream:
                proc = subprocess.run(['docker','exec',container,'timeout','-k','10','300','bash','-c',setup+shlex.join(cmd)],
                                      stdout=stream,stderr=subprocess.STDOUT,timeout=330)
            row['exit_code'] = proc.returncode
            row['log'] = str(log)
            if proc.returncode:
                lines = log.read_text(errors='replace').splitlines()
                selected = [line[:450] for line in lines if re.search(r'error:|Error|failed|mismatch|Assertion|Traceback|SIG',line)][:8]
                row['failure_excerpt'] = selected or [line[:450] for line in lines[-8:]]
                raise RuntimeError('FUNCTIONAL_CASE_FAILED')
            data = subprocess.run(['docker','exec',container,'cat',str(result)],capture_output=True,text=True,timeout=10)
            assert data.returncode==0
            receipts = [json.loads(x) for x in data.stdout.splitlines() if x.strip()]
            assert len(receipts)==1
            r=receipts[0]
            assert r['status']=='passed' and r['warmup']==1 and r['samples']==1
            assert len(r['rank_us'])==8 and all(len(x)==1 for x in r['rank_us'])
            row.update(status='PASS', backend=r['backend'], payload_bytes=r['payload_bytes'],
                       slowest_rank_us=r['slowest_rank_us'])
        report['status']='PASS'
    except Exception as exc:
        report.update(failure_stage=stage,error_type=type(exc).__name__)
    (root/'single-test-state.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    return 0 if report['status']=='PASS' else 2


raise SystemExit(main())
