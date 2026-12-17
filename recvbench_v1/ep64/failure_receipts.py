"""Read only exact baseline receipts and bounded first error contexts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import json
from pathlib import Path
import shlex
from control import Control, HOSTS, ROOT, RUNC


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args == {'variant': 'baseline'}
    control = Control()
    launch = json.loads((control.directory / 'baseline-launch-started.json').read_text(encoding='utf-8'))
    prior = json.loads((control.directory / 'baseline-result.json').read_text(encoding='utf-8'))
    assert prior['status'] == 'FAIL' and prior['launched']
    guest = r'''
from collections import Counter
import json
from pathlib import Path
r=Path(ROOT_PATH);run=r/'run-baseline-01'
receipt=json.loads((run/'node-result.json').read_text())
stages=[]
for p in sorted(run.glob('rank*/progress.json')):stages.append(json.loads(p.read_text()))
lines=(run/'torchrun.stderr').read_text(errors='replace').splitlines()
error_indices=[i for i,s in enumerate(lines) if any(x in s for x in ('Traceback (most recent call last):','RuntimeError:','EZ9999','fault kernel','vector core exception','aicore exception','error code','task exception','timeout','assert failed'))]
contexts=[]
for i in error_indices:
 if any(abs(i-x['line'])<8 for x in contexts):continue
 contexts.append({'line':i,'context':[s[:700] for s in lines[max(0,i-2):i+9]]})
 if len(contexts)==3:break
owned=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:a=(p/'cmdline').read_bytes().split(bytes([0]))
 except OSError:continue
 if any(x.decode(errors='replace') in (str(r/'recvbench-worker.py'),str(r/'recvbench-node.py')) for x in a):owned.append(int(p.name))
print(json.dumps({'status':'PASS','node_exit':receipt['exit'],'timed_out':receipt['timed_out'],'stages':stages,
 'error_contexts':contexts,'owned_worker_processes':owned,'capture_count':len(list(run.glob('rank*/capture.json'))),
 'trace_json_files':len(list(run.glob('rank*/timer-trace-*/*_timer.json'))),'stderr_bytes':(run/'torchrun.stderr').stat().st_size,'npu_workload_replayed':False}))
'''.replace('ROOT_PATH', repr(ROOT))
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda host: control.call(host, RUNC + shlex.quote(guest),
            label='baseline-failure-receipt', timeout=60), HOSTS))
    assert all(r.get('ssh_exit') == 0 and r.get('result') and r['result'].get('status') == 'PASS' for r in rows)
    result = dict(status='PASS', scope='Saved baseline failure receipts, first contexts, exact worker matches only; no NPU replay',
        launch=launch, hosts=rows, all_task_workers_exited=all(not r['result']['owned_worker_processes'] for r in rows), npu_workload_replayed=False)
    (control.directory / 'baseline-failure-receipts.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    # Return full first contexts only for node0; other nodes remain Green-local for follow-up if needed.
    for row in result['hosts'][1:]:
        row['result']['error_contexts'] = row['result']['error_contexts'][:1]
        for context in row['result']['error_contexts']:
            context['context'] = [s for s in context['context'] if any(x in s for x in ('RuntimeError:','aicore exception','Traceback'))][:2]
    print(json.dumps(result, ensure_ascii=True))


if __name__ == '__main__':
    main()
