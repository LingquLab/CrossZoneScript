"""Read attempts 13/14 and current process identities; preserve all server files."""
from collections import Counter
from pathlib import Path
import socket

assert socket.gethostname()=='root-184'
root=Path('/root/ubx-ep16-urma-ccfe74629aad')
def load(path):
    if not path.is_file():return None
    assert path.stat().st_size<2000000
    return json.loads(path.read_text())

result={'host':'root@90.90.93.184','read_only':True,'npu_work_launched':False,'signals_sent':0,'cases':[]}
for attempt in (13,14):
    case=root/('bs512-full-rdma31.5-'+str(attempt));receipt=load(root/(case.name+'-receipt.json'))
    row={'attempt':attempt,'receipt_exists':receipt is not None,'directory_exists':case.is_dir()}
    if receipt:
        row['receipt']={key:receipt.get(key) for key in ('phase','error','test_passed','first_warmup_only','cooldown')}
    summary=load(case/'task-launch-audit-summary.json')
    if summary:
        row['summary']={key:summary.get(key) for key in ('collection_complete','queue_state_count','queue_error_counts',
            'profile_status_counts','qp_observed_timeouts','qp_peer_psn_mismatch_count','nic_mac_packet_deltas','occupancy_observations')}
    snapshots=[s for rank in range(16) if (s:=load(case/f'rank{rank}/round0-sync-snapshot.json')) is not None]
    row['captured_ranks']=len(snapshots)
    if snapshots:
        row['output_matches_ranks']=sum(s['output_matches'] for s in snapshots)
        row['sync_success_ranks']=sum(s['sync_rc']==0 for s in snapshots)
        row['max_dispatch_us']=round(max(s['last_core_end']-s['first_core_start'] for s in snapshots)/1000,3)
    result['cases'].append(row)

first=sample();time.sleep(1);second=sample()
result['samples']=[{'busy':[[d['device'],d.get('pids',[])] for d in s['devices'] if d['state']=='busy'],
                    'unknown':[d['device'] for d in s['devices'] if d['state']=='unknown']} for s in (first,second)]
rows={p['pid']:p for s in (first,second) for chain in s['chains'] for p in chain}
assert len(rows)<=64,'unexpectedly large process sample'
result['processes']=[]
for pid,row in sorted(rows.items()):
    directory=Path('/proc')/str(pid)
    try:
        row['executable_basename']=(directory/'exe').resolve(strict=True).name
        row['cwd_basename']=(directory/'cwd').resolve(strict=True).name
        arguments=[part.decode(errors='replace') for part in (directory/'cmdline').read_bytes().split(b'\0') if part]
        row['script_basenames']=[Path(arg).name for arg in arguments if arg.endswith(('.py','.sh'))][:3]
        row['matches_current_ep16_root']=any(str(root) in arg or '/root/ubx-ep16-task-audit-66f0ddf9bb7c/' in arg for arg in arguments)
    except OSError:row['metadata_read_failed']=True
    result['processes'].append(row)
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<18000
print(output)
