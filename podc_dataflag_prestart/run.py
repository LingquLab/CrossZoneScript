"""Run one data-as-flag BS256 case after offline checks and CPU preparation."""
from pathlib import Path
import sys

import payload

sys.path.append(str(Path(__file__).parent.parent / 'podc_m128_prestart'))
import execute as shared_execute


def configure():
    payload.shared_build.ROOT = payload.ROOT
    payload.shared_build.COMMIT = payload.COMMIT
    payload.shared_build.files = payload.files
    shared_execute.WORK = Path('D:/7_server_check/crose-zone/podc-dataflag-prestart-948612e9/bs256')
    original = shared_execute.source
    proof = '''import json,pathlib
prior=json.loads(pathlib.Path('/home/hzy/test-runs/pr43-m128-409f609-64p-prestart-20261214-v2/prestart-state.json').read_text())
assert prior['run_id']=='20261214T055815Z-m128-bs256-prestarted' and prior['pass_'] and prior['stage']=='prestart_case_passed'
assert len(prior['cleanup'])==8 and all(not row['active_task_processes'] for row in prior['cleanup'])
'''
    shared_execute.source = lambda: proof + original()


if __name__ == '__main__':
    configure()
    raise SystemExit(shared_execute.main())
