"""Stream this stopped run's fault logs to green PC using the verified archiver."""
from pathlib import Path
import sys

import payload
sys.path.insert(0, str(Path(__file__).parent.parent / 'podc_dataflag_compare'))
import stream_fault

RUN = '20261214T060628Z-dataflag-bs256-prestarted'
CONTROL = '''import json,pathlib
root=pathlib.Path(ROOT_VALUE);state=json.loads((root/'prestart-state.json').read_text())
assert state['run_id']==RUN_VALUE and not state['pass_'] and state['stage']=='prestart_case_failed_or_incomplete'
assert state['classification']['kind']=='kernel_execution_failure_suspected' and not state['classification']['retry']
assert state['classification']['kernel_launch_requested'] and state['classification']['completed_kernel_rank_count']==0
assert len(state['cleanup'])==8 and all(not row['active_task_processes'] for row in state['cleanup'])
assert pathlib.Path(state['rank_records']).is_file()
state['commits']={'dataflag':state['commit']};state['cases']=[]
fault=dict(run_id=state['run_id'],classification=state['classification'],rank_records=state['rank_records'],results_directory=str(root/'results'/state['run_id']))
print(json.dumps(dict(state=state,fault=fault)))
'''


def configure():
    stream_fault.ROOT = payload.ROOT
    stream_fault.RUN = RUN
    stream_fault.WORK = Path('D:/7_server_check/crose-zone/podc-dataflag-prestart-948612e9/bs256')
    original_jump = stream_fault.jump
    def control(source, timeout=30):
        assert 'retry-state.json' in source and 'fault-manifest.json' in source
        code = CONTROL.replace('ROOT_VALUE', repr(payload.ROOT)).replace('RUN_VALUE', repr(RUN))
        return original_jump(code, timeout)
    stream_fault.jump = control


if __name__ == '__main__':
    configure()
    raise SystemExit(stream_fault.main())
