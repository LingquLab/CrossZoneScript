"""One resource-only retry, retaining the failed attempt and all occupancy guards."""
import base64
from pathlib import Path
import run_group

SERVER = '''import fcntl,json
from datetime import datetime,timezone
from pathlib import Path
import run_server as runner
from constants import COMMITS
root=Path(__file__).parent;assets=root.parent
with open('/tmp/podc-m128-environment-smoke-948612e9.lock','a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 path=assets/'benchmark-state.json';state=json.loads(path.read_text());prior=state['active_case']
 assert state['commits']==COMMITS and state['stage']=='stopped_case_failure' and not state['completed_bs'] and not state['cases']
 assert prior['run_id']=='20261214T131604698613Z-m128-bs32-baseline-prestarted'
 def resource_only(c):
  return c['kind']=='resource_conflict' and c['retry'] is True and c['kernel_launch_requested'] is False and c['completed_kernel_rank_count']==0 and not c['errors']
 assert resource_only(prior['classification'])
 nodes=json.loads(Path(prior['rank_records']).read_text())
 assert resource_only(runner.classify(nodes))
 assert sum(len(n['rows']) for n in nodes)==64
 assert all(not row.get('fused_launch_requested') and not row.get('megamoe_kernel_completed') for n in nodes for row in n['rows'])
 assert len(prior['cleanup'])==8 and all(not n['active_task_processes'] for n in prior['cleanup'])
 runner.protocol.cleanup()
 with (root/'bs32-resource-retry-once.json').open('x') as stream:json.dump(dict(previous_run=prior['run_id'],observed_at_utc=datetime.now(timezone.utc).isoformat()),stream)
 state['resource_conflict_history']=[prior]
 state.update(stage='group_running',pass_=False,resource_wait_used_seconds=0,resource_wait_timeout_seconds=300)
 def save():
  state['observed_at_utc']=datetime.now(timezone.utc).isoformat();path.write_text(json.dumps(state,indent=2))
 save()
 if runner.run_case(state,'m128',32,'baseline',save):
  state['completed_bs'].append(32);state.update(stage='group_complete',pass_=True);save()
 result={k:state[k] for k in ['stage','pass_','commits','world','completed_bs']}
 result['cases']=[runner.compact(c) for c in state['cases']];result['active_case']=state['active_case']
 print(json.dumps(result))
 raise SystemExit(0 if state['pass_'] else 1)
'''


def retry_source(bs):
    assert bs==32
    source=original_source(bs)
    before="assert state['stage'] in ['ready','group_complete','benchmark_complete'],'Inspect previous active/failed group before any retry'"
    after="assert state['stage']=='stopped_case_failure' and state['active_case']['run_id']=='20261214T131604698613Z-m128-bs32-baseline-prestarted','Unexpected previous attempt; inspect state'"
    assert source.count(before)==1
    source=source.replace(before,after)
    before=" p=subprocess.run(['python3','-B',str(root/'run_server.py'),"+repr(str(bs))+"],capture_output=True,text=True,timeout=4700)"
    assert source.count(before)==1
    encoded=base64.b64encode(SERVER.encode()).decode()
    after=" (root/'resource_retry_server.py').write_bytes(base64.b64decode("+repr(encoded)+"))\n p=subprocess.run(['python3','-B',str(root/'resource_retry_server.py')],capture_output=True,text=True,timeout=2000)"
    return source.replace(before,after)


original_source=run_group.source

if __name__=='__main__':
    run_group.source=retry_source
    code=run_group.main(32)
    if code:raise SystemExit(code)
    run_group.source=original_source
    for bs in (64,128):
        code=run_group.main(bs)
        if code:raise SystemExit(code)
