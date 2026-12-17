"""Read saved retest03 progress and controller state without launching tests."""
import json
from pathlib import Path
import shlex

import tilexr1216_ep16 as driver
from pushonly_retest03 import OUTPUT, REPORT


PROGRAM = '''import json,pathlib
root=pathlib.Path(__REPORT__)
def read(name, default):
 p=root/name
 return json.loads(p.read_text()) if p.is_file() else default
state=read('controller-state.json',{})
pid=state.get('pid')
process=pathlib.Path('/proc')/str(pid)/'cmdline'
running=isinstance(pid,int) and process.is_file() and b'pushonly_retest03_controller.py' in process.read_bytes()
idle=read('idle.json',{})
idle_rows=[]
for row in idle.get('nodes',[]):
 values=list(row.get('occupancy',{}).values())
 idle_rows.append(dict(node=row['node'],exit_code=row['exit_code'],occupancy_counts={key:values.count(key) for key in ('idle','busy','unknown')}))
print(json.dumps(dict(stage='PUSH_ONLY_RETEST03_SAVED_STATE',tests_reexecuted=False,controller_state=state,
 controller_process_matches=running,nodes=read('nodes.json',None),completed=read('progress.json',[]),
 complete=bool(read('complete.json',[])),last_idle_check={key:idle[key] for key in ('checked_at','candidate_nodes','ready','stable_seconds') if key in idle},
 saved_occupancy=idle_rows)),flush=True)
'''


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    driver.OUTPUT = OUTPUT
    program = PROGRAM.replace('__REPORT__', repr(REPORT))
    code, rows = driver.relay('python3 -c ' + shlex.quote(program), timeout=60, label='read-only-state')
    assert code == 0 and len(rows) == 1, 'SAVED_STATE_QUERY_FAILED'
    result = rows[0]
    events = []
    for path in sorted(OUTPUT.glob('run-*.log')):
        for line in path.read_text(encoding='utf-8-sig', errors='replace').splitlines():
            if not line.startswith('{'):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get('stage') in ('EP16_WAITING_FOR_IDLE', 'EP16_BATCH_LIMIT', 'EP16_COORDINATOR_ALREADY_RUNNING'):
                events.append({key: row[key] for key in ('stage', 'completed_runs', 'selected_nodes', 'nodes', 'next_case') if key in row})
    # The occupancy details already appear in the saved idle summary above.
    for row in events:
        row.pop('nodes', None)
    result['exit_events'] = events[-3:]
    (OUTPUT / 'saved-state.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    encoded = json.dumps(result, separators=(',', ':'))
    assert len(encoded.encode('utf-8')) < 45000
    print(encoded, flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
