"""Read the saved phase report, including the fixed route submission path."""
import json
import pathlib
from ssh_login import is_selected_green

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
report = json.loads(pathlib.Path('ep32-phase-statistics.json').read_text())
rows = []
for bs in ('32', '64', '128'):
    case = report[bs]
    delta = [round(case['new'][name]['mean']-case['old'][name]['mean'], 3)
             for name in ('entry_to_submit_end', 'entry_to_wait_end', 'entry_to_join')]
    trace = report['last_round_trace'][bs]
    route = [trace[label]['phases']['relay/route_send_to_doorbell'] for label in ('old', 'new')]
    assert all(row['n'] == 128 for row in route)
    rows.append([int(bs), *delta, *[round(row['mean'], 3) for row in route]])
output = json.dumps({'unit':'us','cols':['bs','submit_end_delta_30r','wait_end_delta_30r',
                    'join_entry_delta_30r','route_old_last','route_new_last'],'rows':rows}, separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)
