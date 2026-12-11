"""Match same-run task audit rows to worker PID, stream ID and task ID in retained plog."""
import collections
import json
from pathlib import Path
import re
import sys

ROOT=Path('/root/ubx-ep16-urma-ccfe74629aad')
attempt=int(sys.argv[1]) if len(sys.argv)>1 else 4;assert attempt in (4,5,6,7,8,9,10,11,12,13,14)
CASE=ROOT/('bs512-full-rdma31.5-'+str(attempt))
audit_prefix='66f0ddf9bb7c' if attempt in (7,8,9,10,11,12,13,14) else ('f74342cefbf6' if attempt==6 else '44fd4add3bed')
provenance_path=Path('/root/ubx-ep16-task-audit-'+audit_prefix+'/host-build/baseline-host-provenance.json')
receipt_path=ROOT/(CASE.name+'-receipt.json')
receipt=json.loads(receipt_path.read_text()) if receipt_path.exists() else None
counts=[];matches=[];unmatched=[];query_errors=[];first=[];snapshots_seen=set()
sync_calls=[];round0_snapshots=[];last_records=[]
queue_errors=collections.Counter();profile_errors=collections.Counter();queue_boundary=collections.Counter();queue_examples=[];queue_count=0
qp_queries=[];qp_parse_errors=0;submitted_rounds=[]
for rank in range(16):
    worker_log=CASE/f'rank{rank}/worker.log'
    if worker_log.is_file():
        for line in worker_log.read_text(errors='replace').splitlines():
            if 'EP16_QP_QUERY ' not in line:continue
            try:
                qp=json.loads(line.split('EP16_QP_QUERY ',1)[1]);qp['rank']=rank;qp_queries.append(qp)
            except ValueError:qp_parse_errors+=1
    path=CASE/f'rank{rank}/task-launches.jsonl'
    rows=[json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    counts.append(len(rows))
    submitted_rounds.append(sorted({row['round'] for row in rows if row['stage']=='dispatch'}))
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
summary['submitted_rounds_per_rank']=submitted_rounds
if attempt in (6,7,8,9,10,11,12,13,14):
    good=[row for row in qp_queries if row['query_rc']==0]
    summary['qp_query_count']=len(qp_queries);summary['qp_query_parse_errors']=qp_parse_errors
    summary['qp_query_status_counts']=dict(collections.Counter(str(row['query_rc']) for row in qp_queries))
    summary['qp_effective_parameters']=dict(collections.Counter(
        f"state{row['state']}/timeout{row['timeout']}/retry{row['retry']}/rnr{row['rnr_retry']}/mtu{row['mtu_enum']}" for row in good))
    summary['qp_timeout_mismatch_count']=sum(row['timeout']!=row['requested_timeout'] for row in good)
    summary['qp_query_examples']=qp_queries[:6]
    summary['qp_submitted_timeouts']=dict(collections.Counter(str(row.get('submitted_timeout',row['requested_timeout'])) for row in good))
    summary['qp_observed_timeouts']=dict(collections.Counter(str(row['timeout']) for row in good))
    by_rank=[[row for row in good if row['rank']==rank] for rank in range(16)]
    if all(len(rows)==24 for rows in by_rank):
        mismatches=[]
        for rank,rows in enumerate(by_rank):
            for worker,qp in enumerate(rows):
                peer_index=worker%6;peer=rank^((peer_index//2+1)*4+2+peer_index%2)
                if qp['sq_psn']!=by_rank[peer][worker]['rq_psn']:
                    mismatches.append({'rank':rank,'worker':worker,'peer':peer,'sq_psn':qp['sq_psn'],
                                       'peer_rq_psn':by_rank[peer][worker]['rq_psn']})
        summary['qp_peer_psn_mismatch_count']=len(mismatches)
        summary['qp_peer_psn_mismatch_examples']=mismatches[:4]
if receipt:
    summary['nic_counters']={key:value for key,value in receipt.items() if key.startswith('nic_')}
if attempt in (7,8,9,10,11,12,13,14):
    summary['first_warmup_only']=bool(receipt and receipt.get('first_warmup_only'))
    summary['qp_timeout_probe']=receipt.get('qp_timeout_probe') if receipt else None
    deltas_path=CASE/'nic-counter-deltas.json'
    if deltas_path.is_file():
        deltas=json.loads(deltas_path.read_text())
        summary['nic_mac_packet_deltas']={bucket:sum(value for name,value in deltas.items() if name.endswith('/'+bucket))
            for bucket in ('mac_tx_4096_8191_oct_pkt_num','mac_rx_4096_8191_oct_pkt_num','mac_tx_65_127_oct_pkt_num','mac_rx_65_127_oct_pkt_num')}
if attempt in (11,12,13,14):
    warm_path=CASE/'path-warmup.json'
    summary['path_warmup']=json.loads(warm_path.read_text()) if warm_path.is_file() else None
    summary['cooldown']=receipt.get('cooldown') if receipt else None
if attempt in (13,14):
    summary['occupancy_observations']={}
    for phase in ('initialized','round0_snapshot_captured'):
        path=CASE/('occupancy-'+phase+'.json')
        if not path.is_file():continue
        record=json.loads(path.read_text())
        summary['occupancy_observations'][phase]={
            key:record[key] for key in ('clean','worker_count','sample_start_epoch_ms','sample_end_epoch_ms','scope')}
        summary['occupancy_observations'][phase]['foreign_pids']=sorted({pid for device in record['devices'] for pid in device.get('foreign_pids',[])})
        summary['occupancy_observations'][phase]['missing_worker_devices']=[device['device'] for device in record['devices'] if device.get('expected_pid_missing',True)]
        summary['occupancy_observations'][phase]['unreadable_devices']=[device['device'] for device in record['devices'] if not device['valid']]
if CASE.exists():(CASE/'task-launch-audit-summary.json').write_text(json.dumps(summary))
print(json.dumps(summary,separators=(',',':')))
