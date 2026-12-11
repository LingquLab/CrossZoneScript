"""Read-only postflight ownership audit for the completed PR5 run; never signal processes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json
from pathlib import Path

from transport import WORK,TASK,COMMIT,rpc

REMOTE=r'''import json,os,pathlib,sys
sys.path.insert(0,HOST_TASK_VALUE)
from occupancy import inspect_devices
status=inspect_devices()
records=[];local=[]
for pid in sorted({p for device in status['devices'] for p in device['pids']}):
    try:
        proc=pathlib.Path('/proc')/str(pid)
        argv=[x.decode(errors='replace') for x in (proc/'cmdline').read_bytes().split(b'\0') if x]
        env=dict(x.split('=',1) for x in (proc/'environ').read_bytes().decode(errors='replace').split('\0') if '=' in x)
        task_match=TASK_VALUE+'/worker.py' in argv
        run_match=env.get('PR5_RUN_ID')==RUN_VALUE
        fields=(proc/'status').read_text().splitlines()
        parent=int(next(s.split(':',1)[1].strip() for s in fields if s.startswith('PPid:')))
        parent_argv=(pathlib.Path('/proc')/str(parent)/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace') if parent else ''
        row=dict(pid=pid,parent_pid=parent,executable=argv[0] if argv else '',
                 current_task_path_matches=task_match,current_run_matches=run_match,
                 classification='current_pr5_run' if task_match and run_match else 'other_run_same_case' if task_match else 'other_workload')
        records.append(row);local.append(dict(**row,command=argv,parent_command=parent_argv))
    except FileNotFoundError:records.append(dict(pid=pid,classification='process_exited'))
    except OSError as exc:records.append(dict(pid=pid,classification='indeterminate',error_type=type(exc).__name__))
path=pathlib.Path(HOST_TASK_VALUE)/'postflight-ownership.json'
path.write_text(json.dumps(dict(observed_at_utc=status['observed_at_utc'],processes=local),indent=2))
print(json.dumps(dict(observed_at_utc=status['observed_at_utc'],counts=status['counts'],all_idle=status['all_idle'],
    occupants=records,evidence=str(path),processes_signalled=False,devices_reset=False)))
'''


def main():
    state=json.loads((WORK/'benchmark-state.json').read_text())
    assert state['pass_'] and state['commit']==COMMIT and state['run_id']=='20261211T111144Z'
    source=REMOTE.replace('HOST_TASK_VALUE',repr('/tmp/codex-pr5-70e9921-16p-e384-align50')).replace('TASK_VALUE',repr(TASK)).replace('RUN_VALUE',repr(state['run_id']))
    compile(source,'ownership_probe','exec')
    def inspect(host):return dict(host=host,**rpc(host,source,25))
    with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(inspect,state['selected_hosts']))
    result=dict(stage='pr5_postflight_ownership_checked',pass_=True,run_id=state['run_id'],
        observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=nodes,processes_signalled=False,
        current_run_npu_process_count=sum(r.get('classification')=='current_pr5_run' for n in nodes for r in n['occupants']),
        indeterminate_process_count=sum(r.get('classification')=='indeterminate' for n in nodes for r in n['occupants']))
    path=WORK/'postflight-ownership.json';result['state_path']=str(path)
    path.write_text(json.dumps(result,indent=2));print(json.dumps(result))


if __name__=='__main__':main()
