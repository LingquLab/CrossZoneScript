"""Read the failed ABBA execution's saved events; never rerun a test."""
import argparse
import json
from pathlib import Path

import abba_pushonly as abba
import tilexr1216_ep16 as driver


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path)
    args=parser.parse_args()
    params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params)<={'phase'}
    phase=params.get('phase','perf')
    assert phase in ('perf','profile')
    driver.OUTPUT = abba.OUTPUT
    events = []
    patterns=(('setup-*.log',) if phase=='perf' else ())+(phase+'-run-*.log',phase+'-retry02-run-*.log',phase+'-parallel03-run-*.log',phase+'-wait20m-run-*.log')
    for pattern in patterns:
        for path in sorted(abba.OUTPUT.glob(pattern)):
            selected = []
            for line in path.read_text(encoding='utf-8-sig',errors='replace').splitlines():
                if not line.startswith('{'):
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get('stage') in ('EP16_FOUR_NODE_RECIPE_READY','ABBA_DEVICE_PREFLIGHT',
                        'EP16_NODES_SELECTED','EP16_CASE_FAILED','ABBA_CONTROLLER_ERROR','ABBA_RETRY_CONTROLLER_ERROR','ABBA_PARALLEL_CONTROLLER_ERROR',
                        'EP16_WAITING_FOR_IDLE','EP16_BATCH_LIMIT','EP16_COORDINATOR_ALREADY_RUNNING'):
                    selected.append(row)
            events.append(dict(file=path.name,events=selected[-5:]))
    saved = abba.progress(phase)
    result = dict(stage='ABBA_SAVED_EXECUTION_DIAGNOSIS',phase=phase,new_npu_tests=0,tests_reexecuted=False,
        setup_receipt_exists=(abba.OUTPUT/'setup-receipt.json').is_file(),state=saved,logs=events)
    text = json.dumps(result,separators=(',',':'))
    assert len(text.encode('utf-8')) < 45000
    print(text,flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
