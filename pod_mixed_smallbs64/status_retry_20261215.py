"""Read current saved progress; do not poll devices or signal any process."""
import json
import retry_20261215 as retry
from prepare import WORK,jump

def source():
 return '''from datetime import datetime,timezone
import json,pathlib
root=pathlib.Path(MIX_ROOT);now=datetime.now(timezone.utc)
def read(name):
 p=root/name
 if not p.is_file():return None
 try:return json.loads(p.read_text())
 except json.JSONDecodeError:return {'read_in_progress':True}
receipt=read('two-hour-campaign-once.json') or {};state=read('benchmark-state.json') or {}
replacement=state.get('replacement_root')
if replacement:
 assert replacement in ['/dev/shm/pr43-m128-global128-20261215-948612e9',str(root)+'-global128']
 root=pathlib.Path(replacement);state=read('benchmark-state.json') or {}
ready=read('offline-state.json') or {};active=state.get('active_case',{})
out=dict(read_only=True,test_relaunched=False,device_status_queried=False,observed_at_utc=now.isoformat(),state_observed_at_utc=state.get('observed_at_utc'),stage=state.get('stage','offline_preparation'),offline_pass=ready.get('pass_'),prepared_groups=ready.get('prepared_groups'),selected_groups=state.get('selected_groups'),selected_hosts=state.get('selected_hosts'),completed_bs=state.get('completed_bs',[]),deadline_utc=receipt.get('deadline_utc'),attempt_count=len(state.get('campaign_attempts',[])))
out['active']={k:active.get(k) for k in ['run_id','bs','stage','cpu_ready_rank_count','cpu_ready_at_utc','resource_poll_count','run_signal_at_utc','test_started','pass_','classification','error_type','error']}
out['occupancy_scope_devices']=state.get('occupancy_scope_devices',64)
out['task_root']=str(root)
if active.get('cpu_ready_at_utc'):out['since_cpu_ready_seconds']=(now-datetime.fromisoformat(active['cpu_ready_at_utc'])).total_seconds()
polls=read('runtime/resource-polls.json')
if isinstance(polls,list) and polls:out['last_resource_poll']=polls[-1]
out['cases']=[{k:c.get(k) for k in ['run_id','bs','validated_rank_count','correctness','metrics']} for c in state.get('cases',[])]
print(json.dumps(out))
'''.replace('MIX_ROOT',repr(retry.cfg.ROOT))

if __name__=='__main__':
 result=jump(source(),20)
 (WORK/'current-status.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
