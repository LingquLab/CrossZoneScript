"""Verify saved all128 poll coverage and durable archives; never query or launch devices."""
import json
from pathlib import Path
from prepare import jump

SOURCE=r'''import hashlib,json,pathlib
root=pathlib.Path('/dev/shm/pr43-m128-global128-20261215-948612e9')
state=json.loads((root/'benchmark-state.json').read_text());assert state['stage']=='benchmark_complete' and state['pass_'] and state['completed_bs']==[32,64,128]
assert state['occupancy_scope_devices']==128
rows=[]
for case in state['cases']:
 polls=json.loads((root/'runtime'/(case['run_id']+'-resource-polls.json')).read_text());assert polls
 assert all(p['summary']['devices']==128 and p['summary']['environments']==16 for p in polls)
 assert case['validated_rank_count']==64 and case['source_modified'] is False
 rows.append(dict(bs=case['bs'],run_id=case['run_id'],poll_count=len(polls),every_poll_devices=128,every_poll_environments=16,metrics=case['metrics'],selected_hosts=case['selected_hosts']))
active=state['active_case'];assert len(active['cleanup'])==8 and all(not n['active_task_processes'] for n in active['cleanup'])
archive=pathlib.Path('/home/hzy/test-runs/pr43-m128-global128-20261215-evidence/20261215T011740320407Z')
manifest=json.loads((archive/'archive-manifest.json').read_text());assert len(manifest['nodes'])==12
for entry in manifest['nodes']:
 assert not entry.get('archive_failed') and entry['skipped_files']==0
 assert hashlib.sha256(pathlib.Path(entry['path']).read_bytes()).hexdigest()==entry['sha256']
print(json.dumps(dict(stage='final_saved_records_verified',pass_=True,device_status_queried=False,test_relaunched=False,cases=rows,own_processes_remaining=0,durable_evidence_root=str(archive),archives_verified=12,skipped_files=0)))
'''

if __name__=='__main__':
 result=jump(SOURCE,25)
 work=Path('D:/7_server_check/crose-zone/podc-m128-mixedpods64-20261215-948612e9-memory-global128')
 (work/'final-record-verification.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
