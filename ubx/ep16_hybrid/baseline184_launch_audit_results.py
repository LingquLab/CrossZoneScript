"""Match same-run task audit rows to worker PID, stream ID and task ID in retained plog."""
import collections
import json
from pathlib import Path
import re
import sys

ROOT=Path('/root/ubx-ep16-urma-ccfe74629aad')
attempt=int(sys.argv[1]) if len(sys.argv)>1 else 4;assert attempt in (4,5)
CASE=ROOT/('bs512-full-rdma31.5-'+str(attempt))
provenance_path=Path('/root/ubx-ep16-task-audit-44fd4add3bed/host-build/baseline-host-provenance.json')
receipt_path=ROOT/(CASE.name+'-receipt.json')
receipt=json.loads(receipt_path.read_text()) if receipt_path.exists() else None
counts=[];matches=[];unmatched=[];query_errors=[];first=[];snapshots_seen=set()
sync_calls=[];round0_snapshots=[];last_records=[]
queue_errors=collections.Counter();profile_errors=collections.Counter();queue_boundary=collections.Counter();queue_examples=[];queue_count=0
for rank in range(16):
    path=CASE/f'rank{rank}/task-launches.jsonl'
    rows=[json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    counts.append(len(rows))
    query_errors.extend(row for row in rows if row['query_rc']!=0)
    if rows:
        first.append({'rank':rank,'round0':[[row['stage'],row['stream_id'],row['task_id']] for row in rows
                     if row['round']==0 and row['stage'] in ('sleep_at','dispatch','round_barrier')]})
        last_records.append(rows[-1])
    sync_calls.extend(row for row in rows if row['stage']=='warmup_sync_end')
    snapshot=CASE/f'rank{rank}/round0-sync-snapshot.json'
    if snapshot.is_file():
        captured=json.loads(snapshot.read_text())
        for status,count in captured.get('profile_status_counts',{}).items():profile_errors[status]+=count
        captured['bad_profile_count']=len(captured.get('bad_profiles',[]))
        captured['bad_profile_examples']=captured.pop('bad_profiles',[])[:2]
        round0_snapshots.append(captured)
    queue_path=CASE/f'rank{rank}/round0-queues.json'
    if queue_path.is_file():
        queues=json.loads(queue_path.read_text())
        for values in queues['rows']:
            queue_count+=1;queue=dict(zip(queues['columns'],values));queue['rank']=rank
            queue_errors[str(queue['error'])]+=1
            queue_boundary[f"error{queue['error']}/cq_ready{queue['cq_ready']}/opcode{queue['cq_opcode']}"]+=1
            if queue['error'] and len(queue_examples)<6:queue_examples.append(queue)
    pids={row['pid'] for row in rows}
    for pid in pids:
        paths=[]
        for directory in (Path('/root/ascend/log/run/plog'),Path('/root/ascend/log/debug/plog')):
            paths.extend(directory.glob('plog-'+str(pid)+'_*.log'))
        for plog in sorted(paths,key=lambda item:item.stat().st_mtime,reverse=True)[:4]:
            if path.exists() and plog.stat().st_mtime<path.stat().st_mtime-10:continue
            text=plog.read_bytes()[-2*1024*1024:].decode(errors='replace')
            for line in text.splitlines():
                if 'PrintStreamTimeoutSnapshotInfo:' not in line or 'KERNEL_AIVEC' not in line:continue
                ids=re.search(r'stream_id=(\d+),\s*task_id=(\d+)',line)
                if not ids:continue
                stream,task=map(int,ids.groups());key=(pid,stream,task)
                if key in snapshots_seen:continue
                snapshots_seen.add(key)
                candidates=[row for row in rows if row['query_rc']==0 and row['stream_id']==stream and row['task_id']==task
                            and row['stage'] in ('sleep_at','dispatch','round_barrier')]
                if len(candidates)==1:
                    row=dict(candidates[0]);row['plog']=plog.name;matches.append(row)
                else:unmatched.append({'rank':rank,'pid':pid,'stream_id':stream,'task_id':task,'candidate_count':len(candidates)})
summary={'collection_complete':receipt is not None and any(counts),'host':'root@90.90.93.184','evidence':str(CASE),
         'baseline_test_passed':receipt.get('test_passed') if receipt else None,
         'baseline_phase':receipt.get('phase') if receipt else 'not recorded; baseline may not have launched',
         'baseline_error':receipt.get('error') if receipt else None,
         'verified_rounds_per_rank':receipt.get('verified_rounds_per_rank') if receipt else None,
         'task_records_per_rank':counts,'task_query_error_count':len(query_errors),
         'timeout_stage_counts':dict(collections.Counter(row['stage'] for row in matches)),
         'timeout_matches':matches[:16],'unmatched_timeouts':unmatched[:16],
         'first_round_launches':first,'provenance':json.loads(provenance_path.read_text())}
summary['sync_calls']=sync_calls[:48];summary['round0_sync_snapshots']=round0_snapshots
summary['last_records']=last_records
summary['queue_state_count']=queue_count;summary['queue_error_counts']=dict(queue_errors)
summary['profile_status_counts']=dict(profile_errors);summary['queue_cq_boundaries']=dict(queue_boundary)
summary['queue_error_examples']=queue_examples
if receipt:
    summary['nic_counters']={key:value for key,value in receipt.items() if key.startswith('nic_')}
if CASE.exists():(CASE/'task-launch-audit-summary.json').write_text(json.dumps(summary))
print(json.dumps(summary,separators=(',',':')))
