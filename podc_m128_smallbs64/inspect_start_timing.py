"""Read active run start-gate timestamps without interacting with workers."""
import json
from pathlib import Path
import sys
import config
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump

HOST='''import datetime,json,pathlib,subprocess
root=pathlib.Path(RUNTIME_VALUE);run=CASE_VALUE;node=INDEX_VALUE
folder=root/'results'/run
p=folder/('host-node'+str(node)+'-ownership-monitor.json')
samples=json.loads(p.read_text()) if p.is_file() else []
own=next((s for s in samples if s.get('own_pids')),None)
probe='''+repr('''import json,pathlib
folder=pathlib.Path(ROOT_VALUE)/'results'/RUN_VALUE
rows=[];releases=[];starts=[]
for rank in range(NODE_VALUE*8,(NODE_VALUE+1)*8):
 p=folder/f'rank{rank:04d}-released.json'
 if p.is_file():releases.append(json.loads(p.read_text())['released_at_utc'])
 p=folder/f'rank{rank:04d}.json'
 if p.is_file():
  row=json.loads(p.read_text());rows.append(dict(rank=rank,stage=row['stage'],fused_launch_requested=row.get('fused_launch_requested'),kernel_completed=row.get('megamoe_kernel_completed')))
p=folder/('node'+str(NODE_VALUE)+'-start.json')
start=json.loads(p.read_text()) if p.is_file() else None
print(json.dumps(dict(releases=releases,start=start,rows=rows)))
''')+'''
probe=probe.replace('ROOT_VALUE',repr(str(root))).replace('RUN_VALUE',repr(run)).replace('NODE_VALUE',str(node))
p=subprocess.run(['docker','exec','-i','deepep_test','python3','-B','-'],input=probe,capture_output=True,text=True,timeout=15)
assert p.returncode==0,p.stderr[-700:]
result=json.loads(p.stdout)
result['first_own_pid_observed_at_utc']=own['observed_at_utc'] if own else None
result['first_own_pid_count']=len(own['own_pids']) if own else 0
print(json.dumps(result))
'''


def source():
    return '''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,pathlib,subprocess
assets=pathlib.Path(ASSETS_VALUE);root=assets/'runtime'
state=json.loads((assets/'benchmark-state.json').read_text());active=state.get('active_case',{});run=active.get('run_id');assert run
out=dict(read_only=True,test_relaunched=False,observed_at_utc=datetime.now(timezone.utc).isoformat(),stage=state['stage'],completed_bs=state['completed_bs'],active={k:active.get(k) for k in ['run_id','bs','stage','cpu_ready_at_utc','run_signal_at_utc','test_started','pass_','classification']})
polls=root/(run+'-resource-polls.json')
if not polls.is_file():polls=root/'resource-polls.json'
samples=json.loads(polls.read_text()) if polls.is_file() else []
idle=[s for s in samples if s['summary']['idle']==64 and s['summary']['busy']==0 and s['summary']['unknown']==0]
signal=active.get('run_signal_at_utc');latest=idle[-1]['observed_at_utc'] if idle else None
out['last_all_idle_at_utc']=latest
if latest and signal:out['idle_observed_to_run_signal_ms']=(datetime.fromisoformat(signal)-datetime.fromisoformat(latest)).total_seconds()*1000
def one(pair):
 node,host=pair
 code=HOST_CODE.replace('RUNTIME_VALUE',repr(str(root))).replace('CASE_VALUE',repr(run)).replace('INDEX_VALUE',str(node))
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=25)
 if p.returncode:return dict(host=host,query_failed=True,error_tail=p.stderr[-500:])
 return dict(host=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=8) as pool:out['nodes']=list(pool.map(one,enumerate(HOSTS_VALUE)))
releases=[r for n in out['nodes'] for r in n.get('releases',[])]
out['released_rank_count']=len(releases)
if releases and signal:
 out['run_signal_to_rank_release_ms']=dict(min=(datetime.fromisoformat(min(releases))-datetime.fromisoformat(signal)).total_seconds()*1000,max=(datetime.fromisoformat(max(releases))-datetime.fromisoformat(signal)).total_seconds()*1000)
out['first_fused_launch_absolute_timestamp_available']=False
print(json.dumps(out))
'''.replace('ASSETS_VALUE',repr(config.ROOT)).replace('HOST_CODE',repr(HOST)).replace('HOSTS_VALUE',repr(config.HOSTS))


if __name__=='__main__':
    result=jump(source(),65)
    payload=json.dumps(result);assert len(payload.encode())<55000
    print(payload)
